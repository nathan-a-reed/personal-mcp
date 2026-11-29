"""Permanently delete one memory record, every version of it, and the bodies only it uses.

The MCP server can never delete data (ADR 0010); this script is how the owner removes
something for good. Run it from a workstation with administrator credentials for the
account that holds the data, from `functions/`:

    PYTHONPATH=src uv run python scripts/purge_record.py --table <table> --bucket <bucket> \\
        --user <user-id> --record <record-id>

It shows what it will remove and deletes nothing until the record ID is typed back.
"""

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import boto3

from mcp_server.memory.body_store import body_key
from mcp_server.memory.repository import (
    record_sort_key,
    user_partition_key,
    version_sort_key_prefix,
)

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.type_defs import AttributeValueTypeDef, WriteRequestTypeDef
    from mypy_boto3_s3.client import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef

# BatchWriteItem takes at most 25 requests, and can leave some unprocessed under load.
_BATCH_SIZE = 25
_BATCH_ATTEMPTS = 5


@dataclass(frozen=True)
class PurgePlan:
    """What a purge of one record removes, and which shared bodies it keeps."""

    user_id: str
    record_id: str
    sort_keys: list[str]
    versions: list[int]
    bodies_to_delete: list[str] = field(default_factory=list)
    bodies_kept: list[str] = field(default_factory=list)

    def describe(self) -> str:
        return "\n".join(
            [
                f"Record '{self.record_id}' of user {self.user_id}:",
                f"  {len(self.sort_keys)} table items: the current item and versions "
                f"{min(self.versions)}-{max(self.versions)}",
                f"  {len(self.bodies_to_delete)} body objects, with every object version",
                f"  {len(self.bodies_kept)} body objects kept: other records still use them",
            ]
        )


class RecordPurger:
    def __init__(
        self, dynamodb: DynamoDBClient, s3: S3Client, table_name: str, bucket_name: str
    ) -> None:
        self._dynamodb = dynamodb
        self._s3 = s3
        self._table_name = table_name
        self._bucket_name = bucket_name

    def plan(self, user_id: str, record_id: str) -> PurgePlan | None:
        """What purging the record would remove, or None if the user has no such record."""
        own_keys = {record_sort_key(record_id)}
        version_prefix = version_sort_key_prefix(record_id)
        own_bodies: set[str] = set()
        other_bodies: set[str] = set()
        sort_keys: list[str] = []
        versions: list[int] = []
        for item in self._record_items(user_id):
            sort_key = item["sk"]["S"]
            in_store = item.get("bodyInStore", {}).get("BOOL", False)
            if sort_key in own_keys or sort_key.startswith(version_prefix):
                sort_keys.append(sort_key)
                versions.append(int(item["version"]["N"]))
                if in_store:
                    own_bodies.add(item["sha256"]["S"])
            elif in_store:
                other_bodies.add(item["sha256"]["S"])
        if not sort_keys:
            return None
        return PurgePlan(
            user_id=user_id,
            record_id=record_id,
            sort_keys=sorted(sort_keys),
            versions=versions,
            bodies_to_delete=sorted(body_key(user_id, h) for h in own_bodies - other_bodies),
            bodies_kept=sorted(body_key(user_id, h) for h in own_bodies & other_bodies),
        )

    def purge(self, plan: PurgePlan) -> None:
        # Bodies go first: if the table delete then fails, running the script again finds
        # the record and finishes, instead of leaving bodies that nothing points to.
        for key in plan.bodies_to_delete:
            self._delete_every_object_version(key)
        self._delete_items(plan.user_id, plan.sort_keys)

    def _record_items(self, user_id: str) -> list[Mapping[str, AttributeValueTypeDef]]:
        items: list[Mapping[str, AttributeValueTypeDef]] = []
        for prefix in ("REC#", "VER#"):
            pages = self._dynamodb.get_paginator("query").paginate(
                TableName=self._table_name,
                KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
                ExpressionAttributeValues={
                    ":pk": {"S": user_partition_key(user_id)},
                    ":prefix": {"S": prefix},
                },
                ExpressionAttributeNames={
                    "#version": "version",
                    "#sha256": "sha256",
                    "#inStore": "bodyInStore",
                },
                ProjectionExpression="sk, #version, #sha256, #inStore",
                ConsistentRead=True,
            )
            for page in pages:
                items.extend(page.get("Items", []))
        return items

    def _delete_every_object_version(self, key: str) -> None:
        # Deleting each version, rather than the object, leaves nothing for versioning to keep.
        objects: list[ObjectIdentifierTypeDef] = []
        pages = self._s3.get_paginator("list_object_versions").paginate(
            Bucket=self._bucket_name, Prefix=key
        )
        for page in pages:
            for entry in [*page.get("Versions", []), *page.get("DeleteMarkers", [])]:
                if entry.get("Key") == key:
                    objects.append({"Key": key, "VersionId": entry["VersionId"]})
        for start in range(0, len(objects), 1000):
            response = self._s3.delete_objects(
                Bucket=self._bucket_name, Delete={"Objects": objects[start : start + 1000]}
            )
            if response.get("Errors"):
                raise RuntimeError(f"S3 could not delete every version of {key}.")

    def _delete_items(self, user_id: str, sort_keys: Sequence[str]) -> None:
        for start in range(0, len(sort_keys), _BATCH_SIZE):
            requests: list[WriteRequestTypeDef] = [
                {
                    "DeleteRequest": {
                        "Key": {"pk": {"S": user_partition_key(user_id)}, "sk": {"S": sort_key}}
                    }
                }
                for sort_key in sort_keys[start : start + _BATCH_SIZE]
            ]
            pending: Mapping[str, Sequence[WriteRequestTypeDef]] = {self._table_name: requests}
            for _ in range(_BATCH_ATTEMPTS):
                response = self._dynamodb.batch_write_item(RequestItems=pending)
                # The unprocessed requests come back in the shape the request takes.
                pending = cast(
                    "Mapping[str, Sequence[WriteRequestTypeDef]]",
                    response.get("UnprocessedItems", {}),
                )
                if not pending:
                    break
            else:
                raise RuntimeError("DynamoDB left deletes unprocessed; run the script again.")


def main(
    argv: Sequence[str] | None = None,
    confirm: Callable[[str], str] = input,
    purger: RecordPurger | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--table", required=True, help="The Data stack's memory table name.")
    parser.add_argument("--bucket", required=True, help="The Data stack's bodies bucket name.")
    parser.add_argument("--user", required=True, help="The user's ID (Cognito sub).")
    parser.add_argument("--record", required=True, help="The record ID, such as profile/contact.")
    args = parser.parse_args(argv)

    purger = purger or RecordPurger(
        boto3.client("dynamodb"), boto3.client("s3"), args.table, args.bucket
    )
    plan = purger.plan(args.user, args.record)
    if plan is None:
        print(f"User {args.user} has no record '{args.record}'. Nothing was deleted.")
        return 1
    print(plan.describe())
    print(
        "This cannot be undone. Point-in-time recovery backups keep the table items for up "
        "to 35 days."
    )
    if confirm("Type the record ID to delete it permanently: ").strip() != args.record:
        print("Not confirmed. Nothing was deleted.")
        return 2
    purger.purge(plan)
    print(f"Deleted '{args.record}'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
