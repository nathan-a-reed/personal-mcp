import hashlib
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import JsonValue

from mcp_server.memory.errors import (
    InvalidInputError,
    RecordNotFoundError,
    TopLevelFolderNotFoundError,
    VersionConflictError,
)
from mcp_server.memory.models import Record
from mcp_server.memory.service import MemoryService

from .fakes import InMemoryMemoryRepository

USER = "user-a"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


@pytest.fixture
def repository() -> InMemoryMemoryRepository:
    return InMemoryMemoryRepository()


@pytest.fixture
def service(repository: InMemoryMemoryRepository) -> MemoryService:
    return MemoryService(repository, clock=lambda: NOW)


def test_describing_a_top_level_folder_creates_it(
    service: MemoryService, repository: InMemoryMemoryRepository
) -> None:
    folder = service.describe_folder(USER, "profile", "Contact details and work history.")

    assert folder.path == "profile"
    assert folder.description == "Contact details and work history."
    assert folder.updated_at == NOW
    assert repository.top_level_folders(USER) == ["profile"]


def test_describes_a_nested_folder_under_an_existing_top_level_folder(
    service: MemoryService, repository: InMemoryMemoryRepository
) -> None:
    service.describe_folder(USER, "profile", "About the user.")

    service.describe_folder(USER, "profile/work-history", "Past roles, one record each.")

    assert "profile/work-history" in repository.folders[USER]


def test_rejects_a_nested_folder_whose_top_level_folder_does_not_exist(
    service: MemoryService,
) -> None:
    service.describe_folder(USER, "profile", "About the user.")
    service.describe_folder(USER, "conventions", "Coding conventions.")

    with pytest.raises(TopLevelFolderNotFoundError) as raised:
        service.describe_folder(USER, "projects/personal-mcp", "Notes on personal-mcp.")

    message = str(raised.value)
    assert "'projects' does not exist" in message
    assert "conventions, profile" in message
    assert "memory_describe_folder" in message


def test_says_when_the_user_has_no_top_level_folders_yet(service: MemoryService) -> None:
    with pytest.raises(TopLevelFolderNotFoundError, match="none yet"):
        service.describe_folder(USER, "profile/contact", "Contact details.")


def test_replaces_a_folder_description(
    service: MemoryService, repository: InMemoryMemoryRepository
) -> None:
    service.describe_folder(USER, "profile", "First description.")

    service.describe_folder(USER, "profile", "Second description.")

    assert repository.folders[USER]["profile"].description == "Second description."


@pytest.mark.parametrize(
    "path",
    [
        "",
        "Profile",
        "profile/",
        "/profile",
        "profile//contact",
        "-profile",
        "profile#contact",
        "profile contact",
        "a/b/c/d/e/f/g",
        "a" * 65,
    ],
)
def test_rejects_a_folder_path_that_breaks_the_path_rules(
    service: MemoryService, path: str
) -> None:
    with pytest.raises(InvalidInputError, match="1-6 segments"):
        service.describe_folder(USER, path, "A description.")


def test_accepts_the_longest_allowed_path(service: MemoryService) -> None:
    segment = "a" * 64
    service.describe_folder(USER, segment, "Top level.")

    folder = service.describe_folder(USER, "/".join([segment] * 6), "Six levels deep.")

    assert folder.path.count("/") == 5


@pytest.mark.parametrize("description", ["", "x" * 501])
def test_rejects_a_description_outside_the_length_limits(
    service: MemoryService, description: str
) -> None:
    with pytest.raises(InvalidInputError, match="1-500 characters"):
        service.describe_folder(USER, "profile", description)


def test_one_user_cannot_nest_a_folder_under_another_users_top_level_folder(
    service: MemoryService, repository: InMemoryMemoryRepository
) -> None:
    service.describe_folder("user-a", "profile", "About user A.")

    with pytest.raises(TopLevelFolderNotFoundError, match="none yet"):
        service.describe_folder("user-b", "profile/contact", "Contact details.")

    assert repository.top_level_folders("user-b") == []


