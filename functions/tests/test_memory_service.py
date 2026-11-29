import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import JsonValue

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
from mcp_server.memory.models import Record
from mcp_server.memory.service import MemoryService, StoredRecord

from .fakes import InMemoryBodyStore, InMemoryMemoryRepository

USER = "user-a"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


@pytest.fixture
def repository() -> InMemoryMemoryRepository:
    return InMemoryMemoryRepository()


@pytest.fixture
def bodies() -> InMemoryBodyStore:
    return InMemoryBodyStore()


@pytest.fixture
def service(repository: InMemoryMemoryRepository, bodies: InMemoryBodyStore) -> MemoryService:
    return MemoryService(repository, bodies, clock=lambda: NOW)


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

    assert "profile/work-history" in repository.folders_by_user[USER]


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

    assert repository.folders_by_user[USER]["profile"].description == "Second description."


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

    def save_record(self, user_id: str, stored: StoredRecord, expected_version: int | None) -> None:
        moved = stored.record.model_copy(update={"version": 5})
        self.current[user_id][moved.id] = StoredRecord(moved)
        super().save_record(user_id, stored, expected_version)


def test_reports_a_conflict_when_another_write_lands_first() -> None:
    repository = RacingMemoryRepository()
    service = MemoryService(repository, InMemoryBodyStore(), clock=lambda: NOW)
    service.describe_folder(USER, "profile", "About the user.")
    InMemoryMemoryRepository.save_record(
        repository, USER, StoredRecord(existing_record()), expected_version=None
    )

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
        ({"body": "x" * (256 * 1024 + 1)}, "256 KB"),
        ({"body": "é" * (128 * 1024 + 1)}, "256 KB"),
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


def test_accepts_a_body_of_exactly_256_kb(with_profile: MemoryService) -> None:
    record = put(with_profile, body="x" * 256 * 1024)

    assert len(record.body) == 256 * 1024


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


INLINE_LIMIT = 32 * 1024


def test_keeps_a_body_of_exactly_32_kb_in_the_table(
    with_profile: MemoryService, repository: InMemoryMemoryRepository, bodies: InMemoryBodyStore
) -> None:
    put(with_profile, body="x" * INLINE_LIMIT)

    stored = repository.current[USER]["profile/contact"]
    assert stored.body_in_store is False
    assert bodies.objects == {}


