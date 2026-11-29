import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from pydantic import JsonValue, TypeAdapter, ValidationError

from mcp_server.memory.errors import (
    BodyIntegrityError,
    DeletionVersionError,
    FolderNotFoundError,
    InvalidInputError,
    RecordDeletedError,
    RecordNotFoundError,
    TopLevelFolderNotFoundError,
    VersionConflictError,
)
from mcp_server.memory.models import (
    INLINE_BODY_BYTES,
    MAX_BODY_BYTES,
    MAX_FIELDS_BYTES,
    MAX_GET_BODY_BYTES,
    MAX_GET_ENTRIES,
    PATH_RULES,
    RECORD_ID_RULES,
    DeletedEntry,
    DeleteResult,
    Folder,
    FolderDescription,
    FolderPath,
    FolderSummary,
    GetResult,
    HistoryEntry,
    HistoryPage,
    IndexEntry,
    Listing,
    Record,
    RecordContent,
    RecordId,
    RecordSummary,
    SearchPage,
    top_level,
)

Clock = Callable[[], datetime]

DEFAULT_HISTORY_LIMIT = 20
MAX_HISTORY_LIMIT = 50
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 100
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 50


class TopLevelFolderMissingError(Exception):
    """Raised by a repository when a write's top-level folder does not exist."""


class RecordChangedError(Exception):
    """Raised by a repository when a record is not at the version a write expected."""


@dataclass(frozen=True)
class RecordRef:
    """A record's current version (`version` is None) or one past version."""

    id: str
    version: int | None = None


@dataclass(frozen=True)
class StoredRecord:
    """A record as the table holds it.

    When `body_in_store` is true, the body is in the body store under the record's
    `sha256`, and `record.body` is empty. A `deleted` version keeps the content it deleted,
    but is not listed, searched, or returned by memory_get.
    """

    record: Record
    body_in_store: bool = False
    deleted: bool = False

    @property
    def restore_version(self) -> int:
        """For a deleted record, the last version before the delete."""
        return self.record.version - 1


class BodyStore(Protocol):
    """Holds bodies too large for the table, by owner and hash."""

    def put(self, user_id: str, sha256: str, body: bytes) -> None: ...

    def get(self, user_id: str, sha256: str) -> bytes | None:
        """The body's bytes, or None if there is no object for this hash."""
        ...


class MemoryRepository(Protocol):
    """Where one user's memory is stored. Every method is scoped to `user_id`."""

    def top_level_folders(self, user_id: str) -> list[str]: ...

    def save_folder(self, user_id: str, folder: Folder) -> None:
        """Create or update a folder.

        Raises `TopLevelFolderMissingError` if the folder is nested and its top-level
        folder does not exist.
        """
        ...

    def current_record(self, user_id: str, record_id: str) -> StoredRecord | None:
        """The record's current version, read with strong consistency."""
        ...

    def save_record(self, user_id: str, stored: StoredRecord, expected_version: int | None) -> None:
        """Store a new version as the current record, keeping every earlier version.

        `expected_version` is None for a new record. Raises `RecordChangedError` if the
        record is not at `expected_version`, and `TopLevelFolderMissingError` if its
        top-level folder does not exist.
        """
        ...

    def records(self, user_id: str, refs: Sequence[RecordRef]) -> dict[RecordRef, StoredRecord]:
        """The records that exist among `refs`, which are distinct."""
        ...

    def history(
        self, user_id: str, record_id: str, before_version: int | None, limit: int
    ) -> list[HistoryEntry]:
        """Up to `limit` versions older than `before_version`, newest first."""
        ...

    def index_entries(self, user_id: str, path: str | None) -> list[IndexEntry]:
        """Live current records under `path`, or all of them, from the index.

        The index is eventually consistent, so a record written moments ago can be missing.
        """
        ...

    def folders(self, user_id: str, path: str | None) -> list[Folder]:
        """The described folder at `path` and every described folder under it, or all."""
        ...


_folder_path: TypeAdapter[str] = TypeAdapter(FolderPath)
_folder_description: TypeAdapter[str] = TypeAdapter(FolderDescription)
_record_id: TypeAdapter[str] = TypeAdapter(RecordId)
_get_entry = re.compile(r"^(?P<id>[^@]+)(?:@(?P<version>[1-9][0-9]{0,9}))?$")


