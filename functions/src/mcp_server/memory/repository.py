import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, cast

from mcp_server.memory.models import Folder, HistoryEntry, IndexEntry, Record, top_level
from mcp_server.memory.service import (
    RecordChangedError,
    RecordRef,
    StoredRecord,
    TopLevelFolderMissingError,
)

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.type_defs import (
        AttributeValueTypeDef,
        KeysAndAttributesTypeDef,
        UpdateTypeDef,
    )

    Item = Mapping[str, AttributeValueTypeDef]

# Key layout from ADR 0010. Every item of a user shares one partition key.
_FOLDER_PREFIX = "DIR#"
_RECORD_PREFIX = "REC#"
_VERSION_PREFIX = "VER#"
# Zero-padded, so versions sort in order as strings.
_VERSION_DIGITS = 10
# The Data stack's index of live current records by path (`memoryPathIndexName`).
_PATH_INDEX = "ByPath"
# BatchGetItem can leave keys unprocessed under load; retrying a few times is enough.
_BATCH_GET_ATTEMPTS = 3


def user_partition_key(user_id: str) -> str:
    """Every item of one user shares this partition key."""
    return f"USER#{user_id}"


def _folder_key(user_id: str, path: str) -> dict[str, dict[str, str]]:
    return {"pk": {"S": user_partition_key(user_id)}, "sk": {"S": f"{_FOLDER_PREFIX}{path}"}}


def record_sort_key(record_id: str) -> str:
    """The sort key of a record's current item."""
    return f"{_RECORD_PREFIX}{record_id}"


def version_sort_key_prefix(record_id: str) -> str:
    """The start of every version item's sort key for one record."""
    return f"{_VERSION_PREFIX}{record_id}#"


def _version_sort_key(record_id: str, version: int) -> str:
    return f"{version_sort_key_prefix(record_id)}{version:0{_VERSION_DIGITS}d}"


def _ref_sort_key(ref: RecordRef) -> str:
    if ref.version is None:
        return record_sort_key(ref.id)
    return _version_sort_key(ref.id, ref.version)


def _record_attributes(stored: StoredRecord) -> dict[str, AttributeValueTypeDef]:
    record = stored.record
    # A body in the body store is found by the record's hash, so the item holds a flag
    # instead of the body.
    body: dict[str, AttributeValueTypeDef] = (
        {"bodyInStore": {"BOOL": True}} if stored.body_in_store else {"body": {"S": record.body}}
    )
    # `fields` is stored as JSON text, so its values come back exactly as written
    # instead of passing through DynamoDB's number and map types.
    deleted: dict[str, AttributeValueTypeDef] = (
        {"deleted": {"BOOL": True}} if stored.deleted else {}
    )
    return {
        **deleted,
        "id": {"S": record.id},
        "subject": {"S": record.subject},
        "tags": {"L": [{"S": tag} for tag in record.tags]},
        **body,
        "fieldsJson": {"S": json.dumps(record.fields, ensure_ascii=False)},
        "source": {"S": record.source},
        "version": {"N": str(record.version)},
        "createdAt": {"S": record.created_at.isoformat()},
        "lastEditedAt": {"S": record.last_edited_at.isoformat()},
        "sha256": {"S": record.sha256},
    }


def _stored_record(item: Item) -> StoredRecord:
    body_in_store = item.get("bodyInStore", {}).get("BOOL", False)
    record = Record(
        id=item["id"]["S"],
        subject=item["subject"]["S"],
        tags=[tag["S"] for tag in item["tags"]["L"]],
        body="" if body_in_store else item["body"]["S"],
        fields=json.loads(item["fieldsJson"]["S"]),
        source=item["source"]["S"],  # type: ignore[arg-type]  # Validated by the model.
        version=int(item["version"]["N"]),
        created_at=datetime.fromisoformat(item["createdAt"]["S"]),
        last_edited_at=datetime.fromisoformat(item["lastEditedAt"]["S"]),
        sha256=item["sha256"]["S"],
    )
    return StoredRecord(
        record,
        body_in_store=body_in_store,
        deleted=item.get("deleted", {}).get("BOOL", False),
    )


