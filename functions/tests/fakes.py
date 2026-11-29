from mcp_server.memory.models import Folder, top_level
from mcp_server.memory.service import TopLevelFolderMissingError


class InMemoryMemoryRepository:
    """Keeps each user's memory in a dictionary, with the same rules as the DynamoDB adapter."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[str, Folder]] = {}

    def top_level_folders(self, user_id: str) -> list[str]:
        return [path for path in self.folders.get(user_id, {}) if "/" not in path]

    def save_folder(self, user_id: str, folder: Folder) -> None:
        folders = self.folders.setdefault(user_id, {})
        folder_name = top_level(folder.path)
        if folder_name != folder.path and folder_name not in folders:
            raise TopLevelFolderMissingError
        folders[folder.path] = folder


class FailingMemoryRepository:
    """Fails every call, as the table would during an outage."""

    def top_level_folders(self, user_id: str) -> list[str]:
        raise RuntimeError("table unavailable: arn:aws:dynamodb:us-east-1:111122223333:table/x")

    def save_folder(self, user_id: str, folder: Folder) -> None:
        raise RuntimeError("table unavailable: arn:aws:dynamodb:us-east-1:111122223333:table/x")
