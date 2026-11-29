# 6. Register Claude's hosted apps as the OAuth client

## Status

Accepted. Supersedes the callback URL and client description in [ADR 0003](0003-cognito-user-authentication.md). The resource server identifier is superseded by [ADR 0009](0009-mcp-url-as-resource-server.md).

## Context

ADR 0003 registered a Cognito app client for the Claude Code CLI, with a loopback callback (`http://localhost:33418/callback`). The server is instead used from Claude on the web, which adds remote MCP servers as custom connectors. Claude's hosted apps (web, desktop, and mobile) complete OAuth through one fixed callback, `https://claude.ai/api/mcp/auth_callback`, and Anthropic asks connector servers to also allow `https://claude.com/api/mcp/auth_callback`, which may replace it. A custom connector can use a pre-registered client: Claude is given the client ID, and with the secret left blank it signs in as a public client with S256 PKCE. Claude requests the scopes the protected resource metadata lists, and asks public clients to rotate refresh tokens.

Cognito access tokens have no audience claim ([ADR 0005](0005-validate-cognito-tokens-in-the-function.md)), so the server needs a scope that only its own tokens carry.

## Decision

- The app client's callback URLs are the two Claude URLs above. The loopback URL is removed.
- The client stays public, with no secret, the authorization code grant only, and Cognito's own sign-in.
- A Cognito resource server `personal-mcp` defines the scope `mcp`. The client may request `openid`, `email`, and `personal-mcp/mcp`; the MCP server requires `personal-mcp/mcp` and lists it in its protected resource metadata, so Claude requests it.
- Refresh tokens rotate, with a 10-second grace period for the previous token so a retried refresh does not sign the user out.
- The construct is renamed from `ClaudeCodeClient` to `ClaudeClient`, which replaces the app client and gives it a new ID. No connector used the old one.

## Alternatives

- **Keep the loopback URL as well:** Claude Code would also work, but no one uses it, and every allowed callback is a place an authorization code can be sent.
- **A confidential client with a secret:** Claude's servers could hold a secret, but the connector would then need it entered by hand, and PKCE already binds the code to the client that asked for it.
- **Dynamic client registration:** Claude could register itself, but Cognito does not support it, and a registration endpoint in front of Cognito would be more code to secure than one pre-registered client.

## Consequences

- To connect, a user adds a custom connector with the server's `/mcp` URL and the client ID from the `PersonalMcp-<Stage>-Auth` stack outputs, and leaves the secret blank.
- If Anthropic moves the callback to `claude.com`, sign-in keeps working.
- Claude Code (the CLI) cannot sign in to this server unless its loopback callback is added back.
