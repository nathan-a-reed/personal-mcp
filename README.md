# personal-mcp

A remote MCP server that gives Claude Code extra tools for coding work. It runs serverless on AWS, supports multiple users, and signs users in through Cognito.

**Status:** planning. Application code is added in upcoming changes.

## Features

- **Memory bank:** stores information and returns it exactly as written, with version history, conditional updates, and soft deletes.
- **Confluence section editing:** reads and replaces one section of a page, so a small edit does not cost a full-page read.

## Local development

Prerequisites: Node.js 24 (`.nvmrc`) and uv. Node.js runs the TypeScript directly through type stripping, so there is no build step.

| Command | Purpose |
|---|---|
| `npm ci` | Install dependencies |
| `npm run format:check` / `npm run format` | Check or apply Prettier formatting |
| `npm run lint` | ESLint |
| `npm run typecheck` | `tsc` type check (no emit) |
| `npm test` | Vitest tests |
| `npm run synth` | `cdk synth` with cdk-nag |

The Lambda functions are a Python project in `functions/`, managed with uv: `uv sync --locked`, then `uv run ruff check .`, `uv run mypy`, and `uv run pytest`.

Account IDs come from the environment (`TEST_ACCOUNT_ID`, `PROD_ACCOUNT_ID`), never source. An environment without an account ID is left out of the app.

## Deployment

| Workflow | Runs | Deploys |
|---|---|---|
| `CI` | Every pull request | Nothing: format, lint, type check, tests, and `cdk synth`, for the CDK app and the functions |
| `Deploy test` | Every push to `main` | `PersonalMcp-Test-*` to the test account |
| `Deploy prod` | Started manually from `main` | `PersonalMcp-Prod-*` to the prod account |

Workflows authenticate through OIDC roles from `aws-foundation`; no AWS keys are stored in GitHub ([ADR 0002](docs/adr/0002-deploy-from-github-actions.md)).

## Key decisions

- [ADR 0002](docs/adr/0002-deploy-from-github-actions.md): deploy from GitHub Actions, prod by a manual run
- [ADR 0003](docs/adr/0003-cognito-user-authentication.md): Cognito user pool with required MFA, threat protection, and a public PKCE client for Claude Code
- [ADR 0004](docs/adr/0004-serve-mcp-from-lambda.md): serve MCP from Lambda with the official Python SDK, stateless, behind Mangum
- [ADR 0005](docs/adr/0005-validate-cognito-tokens-in-the-function.md): validate Cognito access tokens in the function, so clients get the sign-in challenge MCP requires

## Standards

Work in this repository follows [CONTRIBUTING.md](CONTRIBUTING.md) and the shared standards in [`docs/standards/`](docs/standards), synced from [engineering-standards](https://github.com/nathan-a-reed/engineering-standards). Shared AWS accounts, deployment roles, and DNS come from [aws-foundation](https://github.com/nathan-a-reed/aws-foundation).

## License

[MIT](LICENSE)
