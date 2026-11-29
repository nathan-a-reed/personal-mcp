import functools
import time
from collections.abc import Callable

from aws_lambda_powertools.metrics import MetricUnit
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from mcp_server.memory.errors import MemoryBankError
from mcp_server.memory.models import Folder, FolderDescription, FolderPath
from mcp_server.memory.service import MemoryService
from mcp_server.observability import logger, metrics


class NotAuthenticatedError(Exception):
    """A tool ran without an authenticated caller."""


def current_user_id() -> str:
    """The caller's user ID, taken only from the validated access token's `sub` claim."""
    token = get_access_token()
    if token is None or not token.subject:
        raise NotAuthenticatedError("No authenticated user for this request.")
    return token.subject


def instrumented[**P, R](tool: str, fn: Callable[P, R]) -> Callable[P, R]:
    """Record a tool call's outcome and duration, and turn memory rule failures into tool errors.

    Logs and metrics never include arguments or results, which hold the user's content
    and paths. A crash reaches the caller only as a generic error, and is counted in
    `ToolFailures`, because the function still returns 200 and Lambda does not count it.
    """

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        started = time.perf_counter()
        outcome = "succeeded"
        try:
            return fn(*args, **kwargs)
        except MemoryBankError as exc:
            outcome = "rejected"
            raise ToolError(str(exc)) from exc
        except Exception:
            outcome = "failed"
            metrics.add_metric(name="ToolFailures", unit=MetricUnit.Count, value=1)
            raise
        finally:
            metrics.add_metric(name="ToolCalls", unit=MetricUnit.Count, value=1)
            token = get_access_token()
            logger.info(
                "Tool call",
                extra={
                    "tool": tool,
                    "outcome": outcome,
                    "duration_ms": round((time.perf_counter() - started) * 1000),
                    "user_id": token.subject if token else None,
                },
            )

    return wrapper


_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
# Replaces the previous description, so it is not additive.
_REPLACES = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)


def register_tools(server: MCPServer, memory: MemoryService) -> None:
    def whoami() -> str:
        return current_user_id()

    def memory_describe_folder(path: FolderPath, description: FolderDescription) -> Folder:
        return memory.describe_folder(current_user_id(), path, description)

    server.tool(description="Return the user ID of the signed-in user.", annotations=_READ_ONLY)(
        instrumented("whoami", whoami)
    )
    server.tool(
        description=(
            "Set the description of a memory folder, replacing any earlier one. Describing a "
            "top-level folder, such as 'profile', creates it; records can only be stored under "
            "top-level folders that exist. A nested folder, such as 'profile/work-history', can "
            "be described once its top-level folder exists. The description says what belongs "
            "in the folder, so future conversations store and find records in the right place."
        ),
        annotations=_REPLACES,
    )(instrumented("memory_describe_folder", memory_describe_folder))
