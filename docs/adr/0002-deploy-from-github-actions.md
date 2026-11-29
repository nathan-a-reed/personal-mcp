# 2. Deploy from GitHub Actions

## Status

Accepted.

## Context

`CONTRIBUTING.md` requires a merge to `main` to deploy to test, and prod to change only when someone starts the prod deploy from `main`. `docs/standards/security.md` requires OIDC instead of stored AWS keys, actions pinned to commit SHAs, and explicit least-privilege workflow permissions. `aws-foundation` gives this repository one deployment role per account, trusted only for this repository's `test` or `prod` GitHub environment, that can only assume the CDK bootstrap roles. `aws-foundation` already deploys its own workload stacks this way (its ADRs 0006 and 0009).

## Decision

- `Deploy test` (`.github/workflows/deploy-test.yml`) runs on every push to `main` in the `test` environment and deploys `Test/*`.
- `Deploy prod` (`.github/workflows/deploy-prod.yml`) runs only on `workflow_dispatch`, only when started from `main`, in the `prod` environment, and deploys `Prod/*`.
- Each job sets only its own account ID (`TEST_ACCOUNT_ID` or `PROD_ACCOUNT_ID`) from the environment's `AWS_ACCOUNT_ID`, so the app it synthesizes contains only that stage.
- `aws-actions/configure-aws-credentials` assumes `AWS_DEPLOY_ROLE_ARN` through OIDC, with `allowed-account-ids` set so credentials for any other account fail the job.
- Workflows grant `contents: read`; only deploy jobs add `id-token: write`. Each environment has its own concurrency group without cancellation, so deploys to an account run in order.
- `cdk deploy` runs cdk-nag, so a finding fails the deploy as it fails the `Synth` check on pull requests.
- The workflows match `aws-foundation`'s, so both repositories deploy and are operated the same way.

## Alternatives

- **CDK Pipelines (CodePipeline):** a self-mutating pipeline in AWS, but it needs cross-account trust, a CodeConnections connection, and pipeline charges for one small application.
- **Deploy prod after every test deploy, with a required reviewer:** one run covers both environments, but every merge leaves a prod deploy waiting for approval.
- **Deploy from a workstation:** no pipeline to maintain, but deploys would depend on local state and skip the checks that run in CI.

## Consequences

- Run `Deploy prod` after `Deploy test` succeeds for the commit to promote. It deploys whatever is on `main` at that moment.
- Prod can lag behind `main`.
- The prod stage reads foundation SSM parameters at deploy time, so a prod deploy fails until those parameters exist in the prod account.
