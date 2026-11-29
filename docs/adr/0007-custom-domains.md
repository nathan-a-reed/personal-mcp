# 7. Serve the API and sign-in pages on custom domains

## Status

Accepted. Supersedes the sign-in domain in [ADR 0003](0003-cognito-user-authentication.md).

## Context

The API is reached on its generated `execute-api` address and the sign-in pages on a Cognito prefix domain. Both addresses change if their resources are replaced, and a connector's URL is entered by hand, so a replaced API breaks every user's connector. `docs/standards/aws.md` assigns the application `personal-mcp.nathanreed.dev` in prod and `personal-mcp.test.nathanreed.dev` in test, in zones that `aws-foundation` owns and publishes through `/foundation/dns/zone-id` and `/foundation/dns/zone-name`.

Cognito creates a custom domain only if its parent domain already resolves, and needs the certificate in `us-east-1`. A user pool may have a prefix domain and a custom domain at once; its OpenID discovery document then lists only the custom domain.

## Decision

- The API is served at `personal-mcp.<zone>` and the sign-in pages at `auth.personal-mcp.<zone>`, where `<zone>` is read from the foundation parameters at deploy time.
- A stateless `PersonalMcp-<Stage>-Domain` stack holds one DNS-validated ACM certificate for both names, the API Gateway domain name (regional, TLS 1.2), and the API's alias record. It deploys before `Auth`, so the parent domain resolves when Cognito creates the sign-in domain.
- `Auth` replaces the prefix domain with the custom domain and adds its alias record to Cognito's CloudFront distribution.
- `Api` maps the domain to its `$default` stage and turns off the `execute-api` endpoint, so the custom domain is the only resource URL clients and the protected resource metadata can name.

## Alternatives

- **Keep the prefix domain beside the custom one:** a fallback sign-in address, but discovery advertises only the custom domain, so nothing would use it.
- **Keep the `execute-api` endpoint:** a fallback if the custom domain fails, but a second resource URL that a connector could be configured with and that would break when the API is replaced.
- **Put the certificate and API domain in the `Auth` stack:** one fewer stack, but it mixes the API's address into the stateful stack and couples their lifecycles.
- **A certificate per domain:** independent renewals, but two validations to wait on, for names that are always deployed together.

## Consequences

- Connectors must use `https://personal-mcp.<zone>/mcp`. Connectors added with the `execute-api` URL stop working and must be added again. The client ID does not change.
- The first deploy waits for certificate validation, and a new Cognito custom domain can take up to an hour to serve sign-in pages.
- Another deployment of this repository needs a hosted zone and the foundation parameters, but no longer a region-unique Cognito prefix.
- The application's domain is no longer set per environment in code: each account's zone decides it.
