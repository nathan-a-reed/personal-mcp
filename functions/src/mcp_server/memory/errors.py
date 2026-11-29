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
