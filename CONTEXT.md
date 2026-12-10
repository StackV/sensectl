# Glossary

Terms specific to sensectl and the orchestrator it calls. How to add one is in `docs/agents/domain.md`.

## Configuration

**Target**: A named orchestrator, by its base URL, with its own read-only or write-allowed setting and default
account. Stored in the user's `config.json`.

**Account**: A named Keycloak identity on one Keycloak URL, realm, and client, with the [[Grant]] it signs in by.
_Avoid_: profile, user (a Keycloak user is who signs in to an account, not the account).

**Grant**: How an [[Account]] gets its tokens: `pkce` or `device` for a person who signs in, `password` or
`client_credentials` for a bot.

## Safety checks

**Write guard**: The refusal of POST, PUT, PATCH, and DELETE to a [[Target]] that has not allowed writes, before any
request to the orchestrator or Keycloak. Exit code 4.

**Issuer check**: The comparison of an [[Account]]'s Keycloak URL and realm with the ones its [[Target]] reports at
`/system/info`, so a token is never sent to a deployment that does not trust its issuer.
_Avoid_: Keycloak check, KC check (the option that skips it is still `--no-kc-check`).

**Version check**: The comparison of the SENSE-O version a [[Target]] reports at `/system/version` with the range a
release supports, which warns on stderr and never refuses the command. Which commands run it is in `docs/usage.md`.

## Distribution

**Bundled copy**: The `sensectl` zipapp an orchestrator release pins and serves at `/StackV-web/cli/sensectl`, matched
to that release.
