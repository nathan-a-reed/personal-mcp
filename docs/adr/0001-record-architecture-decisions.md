# 1. Record architecture decisions

## Status

Accepted.

## Context

Decisions about dependencies, AWS services, the data model, authentication, and the pipeline need a durable record of why they were made, close to the code they affect.

## Decision

Significant decisions are recorded as architecture decision records in `docs/adr/NNNN-short-title.md`, with context, decision, alternatives, and consequences, as described in `docs/standards/engineering.md`. Accepted records are not rewritten; a new record supersedes an old one.

## Alternatives

- Confluence pages only: further from the code, and not reviewed in pull requests.
- No formal record: the reasoning behind decisions is lost.

## Consequences

Each decision of the kinds listed in `docs/standards/engineering.md` adds an ADR in the same pull request. The Confluence architecture overview links to the ADRs rather than repeating them.
