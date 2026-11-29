# 4. Serve MCP from Lambda with the official Python SDK

## Status

Accepted.

## Context

The server speaks MCP over Streamable HTTP to Claude, which connects to it as a remote connector. `docs/standards/aws.md` prefers services that scale to zero, so the server runs in AWS Lambda behind an API Gateway HTTP API, and Lambda functions are Python. MCP is a JSON-RPC protocol whose specification still changes several times a year, and its authorization rules (protected resource metadata, `WWW-Authenticate` challenges) are easy to get subtly wrong. Each runtime dependency outside `docs/standards/python.md` needs an ADR.

## Decision

- The function uses the official MCP Python SDK (`mcp`, version 2) and its `MCPServer`, which serves Streamable HTTP as an ASGI app, publishes protected resource metadata, and answers unauthenticated requests with the 401 challenge MCP clients use to start sign-in.
- The server runs in stateless mode with JSON responses: no session state between requests and no server-sent event streams, which suits Lambda's request-response model.
- Mangum adapts API Gateway HTTP API events to the ASGI app.
- The SDK's session manager can start only once per instance, and Mangum runs the app's startup on every invocation, so each invocation builds a fresh app. Building it takes milliseconds; settings and the token verifier, with its key cache, live at module scope and are reused while the environment is warm.
- The resource URL is `https://<domain>/mcp`, where the domain comes from API Gateway's request context rather than configuration. That avoids a circular reference between the function and the API, and it stays correct when a custom domain is added. The SDK's DNS rebinding protection accepts only that host.
- The function targets Python 3.15, the newest version Lambda supports, on `arm64`.

## Dependencies

| Package | Why | Alternatives | Size, license, maintenance, security |
|---|---|---|---|
| `mcp` | Implements the protocol, transport, and authorization metadata | Hand-written JSON-RPC handling, which would have to follow every specification change | Maintained by the MCP project; MIT. Pulls in Starlette, Pydantic, httpx, and Uvicorn; the locked bundle is about 40 MB. Kept current by Dependabot. |
| `mangum` | Runs an ASGI app inside a Lambda handler | AWS Lambda Web Adapter, a layer that runs a web server beside the function and adds a process and a layer version to manage; or about 100 lines of our own event translation | Small and single-purpose, no runtime dependencies of its own; MIT. If it stops being maintained, either alternative can replace it without touching the server code. |

## Alternatives

- **Lambda Web Adapter with Uvicorn:** supports streaming responses, which stateless JSON mode does not need, at the cost of an extension layer and a second process in every environment.
- **A container on ECS or App Runner:** keeps sessions in memory, but bills while idle, which `docs/standards/aws.md` reserves for cases with an ADR.
- **API Gateway REST API:** supports request validation and usage plans, but costs more per request and adds nothing this server uses.

## Consequences

- The server cannot hold MCP sessions, send server-initiated requests, or stream progress. Tools that need them would need a different transport.
- Cold starts include importing the SDK, under a second in local measurement.
- Major SDK versions can break the server; the dependency is pinned below version 3.
