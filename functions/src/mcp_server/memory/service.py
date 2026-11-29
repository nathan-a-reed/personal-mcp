from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from pydantic import TypeAdapter, ValidationError

from mcp_server.memory.errors import InvalidInputError, TopLevelFolderNotFoundError
from mcp_server.memory.models import PATH_RULES, Folder, FolderDescription, FolderPath, top_level

Clock = Callable[[], datetime]


class TopLevelFolderMissingError(Exception):
    """Raised by a repository when a nested folder's top-level folder does not exist."""


class MemoryRepository(Protocol):
    """Where one user's memory is stored. Every method is scoped to `user_id`."""

    def top_level_folders(self, user_id: str) -> list[str]: ...

    def save_folder(self, user_id: str, folder: Folder) -> None:
        """Create or update a folder.

        Raises `TopLevelFolderMissingError` if the folder is nested and its top-level
        folder does not exist.
        """
        ...


_folder_path: TypeAdapter[str] = TypeAdapter(FolderPath)
_folder_description: TypeAdapter[str] = TypeAdapter(FolderDescription)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validate(adapter: TypeAdapter[str], value: str, rules: str) -> str:
    try:
        return adapter.validate_python(value)
    except ValidationError as exc:
        raise InvalidInputError(rules) from exc


class MemoryService:
    """The memory bank's rules, independent of MCP and DynamoDB."""

    def __init__(self, repository: MemoryRepository, clock: Clock = _utc_now) -> None:
        self._repository = repository
        self._clock = clock

    def describe_folder(self, user_id: str, path: str, description: str) -> Folder:
        """Set a folder's description. Describing a top-level folder creates it."""
        folder = Folder(
            path=_validate(_folder_path, path, PATH_RULES),
            description=_validate(
                _folder_description, description, "Descriptions are 1-500 characters."
            ),
            updated_at=self._clock(),
        )
        try:
            self._repository.save_folder(user_id, folder)
        except TopLevelFolderMissingError as exc:
            folder_name = top_level(folder.path)
            existing = self._repository.top_level_folders(user_id)
            raise TopLevelFolderNotFoundError(folder_name, existing) from exc
        return folder
