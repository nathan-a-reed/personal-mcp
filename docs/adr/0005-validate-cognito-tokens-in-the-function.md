# 5. Validate Cognito access tokens in the function

## Status

Accepted.

## Context

Every MCP request carries a Cognito access token ([ADR 0003](0003-cognito-user-authentication.md)). `docs/standards/security.md` requires every request to be authorized and every data access to be scoped to the caller. MCP clients start sign-in when the server answers with 401 and a `WWW-Authenticate` header naming the protected resource metadata, and the scope a client requests comes from that metadata. Cognito access tokens have no `aud` claim; they name the app client in `client_id` and carry the granted scopes in `scope`.

## Decision

- The function validates tokens itself instead of using an API Gateway JWT authorizer, because an authorizer's 401 cannot include the `resource_metadata` challenge that clients need to find the sign-in server.
- PyJWT verifies the RS256 signature against the user pool's published keys and checks the issuer and expiry. The algorithm list is fixed to RS256, so a token cannot choose its own algorithm.
- The token must be an access token (`token_use` is `access`) issued to this server's app client (`client_id`), and must grant the `personal-mcp/mcp` scope. `client_id` and the scope stand in for the missing audience. A token without the scope gets 403 `insufficient_scope`.
- The user ID is the token's `sub` claim, read through the SDK's request context. Tools never take a user ID as an argument.
- Signing keys are fetched from the user pool's JWKS URL and cached for an hour within a warm Lambda environment; an unknown `kid` triggers a refetch, so key rotation needs no deploy.

## Dependencies

| Package | Why | Alternatives | Size, license, maintenance, security |
|---|---|---|---|
| `pyjwt[crypto]` | JWT parsing, RS256 verification, and a caching JWKS client | `python-jose`, which is less actively maintained; `aws-jwt-verify`, which is JavaScript only; writing JWT verification ourselves, which is a well-known source of security bugs | Widely used and actively maintained; MIT, with `cryptography` (Apache-2.0 or BSD). The MCP SDK already depends on it. Past advisories include algorithm confusion (CVE-2022-29217), which a fixed algorithm list prevents. |

## Alternatives

- **API Gateway JWT authorizer:** rejects bad tokens before the function runs, but its 401 has no `resource_metadata`, so clients could not discover how to sign in.
- **Lambda authorizer:** can shape the 401, but adds a second function and a cache whose staleness must be managed.
- **Calling Cognito's `GetUser` for every request:** confirms the token is not revoked, at the cost of a network call per request and Cognito API quotas.

## Consequences

- A revoked token stays valid until it expires, at most an hour, because validation is local.
- The first request in a new Lambda environment fetches the key set from Cognito, which adds a network round trip.
- Requests with invalid tokens still invoke the function, so API Gateway throttling bounds their cost.
