from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer


class NotAuthenticatedError(Exception):
    """A tool ran without an authenticated caller."""


def current_user_id() -> str:
    """The caller's user ID, taken only from the validated access token's `sub` claim."""
    token = get_access_token()
    if token is None or not token.subject:
        raise NotAuthenticatedError("No authenticated user for this request.")
    return token.subject


def register_tools(server: MCPServer) -> None:
    @server.tool(description="Return the user ID of the signed-in user.")
    def whoami() -> str:
        return current_user_id()
