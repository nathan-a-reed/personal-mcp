# 11. Limit record bodies to 256 KB

## Status

Accepted. Supersedes the 1 MB body limit in [ADR 0010](0010-memory-data-model.md).

## Context

ADR 0010 allowed bodies up to 1 MB, with bodies over 32 KB stored in S3. Two limits make 1 MB unusable:

- **Tokens.** 1 MB of text is roughly 250,000 tokens: more than Claude can write in one tool call or read back into a conversation.
- **Lambda's 6 MB response limit.** A `memory_get` result carries each body twice, as structured content and as text, and the body is JSON-escaped up to three times on its way out. Measured through the handler, 512 KB of control characters becomes an 8.4 MB response, and 512 KB of quotes or backslashes about 6.3 MB.

## Decision

- A body is at most 256 KB of UTF-8, about 64,000 tokens. Bodies over 32 KB are still stored in S3.
- One `memory_get` call returns at most 256 KB of body text in total. A request for more is refused with a message to ask for fewer records at a time. The worst case, 256 KB of control characters, makes a 4.2 MB response; a handler test keeps it under 6 MB.

## Alternatives

- **Keep 1 MB and stream or page bodies:** stateless JSON mode cannot stream ([ADR 0004](0004-serve-mcp-from-lambda.md)), and paging one record's body would break the rule that records come back whole.
- **Limit by escaped size instead of bytes:** admits more ordinary text per call, but makes the limit hard for Claude or the user to predict.
- **Keep every body in DynamoDB, without S3:** 256 KB fits in a 400 KB item, but every version is a full copy, so history queries would read up to 64 read units per version, and storage costs about ten times more than S3.

## Consequences

- Text longer than 256 KB must be split across records.
- A `memory_get` for several large records needs more than one call.
