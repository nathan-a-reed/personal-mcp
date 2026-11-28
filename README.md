# personal-mcp

A remote MCP server that gives Claude Code extra tools for coding work. It runs serverless on AWS, supports multiple users, and signs users in through Cognito.

**Status:** planning. Application code is added in upcoming changes.

## Features

- **Memory bank:** stores information and returns it exactly as written, with version history, conditional updates, and soft deletes.
- **Confluence section editing:** reads and replaces one section of a page, so a small edit does not cost a full-page read.

## Local development

Prerequisites: Node.js 24 (`.nvmrc`). Node.js runs the TypeScript directly through type stripping, so there is no build step.

| Command | Purpose |
|---|---|
| `npm ci` | Install dependencies |
| `npm run format:check` / `npm run format` | Check or apply Prettier formatting |
| `npm run lint` | ESLint |
| `npm run typecheck` | `tsc` type check (no emit) |
| `npm test` | Vitest tests |

Account IDs come from the environment (`TEST_ACCOUNT_ID`, `PROD_ACCOUNT_ID`), never source. An environment without an account ID is left out of the app.

## Standards

Work in this repository follows [CONTRIBUTING.md](CONTRIBUTING.md) and the shared standards in [`docs/standards/`](docs/standards), synced from [engineering-standards](https://github.com/nathan-a-reed/engineering-standards). Shared AWS accounts, deployment roles, and DNS come from [aws-foundation](https://github.com/nathan-a-reed/aws-foundation).

## License

[MIT](LICENSE)
