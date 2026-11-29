from collections.abc import Sequence

from mcp_server.memory.models import Folder, HistoryEntry, IndexEntry, top_level
from mcp_server.memory.service import (
    RecordChangedError,
    RecordRef,
    StoredRecord,
    TopLevelFolderMissingError,
)


class InMemoryBodyStore:
    """Keeps large bodies in a dictionary keyed by owner and hash, like the S3 adapter."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put(self, user_id: str, sha256: str, body: bytes) -> None:
        self.objects[(user_id, sha256)] = body

    def get(self, user_id: str, sha256: str) -> bytes | None:
        return self.objects.get((user_id, sha256))


class InMemoryMemoryRepository:
    """Keeps each user's memory in dictionaries, with the same rules as the DynamoDB adapter."""

    def __init__(self) -> None:
        self.folders_by_user: dict[str, dict[str, Folder]] = {}
        self.current: dict[str, dict[str, StoredRecord]] = {}
        self.versions: dict[str, dict[tuple[str, int], StoredRecord]] = {}

    def top_level_folders(self, user_id: str) -> list[str]:
        return [path for path in self.folders_by_user.get(user_id, {}) if "/" not in path]

    def save_folder(self, user_id: str, folder: Folder) -> None:
        folders = self.folders_by_user.setdefault(user_id, {})
        folder_name = top_level(folder.path)
        if folder_name != folder.path and folder_name not in folders:
            raise TopLevelFolderMissingError
        folders[folder.path] = folder

    def current_record(self, user_id: str, record_id: str) -> StoredRecord | None:
        return self.current.get(user_id, {}).get(record_id)

    def save_record(self, user_id: str, stored: StoredRecord, expected_version: int | None) -> None:
        record = stored.record
        current = self.current_record(user_id, record.id)
        if (current.record.version if current else None) != expected_version:
            raise RecordChangedError
        if top_level(record.id) not in self.folders_by_user.get(user_id, {}):
            raise TopLevelFolderMissingError
        self.current.setdefault(user_id, {})[record.id] = stored
        self.versions.setdefault(user_id, {})[(record.id, record.version)] = stored

    def records(self, user_id: str, refs: Sequence[RecordRef]) -> dict[RecordRef, StoredRecord]:
        found: dict[RecordRef, StoredRecord] = {}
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
                stored
                for (stored_id, version), stored in self.versions.get(user_id, {}).items()
                if stored_id == record_id and (before_version is None or version < before_version)
            ),
            key=lambda stored: stored.record.version,
            reverse=True,
        )
        return [
            HistoryEntry(
                version=stored.record.version,
                edited_at=stored.record.last_edited_at,
                source=stored.record.source,
                subject=stored.record.subject,
                sha256=stored.record.sha256,
                deleted=stored.deleted,
            )
            for stored in versions[:limit]
        ]

    def index_entries(self, user_id: str, path: str | None) -> list[IndexEntry]:
        return [
            IndexEntry(
                id=stored.record.id,
                subject=stored.record.subject,
                tags=stored.record.tags,
                last_edited_at=stored.record.last_edited_at,
            )
            for stored in self.current.get(user_id, {}).values()
            if not stored.deleted and (path is None or stored.record.id.startswith(f"{path}/"))
        ]

    def folders(self, user_id: str, path: str | None) -> list[Folder]:
        return [
            folder
            for folder in self.folders_by_user.get(user_id, {}).values()
            if path is None or folder.path == path or folder.path.startswith(f"{path}/")
        ]


class FailingMemoryRepository(InMemoryMemoryRepository):
    """Fails every folder write, as the table would during an outage."""

    def save_folder(self, user_id: str, folder: Folder) -> None:
        raise RuntimeError("table unavailable: arn:aws:dynamodb:us-east-1:111122223333:table/x")
