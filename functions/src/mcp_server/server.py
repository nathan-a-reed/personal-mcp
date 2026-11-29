from typing import TYPE_CHECKING

from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl

from mcp_server.settings import Settings
from mcp_server.tools import register_tools

if TYPE_CHECKING:
    from starlette.applications import Starlette

MCP_PATH = "/mcp"


def build_app(domain_name: str, settings: Settings, verifier: TokenVerifier) -> Starlette:
    """The MCP server as an ASGI app for one API domain.

    The resource URL, which clients must match exactly, is built from the
    domain API Gateway received the request on, and only that host is accepted.
    """
    resource_url = f"https://{domain_name}{MCP_PATH}"
    server = MCPServer(
        "personal-mcp",
        token_verifier=verifier,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.issuer),
            resource_server_url=AnyHttpUrl(resource_url),
            required_scopes=[settings.required_scope],
            # Cognito tokens carry no resource indicator; the verifier checks client_id instead.
            validate_token_resource=False,
        ),
    )
    register_tools(server)
    return server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[domain_name], allowed_origins=[]
        ),
    )
