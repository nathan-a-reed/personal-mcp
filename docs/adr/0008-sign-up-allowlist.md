# 8. Limit sign-up to an allowlist

## Status

Accepted. Supersedes closed sign-up in [ADR 0003](0003-cognito-user-authentication.md).

## Context

ADR 0003 turned self sign-up off, so every account had to be created with `admin-create-user`. The server holds each user's records and, later, their Atlassian tokens, and every user adds cost, so only people the owner names may use it. Cognito has no built-in allowlist; a Pre sign-up Lambda trigger can reject a sign-up, and Cognito shows the trigger's error message on the sign-up page. The allowlist holds email addresses, which are personal data and stay out of source.

## Decision

- Self sign-up is on. A Pre sign-up trigger allows a sign-up only if its email address, compared without case or surrounding spaces, is on the allowlist.
- The allowlist is the `SIGNUP_ALLOWLIST` secret in each GitHub environment, as comma-separated addresses. The deploy writes it to a `String` SSM parameter in the `Auth` stack, which only the trigger may read; the trigger caches it for 60 seconds.
- If the parameter cannot be read, every sign-up is rejected. Synthesizing an environment fails without at least one address.
- Accounts an administrator creates (`PreSignUp_AdminCreateUser`) skip the check.
- The trigger logs only the outcome, never the address. Its errors and throttles alarm through the API's alarm topic; because the trigger rejects by failing, a turned-away sign-up also sends an alarm.

## Alternatives

- **Keep sign-up closed:** no new code, but every user needs the owner to run a CLI command, and the sign-in page offers no way in.
- **An administrator sets the parameter by hand (`put-parameter`), outside CloudFormation:** the addresses would never be in a template, and it could be a `SecureString`, but the list would not be reproducible from a deploy, and a fresh environment would reject everyone until someone set it.
- **Allowlist in the function's environment:** one fewer resource, but a change would mean a function update, and anyone who can read the function's configuration could read the list.
- **An email domain instead of addresses:** simpler for a team, but the users are individuals with unrelated domains.

## Consequences

- The allowlist appears in the `Auth` stack's CloudFormation template and in SSM, as `ALARM_EMAIL` already does in the SNS subscription.
- Changing the list means changing the GitHub secret and running the deploy. A `put-parameter` change takes effect within a minute, but the next deploy restores the secret's value.
- Removing an address stops new sign-ups only. An existing account keeps working until an administrator disables it (`admin-disable-user`) and signs it out everywhere (`admin-user-global-sign-out`).
- Cognito requires email verification, so a sign-up with an allowlisted address works only for whoever can read that mailbox.