def body_sha256(body: str) -> str:
    """The hash stored with a record, so a reader can confirm the body is unchanged."""
    return hashlib.sha256(body.encode()).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utf8_size(text: str) -> int:
    try:
        return len(text.encode())
    except UnicodeEncodeError as exc:
        # JSON can carry lone surrogates, which no storage format accepts.
        raise InvalidInputError("Text must be valid Unicode.") from exc


def _is_child(path: str, prefix: str) -> bool:
    """Whether `path` is directly inside the folder whose paths start with `prefix`."""
    return path.startswith(prefix) and path != prefix and "/" not in path.removeprefix(prefix)


def _parse_offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    if not cursor.isdigit():
        raise InvalidInputError("cursor must be a next_cursor from an earlier call.")
    return int(cursor)


def _check_limit(limit: int, maximum: int) -> None:
    if not 1 <= limit <= maximum:
        raise InvalidInputError(f"limit must be 1-{maximum}.")


def _validate(adapter: TypeAdapter[str], value: str, rules: str) -> str:
    try:
        return adapter.validate_python(value)
    except ValidationError as exc:
        raise InvalidInputError(rules) from exc


class MemoryService:
    """The memory bank's rules, independent of MCP and AWS."""

    def __init__(
        self, repository: MemoryRepository, bodies: BodyStore, clock: Clock = _utc_now
    ) -> None:
        self._repository = repository
        self._bodies = bodies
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

    def put_record(
        self,
        user_id: str,
        record_id: str,
        *,
        subject: str,
        body: str,
        source: str,
        tags: Sequence[str] = (),
        fields: dict[str, JsonValue] | None = None,
        expected_version: int | None = None,
    ) -> Record:
        """Create a record, or update it if `expected_version` is its current version."""
        content = self._record_content(record_id, subject, body, source, tags, fields or {})
        current = self._repository.current_record(user_id, content.id)
        if current is not None and current.deleted:
            raise RecordDeletedError(content.id, current.restore_version)
        self._check_version(content.id, current, expected_version)
        now = self._clock()
        record = Record(
            **content.model_dump(),
            version=1 if current is None else current.record.version + 1,
            created_at=now if current is None else current.record.created_at,
            last_edited_at=now,
            sha256=body_sha256(content.body),
        )
        body_bytes = content.body.encode()
        if len(body_bytes) > INLINE_BODY_BYTES:
            # Written first, so the record never points at a missing body. If the record
            # write then fails, the object is unused but harmless (ADR 0010).
            self._bodies.put(user_id, record.sha256, body_bytes)
            stored = StoredRecord(record.model_copy(update={"body": ""}), body_in_store=True)
        else:
            stored = StoredRecord(record)
        self._save(user_id, stored, expected_version)
        return record

    def delete_record(self, user_id: str, record_id: str, expected_version: int) -> DeleteResult:
        """Mark a record deleted with a new version. Every earlier version is kept."""
        record_id = _validate(_record_id, record_id, RECORD_ID_RULES)
        current = self._live_current(user_id, record_id, expected_version)
        deletion = StoredRecord(
            current.record.model_copy(
                update={"version": expected_version + 1, "last_edited_at": self._clock()}
            ),
            body_in_store=current.body_in_store,
            deleted=True,
        )
        self._save(user_id, deletion, expected_version)
        return DeleteResult(
            id=record_id, version=deletion.record.version, restore_version=expected_version
        )

    def restore_record(
        self, user_id: str, record_id: str, version: int, expected_version: int
    ) -> Record:
        """Make a past version current again, as a new version; works on deleted records."""
        record_id = _validate(_record_id, record_id, RECORD_ID_RULES)
        current = self._repository.current_record(user_id, record_id)
        self._check_version(record_id, current, expected_version)
        past = self._repository.records(user_id, [RecordRef(record_id, version)]).get(
            RecordRef(record_id, version)
        )
        if past is None:
            raise RecordNotFoundError(f"{record_id}@{version}")
        if past.deleted:
            raise DeletionVersionError(record_id, version)
        restored = StoredRecord(
            past.record.model_copy(
                update={"version": expected_version + 1, "last_edited_at": self._clock()}
            ),
            body_in_store=past.body_in_store,
        )
        self._save(user_id, restored, expected_version)
        # A body in the store is shared by hash, so the restored version reads the same object.
        return self._full_record(user_id, record_id, restored)

    def _live_current(self, user_id: str, record_id: str, expected_version: int) -> StoredRecord:
        current = self._repository.current_record(user_id, record_id)
        self._check_version(record_id, current, expected_version)
        if current is None:
            raise RecordNotFoundError(record_id)
        if current.deleted:
            raise RecordDeletedError(record_id, current.restore_version)
        return current

    def _save(self, user_id: str, stored: StoredRecord, expected_version: int | None) -> None:
        record_id = stored.record.id
        try:
            self._repository.save_record(user_id, stored, expected_version)
        except RecordChangedError as exc:
            # Another write landed between the read and this one.
            latest = self._repository.current_record(user_id, record_id)
            if latest is None:
                raise RecordNotFoundError(record_id) from exc
            raise VersionConflictError(record_id, latest.record.version) from exc
        except TopLevelFolderMissingError as exc:
            folder_name = top_level(record_id)
            existing = self._repository.top_level_folders(user_id)
            raise TopLevelFolderNotFoundError(folder_name, existing) from exc

    def get_records(self, user_id: str, entries: Sequence[str]) -> GetResult:
        """The records named by `entries`, each `id` or `id@version`, exactly as stored."""
        if not 1 <= len(entries) <= MAX_GET_ENTRIES:
            raise InvalidInputError(f"Ask for 1-{MAX_GET_ENTRIES} records at a time.")
        refs = [self._parse_entry(entry) for entry in entries]
        found = self._repository.records(user_id, list(dict.fromkeys(refs)))
        records: list[Record] = []
        missing: list[str] = []
        deleted: list[DeletedEntry] = []
        total_bytes = 0
        for entry, ref in zip(entries, refs, strict=True):
            if ref not in found:
                missing.append(entry)
                continue
            if found[ref].deleted:
                deleted.append(
                    DeletedEntry(entry=entry, restore_version=found[ref].restore_version)
                )
                continue
            record = self._full_record(user_id, entry, found[ref])
            total_bytes += len(record.body.encode())
            if total_bytes > MAX_GET_BODY_BYTES:
                raise InvalidInputError(
                    "These records total more than 256 KB of body text; ask for fewer at a time."
                )
            records.append(record)
        return GetResult(records=records, missing=missing, deleted=deleted)

    def history(
        self,
        user_id: str,
        record_id: str,
        cursor: str | None = None,
        limit: int = DEFAULT_HISTORY_LIMIT,
    ) -> HistoryPage:
        """A record's versions, newest first, one page at a time."""
        record_id = _validate(_record_id, record_id, RECORD_ID_RULES)
        if not 1 <= limit <= MAX_HISTORY_LIMIT:
            raise InvalidInputError(f"limit must be 1-{MAX_HISTORY_LIMIT}.")
        before_version = self._parse_cursor(cursor)
        # One extra entry shows whether another page follows.
        entries = self._repository.history(user_id, record_id, before_version, limit + 1)
        if not entries and before_version is None:
            raise RecordNotFoundError(record_id)
        page = entries[:limit]
        has_more = len(entries) > limit
        return HistoryPage(
            entries=page, next_cursor=str(page[-1].version) if has_more and page else None
        )

    def list_folder(
        self,
        user_id: str,
        path: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> Listing:
        """The folders and records directly inside `path`, or the top-level folders."""
        if path is not None:
            path = _validate(_folder_path, path, PATH_RULES)
        offset = _parse_offset(cursor)
        _check_limit(limit, MAX_LIST_LIMIT)
        entries = self._repository.index_entries(user_id, path)
        described = {folder.path: folder for folder in self._repository.folders(user_id, path)}
        if path is not None and not entries and path not in described:
            raise FolderNotFoundError(path, self._repository.top_level_folders(user_id))

        prefix = f"{path}/" if path else ""
        children: dict[str, list[IndexEntry]] = {
            folder: [] for folder in described if _is_child(folder, prefix)
        }
        records: list[RecordSummary] = []
        for entry in entries:
            rest = entry.id.removeprefix(prefix)
            if "/" in rest:
                children.setdefault(prefix + rest.split("/", 1)[0], []).append(entry)
            else:
                records.append(
                    RecordSummary(
                        id=entry.id, subject=entry.subject, last_edited_at=entry.last_edited_at
                    )
                )
        folders = [
            FolderSummary(
                path=folder,
                description=described[folder].description if folder in described else None,
                record_count=len(beneath),
                last_edited_at=max((entry.last_edited_at for entry in beneath), default=None),
            )
            for folder, beneath in sorted(children.items())
        ]
        records.sort(key=lambda record: record.id)

        # Folders come first, then records; one cursor pages through both.
        page_end = offset + limit
        own = described.get(path) if path else None
        return Listing(
            path=path,
            description=own.description if own else None,
            folders=folders[offset:page_end],
            records=records[max(0, offset - len(folders)) : max(0, page_end - len(folders))],
            next_cursor=str(page_end) if page_end < len(folders) + len(records) else None,
        )

    def search(
        self,
        user_id: str,
        query: str | None = None,
        path: str | None = None,
        tags: Sequence[str] = (),
        cursor: str | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> SearchPage:
        """Live records whose ID, subject, or tags contain every query term, newest first."""
        if path is not None:
            path = _validate(_folder_path, path, PATH_RULES)
        offset = _parse_offset(cursor)
        _check_limit(limit, MAX_SEARCH_LIMIT)
        terms = (query or "").casefold().split()
        wanted_tags = {tag.casefold() for tag in tags}

        def matches(entry: IndexEntry) -> bool:
            entry_tags = {tag.casefold() for tag in entry.tags}
            text = " ".join([entry.id, entry.subject, *entry.tags]).casefold()
            return wanted_tags <= entry_tags and all(term in text for term in terms)

        results = sorted(
            filter(matches, self._repository.index_entries(user_id, path)),
            key=lambda entry: (entry.last_edited_at, entry.id),
            reverse=True,
        )
        page_end = offset + limit
        return SearchPage(
            results=results[offset:page_end],
            next_cursor=str(page_end) if page_end < len(results) else None,
        )

    def _full_record(self, user_id: str, entry: str, stored: StoredRecord) -> Record:
        """The record with its body, after checking the body against the stored hash."""
        record = stored.record
        if stored.body_in_store:
            body = self._bodies.get(user_id, record.sha256)
        else:
            body = record.body.encode()
        if body is None or hashlib.sha256(body).hexdigest() != record.sha256:
            raise BodyIntegrityError(entry)
        return record.model_copy(update={"body": body.decode()}) if stored.body_in_store else record

    @staticmethod
    def _record_content(
        record_id: str,
        subject: str,
        body: str,
        source: str,
        tags: Sequence[str],
        fields: dict[str, JsonValue],
    ) -> RecordContent:
        record_id = _validate(_record_id, record_id, RECORD_ID_RULES)
        if _utf8_size(body) > MAX_BODY_BYTES:
            raise InvalidInputError("Bodies are at most 256 KB.")
        if _utf8_size(json.dumps(fields, ensure_ascii=False)) > MAX_FIELDS_BYTES:
            raise InvalidInputError("fields are at most 8 KB as JSON.")
        try:
            return RecordContent(
                id=record_id,
                subject=subject,
                tags=list(tags),
                body=body,
                fields=fields,
                source=source,  # type: ignore[arg-type]  # Validated against the Literal here.
            )
        except ValidationError as exc:
            names = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
            raise InvalidInputError(
                f"Invalid {', '.join(names)}. Subjects are 1-200 characters; there are at most "
                "10 tags of 1-40 characters; source is 'user_verbatim' or 'claude_written'."
            ) from exc

    @staticmethod
    def _check_version(
        record_id: str, current: StoredRecord | None, expected_version: int | None
    ) -> None:
        if expected_version is None:
            if current is not None:
                raise VersionConflictError(record_id, current.record.version)
            return
        if current is None:
            raise RecordNotFoundError(record_id)
        if current.record.version != expected_version:
            raise VersionConflictError(record_id, current.record.version)

    @staticmethod
    def _parse_entry(entry: str) -> RecordRef:
        match = _get_entry.match(entry)
        if match is None:
            raise InvalidInputError(f"Entries are 'id' or 'id@version'. {RECORD_ID_RULES}")
        record_id = _validate(_record_id, match["id"], RECORD_ID_RULES)
        version = match["version"]
        return RecordRef(record_id, int(version) if version else None)

    @staticmethod
    def _parse_cursor(cursor: str | None) -> int | None:
        if cursor is None:
            return None
        if not cursor.isdigit() or int(cursor) < 1:
            raise InvalidInputError("cursor must be a next_cursor from memory_history.")
        return int(cursor)
