# 9. Name the MCP scope after the MCP URL

## Status

Accepted. Supersedes the resource server identifier in [ADR 0006](0006-claude-connector-client.md).

## Context

ADR 0006 defined the scope `personal-mcp/mcp` on a Cognito resource server with identifier `personal-mcp`. Claude sends the MCP URL as the OAuth `resource` parameter (RFC 8707) on every authorize and token request. Cognito supports resource binding: when a request names a resource, Cognito only grants custom scopes of the resource server whose identifier equals it. With the old identifier, Cognito answered Claude's authorize request with `invalid_target` ("custom scopes requested for resource-binding must be assigned to the resource being requested") before showing the sign-in page, so the connector could not sign in.

## Decision

- The resource server's identifier is the MCP URL, `https://personal-mcp.<zone>/mcp`, and its scope is `mcp`. The scope tokens carry, and the server requires and lists in its protected resource metadata, is `https://personal-mcp.<zone>/mcp/mcp`.
- The smoke test starts sign-in the way Claude does, with the `resource` parameter, and fails unless Cognito redirects to its login page.

## Alternatives

- **Strip `resource` before Cognito sees it** (a redirect through the API): keeps the short scope name, but adds an endpoint to maintain and leaves tokens without an audience.
- **A second resource server named after the URL, keeping `personal-mcp`:** Cognito grants only scopes of the named resource, so Claude would still be refused the `personal-mcp/mcp` scope.

## Consequences

- Access tokens from Claude carry the MCP URL in `aud`. The server does not check `aud` yet; it still relies on `client_id` and the scope ([ADR 0005](0005-validate-cognito-tokens-in-the-function.md)).
- The scope name changes with the domain, so each environment's scope differs.
- Changing the identifier replaces the resource server. Tokens issued before the change lack the new scope and are refused until the user signs in again.
