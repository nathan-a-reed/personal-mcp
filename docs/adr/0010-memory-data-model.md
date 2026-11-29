# 10. Store memory records in DynamoDB

## Status

Accepted.

## Context

The memory bank stores records and returns them exactly as written, so Claude can reuse the same information across conversations and projects without it drifting. Records can hold personal information, such as contact details and work history, that cannot be recreated if lost. The design goals are on the project idea page: exact recall, no silent overwrites, full version history, undoable deletes, small tool results, per-user isolation, and no idle cost.

Claude finds records without being told where they are, so the store must offer a browsable structure and a cheap overview, and must make it hard to create near-duplicate locations. A user is expected to hold hundreds to a few thousand records. `docs/standards/aws.md` prefers DynamoDB on-demand for tables.

## Decision

### Items

One on-demand table in a stateful `Data` stack, with string keys `pk` and `sk`. Every item of a user shares the partition key `USER#<sub>`, where `<sub>` is the Cognito user ID from the access token ([ADR 0005](0005-validate-cognito-tokens-in-the-function.md)).

| Item | `sk` |
| --- | --- |
| Folder | `DIR#<path>` |
| Current record | `REC#<id>` |
| Record version | `VER#<id>#<version, zero-padded to 10 digits>` |

- Record IDs are paths of 2–6 segments of `a-z`, `0-9`, and `-`, such as `profile/contact` or `conventions/python/testing`. A record's folder is its ID without the last segment. IDs never contain `#`, so key prefixes cannot collide.
- Top-level folders exist only once created, and a write under an unknown top-level folder is rejected with the list of existing ones. Deeper folders exist once a record is written under them. Any folder can carry a description.
- Every write stores the full record as a new version item and updates the current item, in one transaction that also checks the top-level folder exists. An update must name the version it read and fails if the record has changed since.
- A delete is a new version marked deleted. Nothing is removed except by an owner-run purge script, which is not an MCP tool.
- Bodies up to 32 KB are stored in the item. Larger bodies, up to 1 MB, are stored in an S3 bucket in the same stack at `<sub>/<sha256>`, and the record holds the hash. Reads check the body against the hash before returning it.

### Listing and search

- A global secondary index, `ByPath`, is keyed on `pk` and `activePath`. Only live current records carry `activePath`, so versions and deleted records are not indexed. It projects only `subject`, `tags`, and `lastEditedAt`, so listing and search never read bodies.
- Listing a folder, or searching within one, queries the index for that path prefix. Search across all of a user's records reads every index entry, matches keywords against IDs, subjects, and tags in the function, and sorts newest first.

### Protection

- The table, the bucket, and point-in-time recovery backups are encrypted with a customer-managed KMS key with rotation on. The key policy delegates to IAM, so only the account's administrators and the MCP function's role, which is granted named key actions, can use it. CloudTrail logs the key's use.
- The function can only get, query, put, update, and condition-check items on the table and the `ByPath` index. It cannot scan or delete items.
- Point-in-time recovery is on in every environment. The key, table, and bucket are retained in prod and destroyed in test.
- Logs and metrics hold the user ID, tool name, outcome, and timing. They never hold record IDs or folder paths, which can themselves be personal information, or any stored content.

## Alternatives

- **A partition for each user and category** (the idea page's design): a local index could then sort only within one category, so an overview of all records would take one query per category.
- **A local secondary index sorted by edit time:** strongly consistent, but a table with a local index caps each partition key, and so each user, at 10 GB, and local indexes can only be created with the table.
- **An index sorted by edit time instead of path:** "most recent" needs no sorting, but listing a folder would read the whole collection. Folder browsing is the common operation, and whole-collection search reads everything either way.
- **Opaque record IDs with the path as a mutable attribute:** moving a record would be one update that keeps its history, but tools would deal in two identifiers, and IDs Claude cites would mean nothing to the user. Moving records is a separate tool instead ([MCP-21](https://nathan-a-reed.atlassian.net/browse/MCP-21)).
- **Keep only previous versions, not the current one:** halves version storage, but reading a past version or the history would need two code paths.
- **The AWS-managed key:** free, but any principal allowed to read the table could read records, and key use is not separately controlled.
- **S3 alone:** cheap and versioned, but weak at listing and conditional updates across records.
- **Aurora Serverless, or OpenSearch for search:** both have idle cost or resume delays, which `docs/standards/aws.md` reserves for cases with an ADR.

## Consequences

- Index reads are eventually consistent, so a record can be missing from listing and search for a short time after it is written, usually under a second. Reads by ID are strongly consistent.
- Search reads every index entry, about 300 bytes each: roughly 300 KB at 1,000 records and 3 MB at 10,000. Beyond that, search needs a real index ([MCP-9](https://nathan-a-reed.atlassian.net/browse/MCP-9)); the table design would not change. [MCP-20](https://nathan-a-reed.atlassian.net/browse/MCP-20) measures it.
- Version history grows without limit; per-user limits ([MCP-8](https://nathan-a-reed.atlassian.net/browse/MCP-8)) bound it.
- A body written to S3 is orphaned if its transaction then fails on a version conflict. The object is harmless and is reused if the same body is written again.
- A purged record remains in point-in-time recovery backups for up to 35 days, and its S3 objects in old object versions for up to 30 days.
- The key costs about $1 a month in each environment. [MCP-8](https://nathan-a-reed.atlassian.net/browse/MCP-8) can use it for Atlassian tokens.
- The table is a CDK `TableV2`, which CloudFormation creates as a single-region `AWS::DynamoDB::GlobalTable`.
- Encryption protects records at rest and in transit, but not from Claude itself. A conversation that reads untrusted content can be manipulated into fetching records and sending them elsewhere, and the server cannot tell that request from a legitimate one because it carries the user's valid token. The server's instructions tell Claude to use memory only for what the user asked for, and Claude's connector settings can require approval before tools that read records.
