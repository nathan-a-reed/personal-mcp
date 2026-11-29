from collections.abc import Sequence

from mcp_server.memory.models import Folder, HistoryEntry, Record, top_level
from mcp_server.memory.service import RecordChangedError, RecordRef, TopLevelFolderMissingError


class InMemoryMemoryRepository:
    """Keeps each user's memory in dictionaries, with the same rules as the DynamoDB adapter."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[str, Folder]] = {}
        self.current: dict[str, dict[str, Record]] = {}
        self.versions: dict[str, dict[tuple[str, int], Record]] = {}

    def top_level_folders(self, user_id: str) -> list[str]:
        return [path for path in self.folders.get(user_id, {}) if "/" not in path]

    def save_folder(self, user_id: str, folder: Folder) -> None:
        folders = self.folders.setdefault(user_id, {})
        folder_name = top_level(folder.path)
        if folder_name != folder.path and folder_name not in folders:
            raise TopLevelFolderMissingError
        folders[folder.path] = folder

    def current_record(self, user_id: str, record_id: str) -> Record | None:
        return self.current.get(user_id, {}).get(record_id)

    def save_record(self, user_id: str, record: Record, expected_version: int | None) -> None:
        current = self.current_record(user_id, record.id)
        if (current.version if current else None) != expected_version:
            raise RecordChangedError
        if top_level(record.id) not in self.folders.get(user_id, {}):
            raise TopLevelFolderMissingError
        self.current.setdefault(user_id, {})[record.id] = record
        self.versions.setdefault(user_id, {})[(record.id, record.version)] = record

    def records(self, user_id: str, refs: Sequence[RecordRef]) -> dict[RecordRef, Record]:
        found: dict[RecordRef, Record] = {}
        for ref in refs:
            if ref.version is None:
                record = self.current_record(user_id, ref.id)
            else:
                record = self.versions.get(user_id, {}).get((ref.id, ref.version))
            if record is not None:
                found[ref] = record
        return found

    def history(
        self, user_id: str, record_id: str, before_version: int | None, limit: int
    ) -> list[HistoryEntry]:
        versions = sorted(
            (
                record
                for (stored_id, version), record in self.versions.get(user_id, {}).items()
                if stored_id == record_id and (before_version is None or version < before_version)
            ),
            key=lambda record: record.version,
            reverse=True,
        )
        return [
            HistoryEntry(
                version=record.version,
                edited_at=record.last_edited_at,
                source=record.source,
                subject=record.subject,
                sha256=record.sha256,
            )
            for record in versions[:limit]
        ]


class FailingMemoryRepository(InMemoryMemoryRepository):
    """Fails every folder write, as the table would during an outage."""

    def save_folder(self, user_id: str, folder: Folder) -> None:
        raise RuntimeError("table unavailable: arn:aws:dynamodb:us-east-1:111122223333:table/x")
