from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import boto3
import pytest
from moto import mock_aws

from mcp_server.memory.body_store import S3BodyStore
from mcp_server.memory.repository import DynamoDbMemoryRepository
from mcp_server.memory.service import MemoryService
from purge_record import RecordPurger, main

from .test_memory_repository import TABLE, create_table

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_s3.client import S3Client

BUCKET = "memory-bodies"
USER = "user-a"
LARGE = "x" * 40_000
SHARED = "s" * 40_000


@dataclass
class Memory:
    service: MemoryService
    dynamodb: DynamoDBClient
    s3: S3Client
    purger: RecordPurger

    def put(
        self, record_id: str, body: str, user: str = USER, expected_version: int | None = None
    ) -> None:
        self.service.put_record(
            user,
            record_id,
            subject="s",
            body=body,
            source="user_verbatim",
            expected_version=expected_version,
        )

    def table_keys(self, user: str = USER) -> list[str]:
        items = self.dynamodb.query(
            TableName=TABLE,
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues={":pk": {"S": f"USER#{user}"}},
        )["Items"]
        return sorted(item["sk"]["S"] for item in items)

    def object_versions(self) -> list[str]:
        response = self.s3.list_object_versions(Bucket=BUCKET)
        entries = [*response.get("Versions", []), *response.get("DeleteMarkers", [])]
        return [entry["Key"] for entry in entries]


@pytest.fixture
def memory(monkeypatch: pytest.MonkeyPatch) -> Iterator[Memory]:
    """Memory backed by moto: a table like the Data stack's and a versioned bucket."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        dynamodb = boto3.client("dynamodb", region_name="us-east-1")
        create_table(dynamodb)
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
        service = MemoryService(DynamoDbMemoryRepository(dynamodb, TABLE), S3BodyStore(s3, BUCKET))
        for user in (USER, "user-b"):
            service.describe_folder(user, "profile", "About the user.")
        yield Memory(service, dynamodb, s3, RecordPurger(dynamodb, s3, TABLE, BUCKET))


def run(memory: Memory, record_id: str, answer: str | None = None) -> int:
    argv = ["--table", TABLE, "--bucket", BUCKET, "--user", USER, "--record", record_id]
    return main(argv, confirm=lambda _: answer or record_id, purger=memory.purger)


def test_removes_the_current_item_and_every_version(memory: Memory) -> None:
    memory.put("profile/contact", "first")
    memory.put("profile/contact", "second", expected_version=1)
    memory.service.delete_record(USER, "profile/contact", expected_version=2)
    memory.put("profile/other", "kept")

    assert run(memory, "profile/contact") == 0

    assert memory.table_keys() == [
        "DIR#profile",
        "REC#profile/other",
        "VER#profile/other#0000000001",
    ]


def test_removes_every_version_of_a_body_only_this_record_uses(memory: Memory) -> None:
    memory.put("profile/notes", LARGE)
    memory.put("profile/notes", "small", expected_version=1)
    memory.put("profile/notes", LARGE, expected_version=2)

    assert run(memory, "profile/notes") == 0

    assert memory.object_versions() == []


def test_keeps_a_body_another_record_still_uses(memory: Memory) -> None:
    memory.put("profile/notes", SHARED)
    memory.put("profile/copy", SHARED)
    plan = memory.purger.plan(USER, "profile/notes")

    assert run(memory, "profile/notes") == 0

    assert plan is not None
    assert len(plan.bodies_kept) == 1
    assert plan.bodies_to_delete == []
    [copy] = memory.service.get_records(USER, ["profile/copy"]).records
    assert copy.body == SHARED


def test_does_not_match_a_record_whose_id_starts_with_the_same_text(memory: Memory) -> None:
    memory.put("profile/contact", "a")
    memory.put("profile/contact-2", "b")

    assert run(memory, "profile/contact") == 0

    assert memory.table_keys() == [
        "DIR#profile",
        "REC#profile/contact-2",
        "VER#profile/contact-2#0000000001",
    ]


def test_reports_an_unknown_record_and_deletes_nothing(
    memory: Memory, capsys: pytest.CaptureFixture[str]
) -> None:
    memory.put("profile/contact", "a")

    assert run(memory, "profile/unknown") == 1

    assert "no record" in capsys.readouterr().out
    assert len(memory.table_keys()) == 3


def test_deletes_nothing_unless_the_record_id_is_typed_back(memory: Memory) -> None:
    memory.put("profile/notes", LARGE)

    assert run(memory, "profile/notes", answer="yes") == 2

    assert len(memory.table_keys()) == 3
    assert len(memory.object_versions()) == 1


def test_leaves_another_users_record_with_the_same_id(memory: Memory) -> None:
    memory.put("profile/notes", LARGE)
    memory.put("profile/notes", LARGE, user="user-b")

    assert run(memory, "profile/notes") == 0

    assert memory.table_keys("user-b") == [
        "DIR#profile",
        "REC#profile/notes",
        "VER#profile/notes#0000000001",
    ]
    [record] = memory.service.get_records("user-b", ["profile/notes"]).records
    assert record.body == LARGE
