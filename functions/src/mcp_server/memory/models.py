from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

MAX_DEPTH = 6
_SEGMENT = r"[a-z0-9][a-z0-9-]{0,63}"

PATH_RULES = (
    "Paths are 1-6 segments separated by '/', each 1-64 characters of a-z, 0-9, and '-' "
    "that start with a letter or digit, such as 'profile' or 'conventions/python'."
)

FolderPath = Annotated[
    str,
    StringConstraints(pattern=rf"^{_SEGMENT}(/{_SEGMENT}){{0,{MAX_DEPTH - 1}}}$"),
    Field(description=PATH_RULES),
]
FolderDescription = Annotated[
    str,
    StringConstraints(min_length=1, max_length=500),
    Field(description="What belongs in the folder, in 1-500 characters."),
]


def top_level(path: str) -> str:
    """The top-level folder a path belongs to."""
    return path.split("/", 1)[0]


class Folder(BaseModel):
    """A folder and the description that tells Claude what belongs in it."""

    model_config = ConfigDict(frozen=True)

    path: FolderPath
    description: FolderDescription
    updated_at: datetime


# Bodies up to this size are kept in the table; larger ones go to S3 (ADR 0010).
INLINE_BODY_BYTES = 32 * 1024
# About 64,000 tokens: larger than Claude can usefully write in one call or read back.
MAX_BODY_BYTES = 256 * 1024
# Each body appears twice in a response, escaped up to three times, so 256 KB of control
# characters becomes about 4.2 MB, inside Lambda's 6 MB response limit.
MAX_GET_BODY_BYTES = 256 * 1024
MAX_FIELDS_BYTES = 8 * 1024
MAX_GET_ENTRIES = 20

RECORD_ID_RULES = (
    "Record IDs are a folder path plus a name: 2-6 segments separated by '/', each 1-64 "
    "characters of a-z, 0-9, and '-' that start with a letter or digit, such as "
    "'profile/contact'. The first segment must be an existing top-level folder."
)

RecordId = Annotated[
    str,
    StringConstraints(pattern=rf"^{_SEGMENT}(/{_SEGMENT}){{1,{MAX_DEPTH - 1}}}$"),
    Field(description=RECORD_ID_RULES),
]
Subject = Annotated[
    str,
    StringConstraints(min_length=1, max_length=200),
    Field(description="A short description of the record, used to find it, in 1-200 characters."),
]
Tag = Annotated[str, StringConstraints(min_length=1, max_length=40)]
Tags = Annotated[
    list[Tag],
    Field(max_length=10, description="Up to 10 keywords for search, each 1-40 characters."),
]
Body = Annotated[
    str,
    Field(description="The content to store, exactly as it should be returned. At most 256 KB."),
]
Fields = Annotated[
    dict[str, JsonValue],
    Field(description="Optional structured values, returned exactly as stored. At most 8 KB."),
]
Source = Annotated[
    Literal["user_verbatim", "claude_written"],
    Field(
        description=(
            "'user_verbatim' when the body is the user's own words, copied exactly; "
            "'claude_written' when Claude wrote or summarized it."
        )
    ),
]


class RecordContent(BaseModel):
    """What a caller writes; the server adds the version, timestamps, and hash."""

    model_config = ConfigDict(frozen=True)

    id: RecordId
    subject: Subject
    tags: Tags
    body: Body
    fields: Fields
    source: Source


class Record(RecordContent):
    """One version of a record, exactly as stored."""

    version: int
    created_at: datetime
    last_edited_at: datetime
    sha256: str


class DeletedEntry(BaseModel):
    entry: str = Field(description="The requested entry.")
    restore_version: int = Field(
        description="The last version before the delete; pass it to memory_restore."
    )


class GetResult(BaseModel):
    records: list[Record] = Field(description="The records found, in the order requested.")
    missing: list[str] = Field(description="Requested entries that do not exist.")
    deleted: list[DeletedEntry] = Field(description="Requested entries that are deleted.")


class DeleteResult(BaseModel):
    id: str
    version: int = Field(description="The version that marks the record deleted.")
    restore_version: int = Field(description="Pass to memory_restore to bring the record back.")


class HistoryEntry(BaseModel):
    version: int
    edited_at: datetime
    source: Source
    subject: Subject
    sha256: str
    deleted: bool = Field(default=False, description="Whether this version deleted the record.")


class HistoryPage(BaseModel):
    entries: list[HistoryEntry] = Field(description="Versions, newest first.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` to list older versions; null when there are none."
    )


class IndexEntry(BaseModel):
    """What listing and search know about a live record, without its body."""

    id: str
    subject: str
    tags: list[str]
    last_edited_at: datetime


class FolderSummary(BaseModel):
    path: str
    description: str | None = Field(description="Null when the folder has no description.")
    record_count: int = Field(description="Records anywhere under the folder.")
    last_edited_at: datetime | None = Field(description="The newest record edit under it.")


class RecordSummary(BaseModel):
    id: str
    subject: str
    last_edited_at: datetime


class Listing(BaseModel):
    path: str | None = Field(description="The folder listed; null for the top level.")
    description: str | None = Field(description="The listed folder's description, if any.")
    folders: list[FolderSummary] = Field(description="Folders directly inside, by path.")
    records: list[RecordSummary] = Field(description="Records directly inside, by ID.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` for the rest of the listing; null when there is no more."
    )


class SearchPage(BaseModel):
    results: list[IndexEntry] = Field(description="Matching records, most recently edited first.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` for more results; null when there are no more."
    )