class DynamoDbMemoryRepository:
    """Stores memory in the table described in ADR 0010."""

    def __init__(self, client: DynamoDBClient, table_name: str) -> None:
        self._client = client
        self._table_name = table_name

    def top_level_folders(self, user_id: str) -> list[str]:
        paths: list[str] = []
        pages = self._client.get_paginator("query").paginate(
            TableName=self._table_name,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={
                ":pk": {"S": user_partition_key(user_id)},
                ":prefix": {"S": _FOLDER_PREFIX},
            },
            ProjectionExpression="sk",
        )
        for page in pages:
            for item in page.get("Items", []):
                path = item["sk"]["S"].removeprefix(_FOLDER_PREFIX)
                if "/" not in path:
                    paths.append(path)
        return paths

    def save_folder(self, user_id: str, folder: Folder) -> None:
        updated_at = folder.updated_at.isoformat()
        update: UpdateTypeDef = {
            "TableName": self._table_name,
            "Key": _folder_key(user_id, folder.path),
            "UpdateExpression": (
                "SET description = :description, updatedAt = :updatedAt, "
                "createdAt = if_not_exists(createdAt, :updatedAt)"
            ),
            "ExpressionAttributeValues": {
                ":description": {"S": folder.description},
                ":updatedAt": {"S": updated_at},
            },
        }
        folder_name = top_level(folder.path)
        if folder_name == folder.path:
            self._client.update_item(**update)
            return

        try:
            self._client.transact_write_items(
                TransactItems=[
                    {"Update": update},
                    {
                        "ConditionCheck": {
                            "TableName": self._table_name,
                            "Key": _folder_key(user_id, folder_name),
                            "ConditionExpression": "attribute_exists(pk)",
                        }
                    },
                ]
            )
        except self._client.exceptions.TransactionCanceledException as exc:
            reasons = exc.response.get("CancellationReasons", [])
            if len(reasons) > 1 and reasons[1].get("Code") == "ConditionalCheckFailed":
                raise TopLevelFolderMissingError from exc
            raise

    def current_record(self, user_id: str, record_id: str) -> StoredRecord | None:
        item = self._client.get_item(
            TableName=self._table_name,
            Key={"pk": {"S": user_partition_key(user_id)}, "sk": {"S": record_sort_key(record_id)}},
            ConsistentRead=True,
        ).get("Item")
        return _stored_record(item) if item else None

    def save_record(self, user_id: str, stored: StoredRecord, expected_version: int | None) -> None:
        record = stored.record
        pk: AttributeValueTypeDef = {"S": user_partition_key(user_id)}
        attributes = _record_attributes(stored)
        if expected_version is None:
            current_condition: dict[str, object] = {
                "ConditionExpression": "attribute_not_exists(pk)"
            }
        else:
            current_condition = {
                "ConditionExpression": "version = :expected",
                "ExpressionAttributeValues": {":expected": {"N": str(expected_version)}},
            }
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": {
                                "pk": pk,
                                "sk": {"S": record_sort_key(record.id)},
                                # Only live current records are indexed for listing and search.
                                **({} if stored.deleted else {"activePath": {"S": record.id}}),
                                **attributes,
                            },
                            **current_condition,  # type: ignore[typeddict-item]
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": {
                                "pk": pk,
                                "sk": {"S": _version_sort_key(record.id, record.version)},
                                **attributes,
                            },
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                    {
                        "ConditionCheck": {
                            "TableName": self._table_name,
                            "Key": _folder_key(user_id, top_level(record.id)),
                            "ConditionExpression": "attribute_exists(pk)",
                        }
                    },
                ]
            )
        except self._client.exceptions.TransactionCanceledException as exc:
            codes = [reason.get("Code") for reason in exc.response.get("CancellationReasons", [])]
            if len(codes) == 3 and codes[2] == "ConditionalCheckFailed":
                raise TopLevelFolderMissingError from exc
            if "ConditionalCheckFailed" in codes[:2]:
                raise RecordChangedError from exc
            raise

    def records(self, user_id: str, refs: Sequence[RecordRef]) -> dict[RecordRef, StoredRecord]:
        by_sort_key = {_ref_sort_key(ref): ref for ref in refs}
        found: dict[RecordRef, StoredRecord] = {}
        request: dict[str, KeysAndAttributesTypeDef] = {
            self._table_name: {
                "Keys": [
                    {"pk": {"S": user_partition_key(user_id)}, "sk": {"S": sort_key}}
                    for sort_key in by_sort_key
                ],
                "ConsistentRead": True,
            }
        }
        for _ in range(_BATCH_GET_ATTEMPTS):
            response = self._client.batch_get_item(RequestItems=request)
            for item in response.get("Responses", {}).get(self._table_name, []):
                found[by_sort_key[item["sk"]["S"]]] = _stored_record(item)
            unprocessed = response.get("UnprocessedKeys", {})
            if not unprocessed:
                return found
            # The unprocessed keys come back in the shape the request takes.
            request = cast("dict[str, KeysAndAttributesTypeDef]", unprocessed)
        raise RuntimeError("DynamoDB left keys unprocessed after retries.")

    def history(
        self, user_id: str, record_id: str, before_version: int | None, limit: int
    ) -> list[HistoryEntry]:
        highest = 10**_VERSION_DIGITS - 1 if before_version is None else before_version - 1
        if highest < 1:
            return []
        entries: list[HistoryEntry] = []
        query: dict[str, object] = {
            "TableName": self._table_name,
            "KeyConditionExpression": "pk = :pk AND sk BETWEEN :lowest AND :highest",
            "ExpressionAttributeValues": {
                ":pk": {"S": user_partition_key(user_id)},
                ":lowest": {"S": _version_sort_key(record_id, 1)},
                ":highest": {"S": _version_sort_key(record_id, highest)},
            },
            "ExpressionAttributeNames": {
                "#version": "version",
                "#editedAt": "lastEditedAt",
                "#source": "source",
                "#subject": "subject",
                "#sha256": "sha256",
                "#deleted": "deleted",
            },
            "ProjectionExpression": "#version, #editedAt, #source, #subject, #sha256, #deleted",
            "ScanIndexForward": False,
        }
        # A page can stop at 1 MB before reaching the limit, so keep reading until it does.
        while len(entries) < limit:
            response = self._client.query(**query, Limit=limit - len(entries))  # type: ignore[arg-type]
            entries.extend(
                HistoryEntry(
                    version=int(item["version"]["N"]),
                    edited_at=datetime.fromisoformat(item["lastEditedAt"]["S"]),
                    source=item["source"]["S"],  # type: ignore[arg-type]  # Validated by the model.
                    subject=item["subject"]["S"],
                    sha256=item["sha256"]["S"],
                    deleted=item.get("deleted", {}).get("BOOL", False),
                )
                for item in response.get("Items", [])
            )
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            query["ExclusiveStartKey"] = last_key
        return entries

    def index_entries(self, user_id: str, path: str | None) -> list[IndexEntry]:
        values: dict[str, AttributeValueTypeDef] = {":pk": {"S": user_partition_key(user_id)}}
        condition = "pk = :pk"
        if path is not None:
            condition += " AND begins_with(activePath, :prefix)"
            values[":prefix"] = {"S": f"{path}/"}
        pages = self._client.get_paginator("query").paginate(
            TableName=self._table_name,
            IndexName=_PATH_INDEX,
            KeyConditionExpression=condition,
            ExpressionAttributeValues=values,
            ExpressionAttributeNames={
                "#path": "activePath",
                "#subject": "subject",
                "#tags": "tags",
                "#editedAt": "lastEditedAt",
            },
            ProjectionExpression="#path, #subject, #tags, #editedAt",
        )
        return [
            IndexEntry(
                id=item["activePath"]["S"],
                subject=item["subject"]["S"],
                tags=[tag["S"] for tag in item["tags"]["L"]],
                last_edited_at=datetime.fromisoformat(item["lastEditedAt"]["S"]),
            )
            for page in pages
            for item in page.get("Items", [])
        ]

    def folders(self, user_id: str, path: str | None) -> list[Folder]:
        pages = self._client.get_paginator("query").paginate(
            TableName=self._table_name,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={
                ":pk": {"S": user_partition_key(user_id)},
                ":prefix": {"S": f"{_FOLDER_PREFIX}{path or ''}"},
            },
        )
        folders: list[Folder] = []
        for page in pages:
            for item in page.get("Items", []):
                folder_path = item["sk"]["S"].removeprefix(_FOLDER_PREFIX)
                # The prefix also matches siblings such as `profiles` for `profile`.
                if path is None or folder_path == path or folder_path.startswith(f"{path}/"):
                    folders.append(
                        Folder(
                            path=folder_path,
                            description=item["description"]["S"],
                            updated_at=datetime.fromisoformat(item["updatedAt"]["S"]),
                        )
                    )
        return folders
