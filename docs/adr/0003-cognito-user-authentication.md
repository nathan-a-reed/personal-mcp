# 3. Authenticate users with a Cognito user pool

## Status

Accepted. The callback URL and client description are superseded by [ADR 0006](0006-claude-connector-client.md), the sign-in domain by [ADR 0007](0007-custom-domains.md), and closed sign-up by [ADR 0008](0008-sign-up-allowlist.md).

## Context

The MCP server is a remote, multi-user service. `docs/standards/security.md` requires each application to own a Cognito user pool and every API request to carry a user pool token. The client is Claude Code, which signs in through the MCP authorization flow: OAuth 2.1 with the authorization code grant and PKCE, a browser on the user's machine, and a callback to a local port. Cognito does not support dynamic client registration, so the client must be registered in advance. Each user's stored records and Atlassian tokens make an account worth protecting more than a typical demo.

## Decision

- A stateful `PersonalMcp-<Stage>-Auth` stack holds the user pool. Prod retains it and turns on deletion protection; test deletes it with its stack.
- Users sign in with a verified email address and a password of at least 12 characters with mixed character classes, and must register an authenticator app (TOTP). SMS is not offered.
- Self sign-up is off. Accounts are created by an administrator until a Pre sign-up trigger limits sign-up to an allowlist.
- The pool uses the Plus feature plan with threat protection enforced, so Cognito blocks sign-ins it rates as risky, such as those using compromised credentials.
- Claude Code uses a public app client with no secret. It allows only the authorization code grant, Cognito's own sign-in, and one callback URL, `http://localhost:33418/callback`, which matches `claude mcp add --callback-port 33418`. Access and ID tokens last an hour and refresh tokens 30 days.
- Sign-in pages are Cognito managed login on a Cognito prefix domain (`personal-mcp-test`, `personal-mcp-prod`), with Cognito's default style.
- Prod sends verification and recovery email through Amazon SES from `noreply@nathanreed.dev`, using the `nathanreed.dev` identity that `aws-foundation` publishes at `/foundation/ses/identity-arn`. Test uses the Cognito default sender, which has a low daily limit.

## Alternatives

- **Confidential client with a secret:** Claude Code accepts one, but a secret on every user's machine is not confidential. PKCE protects the code exchange without it (RFC 8252).
- **Optional MFA, or email codes as the second factor:** less setup for users, but a password alone would protect an account holding personal records and Atlassian tokens. Email codes depend on the mailbox the password is reset through.
- **Essentials feature plan without threat protection:** no per-user charge, but no protection against credential stuffing on an internet-facing sign-in page. At a handful of users, the Plus charge is small.
- **Custom sign-in domain (for example `auth.personal-mcp.nathanreed.dev`):** a branded URL, but Cognito requires the parent domain to resolve first, and it adds a certificate. It can replace the prefix domain once the API has its custom domain.
- **Classic hosted UI:** no branding resource, but it is the older sign-in experience; managed login is the one Cognito develops.

## Consequences

- Users need an authenticator app to sign in.
- Cognito prefix domains are unique per region, so another deployment of this repository must change `authDomainPrefix` in `lib/config.ts`.
- A prod deploy needs `/foundation/ses/identity-arn` in the prod account, and SES production access to send to unverified addresses.
- The Plus plan is billed per monthly active user.
- The callback port is fixed. Changing it means changing the app client and every user's `claude mcp add` command.
