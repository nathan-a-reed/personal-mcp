from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import boto3
import pytest
from moto import mock_aws

from mcp_server.memory.models import Folder, Record
from mcp_server.memory.repository import DynamoDbMemoryRepository
from mcp_server.memory.service import (
    RecordChangedError,
    RecordRef,
    StoredRecord,
    TopLevelFolderMissingError,
    body_sha256,
)

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

TABLE = "memory"
EARLIER = datetime(2026, 11, 1, tzinfo=UTC)
LATER = datetime(2026, 11, 29, tzinfo=UTC)


def create_table(dynamodb: DynamoDBClient) -> None:
    """A table shaped like the Data stack's."""
    dynamodb.create_table(
        TableName=TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "activePath", "AttributeType": "S"},
        ],
        KeySchema=[
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "ByPath",
                "KeySchema": [
                    {"AttributeName": "pk", "KeyType": "HASH"},
                    {"AttributeName": "activePath", "KeyType": "RANGE"},
                ],
                "Projection": {
                    "ProjectionType": "INCLUDE",
                    "NonKeyAttributes": ["subject", "tags", "lastEditedAt"],
                },
            }
        ],
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[DynamoDBClient]:
    """The table in moto's in-memory DynamoDB."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        dynamodb = boto3.client("dynamodb", region_name="us-east-1")
        create_table(dynamodb)
        yield dynamodb


@pytest.fixture
def repository(client: DynamoDBClient) -> DynamoDbMemoryRepository:
    return DynamoDbMemoryRepository(client, TABLE)


def folder(path: str, description: str = "A description.", at: datetime = LATER) -> Folder:
    return Folder(path=path, description=description, updated_at=at)


def stored_folder(client: DynamoDBClient, user_id: str, path: str) -> dict[str, str]:
    item = client.get_item(
        TableName=TABLE, Key={"pk": {"S": f"USER#{user_id}"}, "sk": {"S": f"DIR#{path}"}}
    ).get("Item", {})
    return {name: value["S"] for name, value in item.items()}


def test_stores_a_top_level_folder_under_the_users_partition(
    repository: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    repository.save_folder("user-a", folder("profile", "About the user."))

    assert stored_folder(client, "user-a", "profile") == {
        "pk": "USER#user-a",
        "sk": "DIR#profile",
        "description": "About the user.",
        "createdAt": LATER.isoformat(),
        "updatedAt": LATER.isoformat(),
    }


def test_lists_only_top_level_folders(repository: DynamoDbMemoryRepository) -> None:
    repository.save_folder("user-a", folder("profile"))
    repository.save_folder("user-a", folder("conventions"))
    repository.save_folder("user-a", folder("profile/work-history"))

    assert sorted(repository.top_level_folders("user-a")) == ["conventions", "profile"]


def test_stores_a_nested_folder_when_its_top_level_folder_exists(
    repository: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    repository.save_folder("user-a", folder("profile"))

    repository.save_folder("user-a", folder("profile/work-history", "Past roles."))

    assert stored_folder(client, "user-a", "profile/work-history")["description"] == "Past roles."


def test_refuses_a_nested_folder_without_its_top_level_folder(
    repository: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    with pytest.raises(TopLevelFolderMissingError):
        repository.save_folder("user-a", folder("profile/work-history"))

    assert stored_folder(client, "user-a", "profile/work-history") == {}


def test_keeps_the_creation_time_when_a_description_changes(
    repository: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    repository.save_folder("user-a", folder("profile", "First.", at=EARLIER))

    repository.save_folder("user-a", folder("profile", "Second.", at=LATER))

    stored = stored_folder(client, "user-a", "profile")
    assert stored["description"] == "Second."
    assert stored["createdAt"] == EARLIER.isoformat()
    assert stored["updatedAt"] == LATER.isoformat()


def test_one_user_cannot_see_or_nest_under_another_users_folders(
    repository: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    repository.save_folder("user-a", folder("profile"))

    with pytest.raises(TopLevelFolderMissingError):
        repository.save_folder("user-b", folder("profile/contact"))

    assert repository.top_level_folders("user-b") == []
    assert stored_folder(client, "user-b", "profile/contact") == {}


def record(
    version: int = 1, body: str = "Email: owner@example.com", **changes: Any
) -> StoredRecord:
    values: dict[str, Any] = {
        "id": "profile/contact",
        "subject": "Contact details",
        "tags": ["contact", "email"],
        "body": body,
        "fields": {"email": "owner@example.com", "rate": 0.1, "nested": {"list": [1, None]}},
        "source": "user_verbatim",
        "version": version,
        "created_at": EARLIER,
        "last_edited_at": LATER,
        "sha256": body_sha256(body),
    }
    values.update(changes)
    return StoredRecord(Record(**values))


@pytest.fixture
def with_profile(repository: DynamoDbMemoryRepository) -> DynamoDbMemoryRepository:
    repository.save_folder("user-a", folder("profile"))
    return repository


def stored_item(client: DynamoDBClient, sort_key: str) -> dict[str, Any]:
    return client.get_item(
        TableName=TABLE, Key={"pk": {"S": "USER#user-a"}, "sk": {"S": sort_key}}
    ).get("Item", {})


def test_stores_a_new_record_as_current_and_as_version_one(
    with_profile: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)

    current = stored_item(client, "REC#profile/contact")
    version = stored_item(client, "VER#profile/contact#0000000001")
    assert current["activePath"] == {"S": "profile/contact"}
    assert "activePath" not in version
    assert current["body"] == version["body"] == {"S": "Email: owner@example.com"}


def test_round_trips_a_record_exactly(with_profile: DynamoDbMemoryRepository) -> None:
    written = record(body="  Line one\n\tindented — “quoted” 名前 🙂\r\n", tags=[])
    with_profile.save_record("user-a", written, expected_version=None)

    assert with_profile.current_record("user-a", "profile/contact") == written


def test_round_trips_an_empty_body(with_profile: DynamoDbMemoryRepository) -> None:
    written = record(body="")
    with_profile.save_record("user-a", written, expected_version=None)

    assert with_profile.current_record("user-a", "profile/contact") == written


def test_refuses_to_create_a_record_that_exists(with_profile: DynamoDbMemoryRepository) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)

    with pytest.raises(RecordChangedError):
        with_profile.save_record("user-a", record(body="Other"), expected_version=None)


def test_updates_only_from_the_current_version(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    with_profile.save_record("user-a", record(2, "Second"), expected_version=1)

    with pytest.raises(RecordChangedError):
        with_profile.save_record("user-a", record(2, "Stale"), expected_version=1)

    current = with_profile.current_record("user-a", "profile/contact")
    assert current is not None
    assert (current.record.version, current.record.body) == (2, "Second")


def test_refuses_a_record_without_its_top_level_folder(
    repository: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    with pytest.raises(TopLevelFolderMissingError):
        repository.save_record("user-a", record(), expected_version=None)

    assert stored_item(client, "REC#profile/contact") == {}
    assert stored_item(client, "VER#profile/contact#0000000001") == {}


def test_gets_current_and_past_versions_in_one_call(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    with_profile.save_record("user-a", record(2, "Second"), expected_version=1)
    refs = [
        RecordRef("profile/contact"),
        RecordRef("profile/contact", 1),
        RecordRef("profile/contact", 3),
        RecordRef("profile/unknown"),
    ]

    found = with_profile.records("user-a", refs)

    assert {ref: found[ref].record.body for ref in found} == {
        refs[0]: "Second",
        refs[1]: "Email: owner@example.com",
    }


def test_lists_history_newest_first_below_a_version(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    for version in range(2, 13):
        with_profile.save_record("user-a", record(version, f"v{version}"), version - 1)

    newest = with_profile.history("user-a", "profile/contact", before_version=None, limit=3)
    older = with_profile.history("user-a", "profile/contact", before_version=10, limit=3)
    oldest = with_profile.history("user-a", "profile/contact", before_version=2, limit=3)

    assert [entry.version for entry in newest] == [12, 11, 10]
    assert [entry.version for entry in older] == [9, 8, 7]
    assert [entry.version for entry in oldest] == [1]


def test_lists_history_of_one_record_only(with_profile: DynamoDbMemoryRepository) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    with_profile.save_record("user-a", record(id="profile/contact-2"), expected_version=None)

    history = with_profile.history("user-a", "profile/contact", before_version=None, limit=10)

    assert [entry.version for entry in history] == [1]


def test_one_user_cannot_read_or_overwrite_another_users_records(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    with_profile.save_folder("user-b", folder("profile"))

    assert with_profile.current_record("user-b", "profile/contact") is None
    assert with_profile.records("user-b", [RecordRef("profile/contact", 1)]) == {}
    assert with_profile.history("user-b", "profile/contact", None, 10) == []
    with pytest.raises(RecordChangedError):
        with_profile.save_record("user-b", record(2, "B"), expected_version=1)
    current = with_profile.current_record("user-a", "profile/contact")
    assert current is not None
    assert current.record.body == "Email: owner@example.com"


def test_stores_a_flag_instead_of_a_body_kept_in_the_body_store(
    with_profile: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    large = record(body="x" * 40_000)
    offloaded = StoredRecord(large.record.model_copy(update={"body": ""}), body_in_store=True)

    with_profile.save_record("user-a", offloaded, expected_version=None)

    item = stored_item(client, "REC#profile/contact")
    assert "body" not in item
    assert item["bodyInStore"] == {"BOOL": True}
    assert with_profile.current_record("user-a", "profile/contact") == offloaded


def test_indexes_only_current_live_records(
    with_profile: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    with_profile.save_record("user-a", record(2, "Second"), expected_version=1)
    # A deleted record keeps its current item without `activePath`.
    client.put_item(
        TableName=TABLE,
        Item={
            "pk": {"S": "USER#user-a"},
            "sk": {"S": "REC#profile/deleted"},
            "subject": {"S": "Deleted"},
            "tags": {"L": []},
            "lastEditedAt": {"S": LATER.isoformat()},
        },
    )

    entries = with_profile.index_entries("user-a", None)

    assert [(entry.id, entry.subject, entry.tags) for entry in entries] == [
        ("profile/contact", "Contact details", ["contact", "email"])
    ]


def test_lists_index_entries_under_a_folder_but_not_its_siblings(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_folder("user-a", folder("profiles"))
    with_profile.save_record("user-a", record(), expected_version=None)
    with_profile.save_record("user-a", record(id="profiles/other"), expected_version=None)

    entries = with_profile.index_entries("user-a", "profile")

    assert [entry.id for entry in entries] == ["profile/contact"]


def test_lists_a_folder_and_its_descendants_but_not_its_siblings(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_folder("user-a", folder("profile/work-history"))
    with_profile.save_folder("user-a", folder("profiles"))

    folders = with_profile.folders("user-a", "profile")

    assert sorted(f.path for f in folders) == ["profile", "profile/work-history"]
    assert len(with_profile.folders("user-a", None)) == 3


def test_one_user_cannot_list_another_users_index_entries_or_folders(
    with_profile: DynamoDbMemoryRepository,
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)

    assert with_profile.index_entries("user-b", None) == []
    assert with_profile.folders("user-b", None) == []


def test_a_deleted_current_record_leaves_the_index_and_returns_when_restored(
    with_profile: DynamoDbMemoryRepository, client: DynamoDBClient
) -> None:
    with_profile.save_record("user-a", record(), expected_version=None)
    deletion = StoredRecord(record(2).record, deleted=True)

    with_profile.save_record("user-a", deletion, expected_version=1)

    item = stored_item(client, "REC#profile/contact")
    assert "activePath" not in item
    assert item["deleted"] == {"BOOL": True}
    assert with_profile.index_entries("user-a", None) == []
    assert with_profile.current_record("user-a", "profile/contact") == deletion
    history = with_profile.history("user-a", "profile/contact", None, 10)
    assert [(entry.version, entry.deleted) for entry in history] == [(2, True), (1, False)]

    with_profile.save_record("user-a", record(3), expected_version=2)

    assert [entry.id for entry in with_profile.index_entries("user-a", None)] == ["profile/contact"]
