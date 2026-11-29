from datetime import UTC, datetime

import pytest

from mcp_server.memory.errors import InvalidInputError, TopLevelFolderNotFoundError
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