EXACT_BODY = "  Line one\n\tindented — “quoted” 名前 🙂\r\ntrailing spaces   \n"


@pytest.fixture
def with_profile(service: MemoryService) -> MemoryService:
    service.describe_folder(USER, "profile", "About the user.")
    return service


def put(service: MemoryService, record_id: str = "profile/contact", **changes: Any) -> Record:
    arguments: dict[str, Any] = {
        "subject": "Contact details",
        "body": "Email: owner@example.com",
        "source": "user_verbatim",
    }
    arguments.update(changes)
    return service.put_record(USER, record_id, **arguments)


def test_creates_a_record_at_version_one_with_its_hash(with_profile: MemoryService) -> None:
    record = put(with_profile, tags=["contact"], fields={"email": "owner@example.com"})

    assert record.version == 1
    assert record.created_at == record.last_edited_at == NOW
    assert record.sha256 == hashlib.sha256(b"Email: owner@example.com").hexdigest()
    assert record.tags == ["contact"]
    assert record.fields == {"email": "owner@example.com"}


def test_returns_bodies_and_fields_exactly_as_written(with_profile: MemoryService) -> None:
    fields: dict[str, JsonValue] = {"rate": 0.1, "years": 12, "nested": {"list": [1, "two", None]}}
    put(with_profile, body=EXACT_BODY, fields=fields)

    [record] = with_profile.get_records(USER, ["profile/contact"]).records

    assert record.body == EXACT_BODY
    assert record.fields == fields


def test_updates_a_record_when_the_expected_version_is_current(
    with_profile: MemoryService,
) -> None:
    put(with_profile)

    updated = put(with_profile, body="Email: new@example.com", expected_version=1)

    assert updated.version == 2
    assert updated.created_at == NOW
    [current] = with_profile.get_records(USER, ["profile/contact"]).records
    assert current.body == "Email: new@example.com"


def test_refuses_an_update_from_a_stale_version_and_names_the_current_one(
    with_profile: MemoryService,
) -> None:
    put(with_profile)
    put(with_profile, body="Second", expected_version=1)

    with pytest.raises(VersionConflictError, match="at version 2") as raised:
        put(with_profile, body="Third", expected_version=1)

    assert raised.value.current_version == 2


def test_refuses_to_create_a_record_that_already_exists(with_profile: MemoryService) -> None:
    put(with_profile)

    with pytest.raises(VersionConflictError, match="expected_version=1"):
        put(with_profile, body="Overwrite")


def test_refuses_to_update_a_record_that_does_not_exist(with_profile: MemoryService) -> None:
    with pytest.raises(RecordNotFoundError):
        put(with_profile, expected_version=1)


class RacingMemoryRepository(InMemoryMemoryRepository):
    """Lets another write move the record to version 5 just before each save."""

    def save_record(self, user_id: str, record: Record, expected_version: int | None) -> None:
        self.current[user_id][record.id] = record.model_copy(update={"version": 5})
        super().save_record(user_id, record, expected_version)


def test_reports_a_conflict_when_another_write_lands_first() -> None:
    repository = RacingMemoryRepository()
    service = MemoryService(repository, clock=lambda: NOW)
    service.describe_folder(USER, "profile", "About the user.")
    InMemoryMemoryRepository.save_record(repository, USER, existing_record(), expected_version=None)

    with pytest.raises(VersionConflictError, match="at version 5"):
        put(service, body="Late", expected_version=1)


def existing_record() -> Record:
    return Record(
        id="profile/contact",
        subject="Contact details",
        tags=[],
        body="First",
        fields={},
        source="user_verbatim",
        version=1,
        created_at=NOW,
        last_edited_at=NOW,
        sha256="0" * 64,
    )


