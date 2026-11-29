from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