def test_moves_a_body_over_32_kb_to_the_body_store_and_returns_it_whole(
    with_profile: MemoryService, repository: InMemoryMemoryRepository, bodies: InMemoryBodyStore
) -> None:
    body = "é" * (INLINE_LIMIT // 2) + "x"
    record = put(with_profile, body=body)

    stored = repository.current[USER]["profile/contact"]
    assert stored.body_in_store is True
    assert stored.record.body == ""
    assert bodies.objects == {(USER, record.sha256): body.encode()}
    [fetched] = with_profile.get_records(USER, ["profile/contact"]).records
    assert fetched.body == body
    assert record.body == body


def test_identical_large_bodies_share_one_object(
    with_profile: MemoryService, bodies: InMemoryBodyStore
) -> None:
    body = "y" * (INLINE_LIMIT + 1)
    put(with_profile, "profile/first", body=body)
    put(with_profile, "profile/second", body=body)

    assert len(bodies.objects) == 1


def test_reads_a_past_version_whose_body_is_in_the_body_store(
    with_profile: MemoryService,
) -> None:
    large = "z" * (INLINE_LIMIT + 1)
    put(with_profile, body=large)
    put(with_profile, body="small", expected_version=1)

    [past] = with_profile.get_records(USER, ["profile/contact@1"]).records

    assert past.body == large


def test_refuses_to_return_a_body_that_was_changed_in_the_body_store(
    with_profile: MemoryService, bodies: InMemoryBodyStore
) -> None:
    record = put(with_profile, body="w" * (INLINE_LIMIT + 1))
    bodies.objects[(USER, record.sha256)] = b"tampered"

    with pytest.raises(BodyIntegrityError, match="profile/contact"):
        with_profile.get_records(USER, ["profile/contact"])


def test_refuses_to_return_a_record_whose_body_object_is_missing(
    with_profile: MemoryService, bodies: InMemoryBodyStore
) -> None:
    put(with_profile, body="w" * (INLINE_LIMIT + 1))
    bodies.objects.clear()

    with pytest.raises(BodyIntegrityError):
        with_profile.get_records(USER, ["profile/contact"])


def test_refuses_to_return_a_table_body_that_no_longer_matches_its_hash(
    with_profile: MemoryService, repository: InMemoryMemoryRepository
) -> None:
    put(with_profile)
    stored = repository.current[USER]["profile/contact"]
    tampered = stored.record.model_copy(update={"body": "Email: attacker@example.com"})
    repository.current[USER]["profile/contact"] = StoredRecord(tampered)

    with pytest.raises(BodyIntegrityError):
        with_profile.get_records(USER, ["profile/contact"])


def test_keys_body_objects_by_the_calling_user(
    with_profile: MemoryService, bodies: InMemoryBodyStore
) -> None:
    body = "v" * (INLINE_LIMIT + 1)
    with_profile.describe_folder("user-b", "profile", "About user B.")
    put(with_profile, body=body)
    with_profile.put_record(
        "user-b", "profile/contact", subject="B", body=body, source="user_verbatim"
    )

    assert sorted(user for user, _ in bodies.objects) == ["user-a", "user-b"]


def test_refuses_to_return_more_than_256_kb_of_bodies_at_once(
    with_profile: MemoryService,
) -> None:
    for name in ("one", "two"):
        put(with_profile, f"profile/{name}", body="u" * 200 * 1024)

    with pytest.raises(InvalidInputError, match="ask for fewer"):
        with_profile.get_records(USER, ["profile/one", "profile/two"])


class TickingClock:
    """Advances a minute on every reading, so each write has its own edit time."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


@pytest.fixture
def browsable(repository: InMemoryMemoryRepository, bodies: InMemoryBodyStore) -> MemoryService:
    """profile (described), conventions (described, empty), and a nested folder."""
    service = MemoryService(repository, bodies, clock=TickingClock())
    service.describe_folder(USER, "profile", "About the user.")
    service.describe_folder(USER, "conventions", "Coding conventions.")
    service.describe_folder(USER, "profile/work-history", "One record per role.")
    for record_id, subject, tags in [
        ("profile/contact", "Contact details", ["email", "phone"]),
        ("profile/work-history/acme", "Engineer at Acme", ["role"]),
        ("profile/work-history/globex", "Lead at Globex", ["role", "lead"]),
        ("profile/education", "Degree and courses", []),
    ]:
        service.put_record(
            USER, record_id, subject=subject, body="b", source="user_verbatim", tags=tags
        )
    return service


def test_lists_top_level_folders_with_descriptions_counts_and_last_edits(
    browsable: MemoryService,
) -> None:
    listing = browsable.list_folder(USER)

    assert listing.path is None
    assert listing.records == []
    assert [(f.path, f.description, f.record_count) for f in listing.folders] == [
        ("conventions", "Coding conventions.", 0),
        ("profile", "About the user.", 4),
    ]
    assert listing.folders[0].last_edited_at is None
    assert listing.folders[1].last_edited_at is not None


def test_lists_a_folders_subfolders_and_records(browsable: MemoryService) -> None:
    listing = browsable.list_folder(USER, "profile")

    assert listing.description == "About the user."
    assert [(f.path, f.description, f.record_count) for f in listing.folders] == [
        ("profile/work-history", "One record per role.", 2)
    ]
    assert [record.id for record in listing.records] == ["profile/contact", "profile/education"]


def test_lists_a_nested_folder(browsable: MemoryService) -> None:
    listing = browsable.list_folder(USER, "profile/work-history")

    assert listing.folders == []
    assert [record.subject for record in listing.records] == [
        "Engineer at Acme",
        "Lead at Globex",
    ]


def test_lists_a_folder_that_has_records_but_no_description(browsable: MemoryService) -> None:
    browsable.put_record(
        USER, "profile/skills/python", subject="Python", body="b", source="claude_written"
    )

    listing = browsable.list_folder(USER, "profile")

    skills = next(f for f in listing.folders if f.path == "profile/skills")
    assert (skills.description, skills.record_count) == (None, 1)


def test_reports_a_folder_that_does_not_exist(browsable: MemoryService) -> None:
    with pytest.raises(FolderNotFoundError, match="Top-level folders: conventions, profile"):
        browsable.list_folder(USER, "projects")


def test_pages_through_folders_then_records(browsable: MemoryService) -> None:
    first = browsable.list_folder(USER, "profile", limit=2)
    second = browsable.list_folder(USER, "profile", cursor=first.next_cursor, limit=2)

    assert [f.path for f in first.folders] == ["profile/work-history"]
    assert [r.id for r in first.records] == ["profile/contact"]
    assert first.next_cursor is not None
    assert second.folders == []
    assert [r.id for r in second.records] == ["profile/education"]
    assert second.next_cursor is None


def test_searches_newest_first_by_default(browsable: MemoryService) -> None:
    page = browsable.search(USER)

    assert [entry.id for entry in page.results] == [
        "profile/education",
        "profile/work-history/globex",
        "profile/work-history/acme",
        "profile/contact",
    ]


def test_requires_every_query_term_ignoring_case(browsable: MemoryService) -> None:
    page = browsable.search(USER, "ACME engineer")

    assert [entry.id for entry in page.results] == ["profile/work-history/acme"]


def test_matches_query_terms_in_ids_subjects_and_tags(browsable: MemoryService) -> None:
    by_id = browsable.search(USER, "globex")
    by_subject = browsable.search(USER, "degree")
    by_tag = browsable.search(USER, "phone")

    assert [e.id for e in by_id.results] == ["profile/work-history/globex"]
    assert [e.id for e in by_subject.results] == ["profile/education"]
    assert [e.id for e in by_tag.results] == ["profile/contact"]


def test_requires_every_given_tag(browsable: MemoryService) -> None:
    page = browsable.search(USER, tags=["Role", "lead"])

    assert [entry.id for entry in page.results] == ["profile/work-history/globex"]


def test_searches_within_a_folder(browsable: MemoryService) -> None:
    page = browsable.search(USER, path="profile/work-history")

    assert sorted(entry.id for entry in page.results) == [
        "profile/work-history/acme",
        "profile/work-history/globex",
    ]


def test_pages_through_search_results(browsable: MemoryService) -> None:
    first = browsable.search(USER, limit=3)
    second = browsable.search(USER, cursor=first.next_cursor, limit=3)

    assert len(first.results) == 3
    assert [entry.id for entry in second.results] == ["profile/contact"]
    assert second.next_cursor is None


@pytest.mark.parametrize("limit", [0, 51])
def test_rejects_a_search_limit_outside_1_to_50(browsable: MemoryService, limit: int) -> None:
    with pytest.raises(InvalidInputError, match="1-50"):
        browsable.search(USER, limit=limit)


def test_one_user_cannot_list_or_search_another_users_records(browsable: MemoryService) -> None:
    assert browsable.list_folder("user-b").folders == []
    assert browsable.search("user-b").results == []
    with pytest.raises(FolderNotFoundError):
        browsable.list_folder("user-b", "profile")


def test_deletes_a_record_with_a_new_version_and_keeps_its_history(
    with_profile: MemoryService,
) -> None:
    put(with_profile)

    result = with_profile.delete_record(USER, "profile/contact", expected_version=1)

    assert (result.version, result.restore_version) == (2, 1)
    got = with_profile.get_records(USER, ["profile/contact"])
    assert got.records == []
    assert [(d.entry, d.restore_version) for d in got.deleted] == [("profile/contact", 1)]
    history = with_profile.history(USER, "profile/contact")
    assert [(e.version, e.deleted) for e in history.entries] == [(2, True), (1, False)]
    [past] = with_profile.get_records(USER, ["profile/contact@1"]).records
    assert past.body == "Email: owner@example.com"


def test_a_deleted_record_leaves_listing_and_search(with_profile: MemoryService) -> None:
    put(with_profile)
    put(with_profile, "profile/other")

    with_profile.delete_record(USER, "profile/contact", expected_version=1)

    assert [r.id for r in with_profile.list_folder(USER, "profile").records] == ["profile/other"]
    assert [e.id for e in with_profile.search(USER).results] == ["profile/other"]


def test_refuses_to_update_a_deleted_record_and_points_to_restore(
    with_profile: MemoryService,
) -> None:
    put(with_profile)
    with_profile.delete_record(USER, "profile/contact", expected_version=1)

    with pytest.raises(RecordDeletedError, match="memory_restore"):
        put(with_profile, body="New", expected_version=2)
    with pytest.raises(RecordDeletedError, match=r"version=1"):
        put(with_profile, body="New")


def test_refuses_to_delete_a_record_twice(with_profile: MemoryService) -> None:
    put(with_profile)
    with_profile.delete_record(USER, "profile/contact", expected_version=1)

    with pytest.raises(RecordDeletedError):
        with_profile.delete_record(USER, "profile/contact", expected_version=2)


def test_refuses_a_delete_from_a_stale_version(with_profile: MemoryService) -> None:
    put(with_profile)
    put(with_profile, body="Second", expected_version=1)

    with pytest.raises(VersionConflictError, match="at version 2"):
        with_profile.delete_record(USER, "profile/contact", expected_version=1)


def test_restores_a_deleted_record(with_profile: MemoryService) -> None:
    put(with_profile, tags=["contact"], fields={"email": "owner@example.com"})
    with_profile.delete_record(USER, "profile/contact", expected_version=1)

    restored = with_profile.restore_record(USER, "profile/contact", 1, expected_version=2)

    assert restored.version == 3
    assert restored.body == "Email: owner@example.com"
    assert restored.fields == {"email": "owner@example.com"}
    [current] = with_profile.get_records(USER, ["profile/contact"]).records
    assert current == restored
    assert [e.id for e in with_profile.search(USER).results] == ["profile/contact"]


def test_rolls_back_a_live_record_to_an_earlier_version(with_profile: MemoryService) -> None:
    put(with_profile, body="First")
    put(with_profile, body="Second", expected_version=1)

    restored = with_profile.restore_record(USER, "profile/contact", 1, expected_version=2)

    assert (restored.version, restored.body) == (3, "First")


def test_restores_a_version_whose_body_is_in_the_body_store(
    with_profile: MemoryService, bodies: InMemoryBodyStore
) -> None:
    large = "L" * (INLINE_LIMIT + 1)
    put(with_profile, body=large)
    put(with_profile, body="small", expected_version=1)

    restored = with_profile.restore_record(USER, "profile/contact", 1, expected_version=2)

    assert restored.body == large
    assert len(bodies.objects) == 1


def test_refuses_a_restore_from_a_stale_version(with_profile: MemoryService) -> None:
    put(with_profile, body="First")
    put(with_profile, body="Second", expected_version=1)

    with pytest.raises(VersionConflictError, match="at version 2"):
        with_profile.restore_record(USER, "profile/contact", 1, expected_version=1)


def test_refuses_to_restore_the_delete_itself(with_profile: MemoryService) -> None:
    put(with_profile)
    with_profile.delete_record(USER, "profile/contact", expected_version=1)

    with pytest.raises(DeletionVersionError):
        with_profile.restore_record(USER, "profile/contact", 2, expected_version=2)


def test_refuses_to_restore_a_version_that_does_not_exist(with_profile: MemoryService) -> None:
    put(with_profile)

    with pytest.raises(RecordNotFoundError, match="@7"):
        with_profile.restore_record(USER, "profile/contact", 7, expected_version=1)


def test_one_user_cannot_delete_or_restore_another_users_records(
    with_profile: MemoryService,
) -> None:
    put(with_profile)

    with pytest.raises(RecordNotFoundError):
        with_profile.delete_record("user-b", "profile/contact", expected_version=1)
    with pytest.raises(RecordNotFoundError):
        with_profile.restore_record("user-b", "profile/contact", 1, expected_version=1)
    [record] = with_profile.get_records(USER, ["profile/contact"]).records
    assert record.version == 1