def test_rejects_a_record_under_an_unknown_top_level_folder(with_profile: MemoryService) -> None:
    with pytest.raises(TopLevelFolderNotFoundError, match="Existing top-level folders: profile"):
        put(with_profile, "projects/notes")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"record_id": "profile"}, "2-6 segments"),
        ({"record_id": "profile/Contact"}, "2-6 segments"),
        ({"subject": ""}, "subject"),
        ({"subject": "x" * 201}, "subject"),
        ({"tags": ["a"] * 11}, "tags"),
        ({"tags": ["x" * 41]}, "tags"),
        ({"source": "summary"}, "source"),
        ({"body": "x" * (32 * 1024 + 1)}, "32 KB"),
        ({"body": "é" * (16 * 1024 + 1)}, "32 KB"),
        ({"body": "\ud800"}, "valid Unicode"),
        ({"fields": {"text": "x" * 8200}}, "8 KB"),
    ],
)
def test_rejects_a_record_that_breaks_the_limits(
    with_profile: MemoryService, changes: dict[str, Any], message: str
) -> None:
    record_id = changes.pop("record_id", "profile/contact")

    with pytest.raises(InvalidInputError, match=message):
        put(with_profile, record_id, **changes)


def test_accepts_a_body_of_exactly_32_kb(with_profile: MemoryService) -> None:
    record = put(with_profile, body="x" * 32 * 1024)

    assert len(record.body) == 32 * 1024


def test_gets_past_versions_and_reports_missing_entries_in_order(
    with_profile: MemoryService,
) -> None:
    put(with_profile, body="First")
    put(with_profile, body="Second", expected_version=1)

    result = with_profile.get_records(
        USER, ["profile/contact", "profile/unknown", "profile/contact@1", "profile/contact@9"]
    )

    assert [(record.version, record.body) for record in result.records] == [
        (2, "Second"),
        (1, "First"),
    ]
    assert result.missing == ["profile/unknown", "profile/contact@9"]


@pytest.mark.parametrize("entries", [[], ["profile/contact"] * 21])
def test_gets_between_one_and_twenty_records(
    with_profile: MemoryService, entries: list[str]
) -> None:
    with pytest.raises(InvalidInputError, match="1-20"):
        with_profile.get_records(USER, entries)


@pytest.mark.parametrize("entry", ["profile/contact@0", "profile/contact@x", "Profile/x"])
def test_rejects_a_malformed_get_entry(with_profile: MemoryService, entry: str) -> None:
    with pytest.raises(InvalidInputError):
        with_profile.get_records(USER, [entry])


def test_lists_history_newest_first_in_pages(with_profile: MemoryService) -> None:
    put(with_profile, body="v1")
    for version in range(1, 5):
        put(with_profile, body=f"v{version + 1}", expected_version=version)

    first = with_profile.history(USER, "profile/contact", limit=2)
    second = with_profile.history(USER, "profile/contact", cursor=first.next_cursor, limit=2)
    last = with_profile.history(USER, "profile/contact", cursor=second.next_cursor, limit=2)

    assert [entry.version for entry in first.entries] == [5, 4]
    assert [entry.version for entry in second.entries] == [3, 2]
    assert [entry.version for entry in last.entries] == [1]
    assert last.next_cursor is None


def test_reports_history_of_an_unknown_record_as_not_found(with_profile: MemoryService) -> None:
    with pytest.raises(RecordNotFoundError):
        with_profile.history(USER, "profile/unknown")


def test_one_user_cannot_read_change_or_list_history_of_another_users_records(
    with_profile: MemoryService,
) -> None:
    put(with_profile)
    other = "user-b"

    assert with_profile.get_records(other, ["profile/contact"]).missing == ["profile/contact"]
    with pytest.raises(RecordNotFoundError):
        with_profile.history(other, "profile/contact")
    with pytest.raises(TopLevelFolderNotFoundError):
        with_profile.put_record(
            other, "profile/contact", subject="x", body="x", source="claude_written"
        )
    with pytest.raises(RecordNotFoundError):
        with_profile.put_record(
            other,
            "profile/contact",
            subject="x",
            body="x",
            source="claude_written",
            expected_version=1,
        )
    [record] = with_profile.get_records(USER, ["profile/contact"]).records
    assert record.version == 1
