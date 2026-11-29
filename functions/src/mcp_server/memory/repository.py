from typing import TYPE_CHECKING

from mcp_server.memory.models import Folder, top_level
from mcp_server.memory.service import TopLevelFolderMissingError

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.type_defs import UpdateTypeDef

# Key layout from ADR 0010. Every item of a user shares one partition key.
_FOLDER_PREFIX = "DIR#"


def _user_key(user_id: str) -> str:
    return f"USER#{user_id}"


def _folder_key(user_id: str, path: str) -> dict[str, dict[str, str]]:
    return {"pk": {"S": _user_key(user_id)}, "sk": {"S": f"{_FOLDER_PREFIX}{path}"}}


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
                ":pk": {"S": _user_key(user_id)},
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
