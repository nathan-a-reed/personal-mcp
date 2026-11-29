# personal-mcp

A remote MCP server that gives Claude Code extra tools for coding work. It runs serverless on AWS, supports multiple users, and signs users in through Cognito.

**Status:** in development. The server is deployed to test and prod with Cognito sign-in and the memory bank; Confluence section editing is planned.

## Features

- **Memory bank (live):** stores information in folders and returns it exactly as written, with version history, conditional updates, soft deletes and restores, and keyword search. Tools: `memory_list`, `memory_search`, `memory_get`, `memory_put`, `memory_describe_folder`, `memory_history`, `memory_delete`, `memory_restore`.
- **Confluence section editing (planned):** reads and replaces one section of a page, so a small edit does not cost a full-page read.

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
| `Deploy test` | Every push to `main` | `PersonalMcp-Test-*` to the test account, then a smoke test |
| `Deploy prod` | Started manually from `main` | `PersonalMcp-Prod-*` to the prod account, then a smoke test |

Workflows authenticate through OIDC roles from `aws-foundation`; no AWS keys are stored in GitHub ([ADR 0002](docs/adr/0002-deploy-from-github-actions.md)).

Each stage deploys four stacks in order: `Domain` (certificate and API domain), `Auth` (user pool), `Data` (the memory bank's KMS key, DynamoDB table, and S3 bucket for large record bodies), and `Api` (MCP function, HTTP API, and alarms). `Auth` and `Data` are stateful: they are retained in prod and destroyed with the stage in test.

## Connect Claude

1. Find `McpUrl` in the `PersonalMcp-<Stage>-Api` stack outputs (`https://personal-mcp.nathanreed.dev/mcp` in prod, `https://personal-mcp.test.nathanreed.dev/mcp` in test) and `ClaudeClientId` in the `PersonalMcp-<Stage>-Auth` outputs.
2. In Claude, add a custom connector with that URL. Under the OAuth client settings, use your own client: enter the client ID and leave the secret blank.
3. Sign in, register an authenticator app on first sign-in, and call the `whoami` tool.

Only addresses on the sign-up allowlist can create an account ([ADR 0008](docs/adr/0008-sign-up-allowlist.md)). The allowlist is the `SIGNUP_ALLOWLIST` secret in each GitHub environment, comma-separated; change it there and run the environment's deploy. An administrator can also create an account with `aws cognito-idp admin-create-user`, which skips the allowlist.

## Permanently deleting a record

The server never deletes data: an update keeps the previous version, and `memory_delete` adds a version marked deleted. To remove a record for good, such as something stored by mistake, run the purge script from a workstation with administrator credentials for the account. It is not an MCP tool, so a conversation cannot run it.

1. Find the table and bucket names:

   ```bash
   aws cloudformation describe-stack-resources --stack-name PersonalMcp-Prod-Data --query "StackResources[?ResourceType=='AWS::DynamoDB::GlobalTable' || starts_with(LogicalResourceId, 'BodiesBucket')].[LogicalResourceId,PhysicalResourceId]" --output table
   ```

2. Find the user ID by calling the `whoami` tool from Claude.
3. From `functions/`, run the script. It lists the items and body objects it will remove, and deletes nothing until the record ID is typed back:

   ```bash
   PYTHONPATH=src uv run python scripts/purge_record.py --table <table> --bucket <bucket> --user <user-id> --record <record-id>
   ```

The script removes the record's current item, every version, and every version of each S3 body that no other record uses. Purged table items remain in point-in-time recovery backups for up to 35 days. The bodies bucket's access logs keep the object key, which is the user ID and the body's hash but no content, for the log retention period.

## Key decisions

- [ADR 0002](docs/adr/0002-deploy-from-github-actions.md): deploy from GitHub Actions, prod by a manual run
- [ADR 0003](docs/adr/0003-cognito-user-authentication.md): Cognito user pool with required MFA, threat protection, and a public PKCE client for Claude Code
- [ADR 0004](docs/adr/0004-serve-mcp-from-lambda.md): serve MCP from Lambda with the official Python SDK, stateless, behind Mangum
- [ADR 0005](docs/adr/0005-validate-cognito-tokens-in-the-function.md): validate Cognito access tokens in the function, so clients get the sign-in challenge MCP requires
- [ADR 0006](docs/adr/0006-claude-connector-client.md): register Claude's hosted apps as a public client with a scope that marks MCP tokens
- [ADR 0007](docs/adr/0007-custom-domains.md): serve the API and sign-in pages on custom domains in the foundation's hosted zone
- [ADR 0008](docs/adr/0008-sign-up-allowlist.md): limit self sign-up to an allowlist with a Pre sign-up trigger
- [ADR 0009](docs/adr/0009-mcp-url-as-resource-server.md): name the MCP scope after the MCP URL, because Claude sends it as the OAuth resource
- [ADR 0010](docs/adr/0010-memory-data-model.md): store memory records in one DynamoDB table partitioned by user, with path-style IDs, full version history, and a customer-managed key
- [ADR 0011](docs/adr/0011-record-body-limits.md): limit record bodies to 256 KB, and one read to 256 KB of bodies, for Claude's context and Lambda's response limit

## Standards

Work in this repository follows [CONTRIBUTING.md](CONTRIBUTING.md) and the shared standards in [`docs/standards/`](docs/standards), synced from [engineering-standards](https://github.com/nathan-a-reed/engineering-standards). Shared AWS accounts, deployment roles, and DNS come from [aws-foundation](https://github.com/nathan-a-reed/aws-foundation).

## License

[MIT](LICENSE)
