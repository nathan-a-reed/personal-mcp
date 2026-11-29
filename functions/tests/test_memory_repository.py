from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import boto3
import pytest
from moto import mock_aws

from mcp_server.memory.models import Folder
from mcp_server.memory.repository import DynamoDbMemoryRepository
from mcp_server.memory.service import TopLevelFolderMissingError

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

TABLE = "memory"
EARLIER = datetime(2026, 11, 1, tzinfo=UTC)
LATER = datetime(2026, 11, 29, tzinfo=UTC)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[DynamoDBClient]:
    """A table shaped like the Data stack's, in moto's in-memory DynamoDB."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        dynamodb = boto3.client("dynamodb", region_name="us-east-1")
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
