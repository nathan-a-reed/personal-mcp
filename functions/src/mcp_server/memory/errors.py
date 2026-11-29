from collections.abc import Sequence


class MemoryBankError(Exception):
    """An anticipated failure. The message tells the caller how to fix the request."""


class InvalidInputError(MemoryBankError):
    """An argument breaks a memory rule, such as the path format."""


class TopLevelFolderNotFoundError(MemoryBankError):
    """A write named a top-level folder the user has not created."""

    def __init__(self, folder: str, existing: Sequence[str]) -> None:
        names = ", ".join(sorted(existing)) if existing else "none yet"
        super().__init__(
            f"The top-level folder '{folder}' does not exist. Existing top-level folders: "
            f"{names}. Use one of them, or create '{folder}' by describing it with "
            "memory_describe_folder."
        )
        self.folder = folder


class RecordNotFoundError(MemoryBankError):
    """A record the caller named does not exist."""

    def __init__(self, record_id: str) -> None:
        super().__init__(
            f"The record '{record_id}' does not exist. Create it with memory_put without "
            "expected_version."
        )


class VersionConflictError(MemoryBankError):
    """A write named a version other than the record's current one."""

    def __init__(self, record_id: str, current_version: int) -> None:
        super().__init__(
            f"The record '{record_id}' is at version {current_version}. Read it with "
            f"memory_get, then retry with expected_version={current_version} if the change "
            "still applies."
        )
        self.current_version = current_version


class BodyIntegrityError(MemoryBankError):
    """A stored body is missing or does not match its hash, so it was not returned."""

    def __init__(self, entry: str) -> None:
        super().__init__(
            f"The stored body of '{entry}' failed its integrity check, so it was not returned. "
            "Tell the user; an earlier version may still be intact (see memory_history)."
        )


class FolderNotFoundError(MemoryBankError):
    """A listing named a folder that has no description and no records."""

    def __init__(self, path: str, top_level_folders: Sequence[str]) -> None:
        names = ", ".join(sorted(top_level_folders)) if top_level_folders else "none yet"
        super().__init__(
            f"The folder '{path}' has no records or description. Top-level folders: {names}. "
            "Call memory_list without a path to see them."
        )


class RecordDeletedError(MemoryBankError):
    """A write named a record that is deleted."""

    def __init__(self, record_id: str, restore_version: int) -> None:
        super().__init__(
            f"The record '{record_id}' is deleted. Bring it back with memory_restore "
            f"(version={restore_version}), then update it."
        )


class DeletionVersionError(MemoryBankError):
    """A restore named the version that deleted the record, which has no content of its own."""

    def __init__(self, record_id: str, version: int) -> None:
        super().__init__(
            f"Version {version} of '{record_id}' is the delete itself. Restore an earlier "
            "version; memory_history lists them."
        )
