# Using sensectl

`sensectl` sends REST calls to a deployed orchestrator as a named Keycloak account and prints the response. It is for
checking behaviour against a real deployment: reproducing a 403, confirming what an endpoint returns, or reading state
the portal does not show. `sensectl --help` and `sensectl COMMAND --help` are the full reference. Installing it is in
the [README](../README.md).

## First setup

`init` probes the orchestrator at `/StackV-web/restapi/system/info`, saves it as a read-only target with an account on
the Keycloak it reports, makes both the defaults, and signs you in.

```bash
sensectl init https://orchestrator.example.org
sensectl whoami                       # the signed-in user's token claims, including roles
sensectl api GET /system/version
sensectl doctor                       # checks that explain a failure, run this first when a call breaks
```

`init` signs in through the browser (`pkce`) on a desktop and with a device code (`device`) when there is no browser or
terminal; `--pkce` and `--device` force one. `--target` and `--account` name what it saves (the account defaults to
`<target>-user`), `--scope offline_access` asks for a login that outlives the Keycloak SSO idle timeout, `--no-login`
saves the configuration without signing in, and `--insecure-tls` skips certificate verification for a self-signed
deployment. Running it again updates the target and account and resets the target to read-only.

## Calling the API

```bash
sensectl api GET /system/version                          # default target and account
sensectl api -t testbed -a ops-bot GET /profile/list
sensectl api -t local --allow-write POST /profile -d @profile.json
```

The path is relative to `/StackV-web/restapi`; a path that starts with `/StackV-web/` is used as given, and either way
the request cannot leave the target's origin. The status line goes to stderr (`-q` drops it, `-i` adds the response
headers) and the body to stdout, pretty-printed when it is JSON unless `--raw` is passed, so `| jq '.field'` works.
`-d` takes inline text, `@FILE`, or `@-` for stdin; `-H 'Name: Value'` and `-Q KEY=VALUE` repeat. `--anon` sends no
token, for the public endpoints.

To find an endpoint and its parameters, read the OpenAPI spec the deployment serves for the release it runs:

```bash
sensectl api --anon GET /StackV-web/openapi/next/openapi.json | jq '.paths | keys'
```

`api` waits for the response however long the orchestrator takes, because a synchronous operation such as a cancel
runs inside the request and can take minutes. `--timeout SECONDS` sets a limit. A timeout that happens after the
request was sent exits 5 and says so, and the orchestrator may still finish the operation, so check the instance's
state before retrying a write.

The target comes from `-t`, then `SENSECTL_TARGET`, then the configured default. The account comes from `-a`, then
`SENSECTL_ACCOUNT`, then the target's default account, then the configured default account.

Exit codes:

| Code | Meaning                                                                                                 |
|------|---------------------------------------------------------------------------------------------------------|
| 0    | Success, or an HTTP 1xx, 2xx, or 304 response from `api`                                                |
| 1    | An HTTP redirect, 4xx, or 5xx response from `api`, or a failed `doctor` check                           |
| 2    | Usage, argument, or configuration error                                                                 |
| 3    | Authentication, token refresh, or Keycloak verification failure, or a redirect to a Keycloak login page |
| 4    | A write refused by the target's read-only guard                                                         |
| 5    | Network or transport error, or a `--timeout` expiry, with no HTTP response                              |

## Targets and accounts

Both live in `${XDG_CONFIG_HOME:-~/.config}/sensectl/config.json`, written atomically with mode 0600. Tokens are
cached under `${XDG_CACHE_HOME:-~/.cache}/sensectl/`, also mode 0600. A directory sensectl creates is mode 0700; one
that already exists keeps its mode, which `doctor` flags for the cache directory when it is too open. `--config-dir` and
`--cache-dir`, or `SENSECTL_CONFIG_DIR` and `SENSECTL_CACHE_DIR`, move them, and `config path` prints where they are.
The config belongs to the user, so every shell and project on the machine shares it.

```bash
sensectl target add testbed https://testbed.example.org --use
sensectl target set testbed --default-account ops-bot
sensectl target list                  # also: show, remove, and use, each taking a NAME

sensectl account add me --grant pkce -t testbed --use
sensectl account list                 # also: show, remove, set, and use, each taking a NAME
```

`target add` strips a trailing `/StackV-web`, probes `/system/info` unless `--no-discover` is passed, and records the
deployment name. `account add -t TARGET` takes the Keycloak URL, realm, and client ID from that probe, falling back to
the realm `StackV` and client `sense-ctl` when the orchestrator does not report them. `target set` and `account set`
change only the settings they are given. An empty string clears an optional setting, and `--clear-password` or
`--clear-client-secret` removes a stored secret.

`sense-ctl` is a dedicated public Keycloak client, and every realm that serves `sensectl` needs it, unless the
orchestrator's `keycloakCliClientID` property names another client.

An account uses one of four grants. `pkce` and `device` are for a person who signs in; `password` needs Direct Access
Grants on its Keycloak client, and `client_credentials` needs Service Accounts on the client, for a bot. A secret never
goes on the command line, and a bare `--password VALUE` is refused. Give the password or client secret on stdin
(`--password-stdin`, `--client-secret-stdin`, which prompt when stdin is a terminal), or name an environment variable
that holds it (`--password-env`, `--client-secret-env`) so nothing is stored. Stored secrets sit in the 0600 config
file.

```bash
sensectl account add ops-bot --grant client_credentials -t testbed --client-secret-env OPS_BOT_SECRET
printf '%s\n' "$PW" | sensectl account add alice --grant password -t testbed --username alice --password-stdin
```

Before the first call on a target, `sensectl` reads the Keycloak URL and realm the orchestrator reports at
`/system/info` and refuses to continue (exit 3) if the account's differ, so a token is never sent to a deployment that
does not trust its issuer. A passing check is remembered for an hour. A target behind a tunnel, where the two
legitimately differ, takes `target set NAME --no-kc-check`.

Tokens are reused until 30 seconds before they expire, and a `pkce` or `device` login renews itself from its refresh
token with no browser step. After editing an account, log out to end the previous session, then sign in again.
Passwords, secrets, and tokens never appear in process arguments or output, and only `auth token` prints a token.

`auth token` prints the access token alone, for `$(...)` in a shell. A program that keeps the token between calls can
use `auth token --json`, which prints `{"access_token": ..., "token_type": "Bearer", "expires_at": ...}` with the
expiry in epoch seconds, and should ask again a little before that time, as `sensectl` does.

## Signing in through a browser

`login` signs in an account that uses `pkce` or `device`, and names the user when it finishes.
`login`, `whoami`, and `auth token` check issuer trust when you name the target with `-t` or `SENSECTL_TARGET`.
A `password` or `client_credentials` account mints its own tokens, so `login` on one is a usage error (exit 2).

```bash
sensectl login -a me             # pkce opens a browser; device prints a link and a code to confirm
sensectl login -a me --no-browser   # pkce: print the authorization URL instead of opening it
sensectl logout -a me
sensectl auth status -a me       # local session state, no network calls; exit 3 when it is not valid
```

The Keycloak client needs the matching capability enabled. For `device`, turn on "OAuth 2.0 Device Authorization
Grant"; for `pkce`, allow the loopback redirect URI `http://127.0.0.1/*` in its valid redirect URIs, because the
callback listens on `127.0.0.1` at a random port (`--redirect-port` or `account set --redirect-port` pins one). A client
secret is needed only if the client is confidential. A `device` account with no saved login exits 3, as does one whose
refresh token Keycloak has rejected, which also deletes the saved login; run `login` again.

A refresh token lasts as long as the Keycloak SSO session, which idles out. Setting the account's scope to
`offline_access` (`account set NAME --kc-scope offline_access`, or `init --scope`) gives a login that outlives it, if
the realm allows offline tokens for the client.

`logout` deletes the saved login, then contacts the Keycloak that issued its refresh token. It exits 0 if Keycloak says
the session had already ended, and 5 if Keycloak is unreachable (the local login is still gone). For an account with no
refresh token it only deletes the cached token and contacts no server.

## Writes

A target refuses POST, PUT, PATCH, and DELETE with exit 4 unless it was saved with `allow_writes` on
(`target set NAME --allow-writes`). `--allow-write` overrides that for one call, and the refusal happens before any
request, to the orchestrator or to Keycloak. An agent passes it only after the user has approved that specific write,
the same as any other outward-facing action. Shared and production targets should stay read-only, which is what `init`
and `target add` create.

## Orchestrator version

Each release of `sensectl` supports a range of SENSE-O releases, which `sensectl version` prints. These commands ask the
target for its version at `/system/version`, without a token:

- `api`, before anything else it sends
- `login`, `whoami`, and `auth token`, before anything else they send, when a target is named with `-t` or
  `SENSECTL_TARGET`, whether or not the target's `kc_check` is on
- `target add`, unless `--no-discover` is given, and `init`, once the target is saved

When the version falls outside that range, the command prints one warning to stderr naming the copy of `sensectl` that
matches the orchestrator:

```text
sensectl: warning: target 'prod' runs SENSE-O 28.1, outside this sensectl's supported range >=26.09, <28.0; the copy
matched to it is at https://sense-o.example.net/StackV-web/cli/sensectl
```

The command still runs, and its output and exit code are what they would be without the warning. The answer is
remembered for an hour per target, and changing the target's settings starts over. `target add` and `init` always ask
the orchestrator rather than use that memory. An orchestrator that does not report a version, or answers in a form
`sensectl` cannot read, costs one request an hour and prints nothing.

## Checking the setup

`doctor` checks the Python runtime, the config and cache permissions, that the target answers and reports
`/system/info`, the target's SENSE-O version against the range `sensectl` supports, that Keycloak publishes its OIDC
metadata, that the target and account agree on the Keycloak, and the cached session. It reports each check as PASS,
WARN, or FAIL, exits 1 if any fail, and never opens a browser or prints a token. `--json` is for automation, and
`config doctor` is the same command.

The version check, `orchestrator_version`, always asks the orchestrator, whatever an earlier command remembered, and
leaves that memory as it was. It is a WARN, with the address of the matching `sensectl` as its hint, when the version is
outside the range or cannot be read, so it never changes the exit code by itself.

## Importing older configurations

The retired Bash script this tool replaced kept `KEY=VALUE` files in a gitignored `.sense-api/` directory of a StackV
checkout. `config migrate [DIR]` reads `targets/*.env` and `accounts/*.env` from `DIR`, `$SENSE_API_HOME`, or the
`.sense-api/` of the git checkout the command runs in (the main checkout, from a linked worktree), and adds them to the
sensectl config. It leaves the source files alone, skips names that already exist unless `--overwrite` is passed, and
exits 2 if any file failed to import. A device account arrives without its saved login, so run `login -a NAME` for
each.

`config migrate --py-client [FILE]` imports the `sense-o-auth.yaml` of sense-o-py-client. Without `FILE`, it looks
where the py-client does: `$SENSE_AUTH_OVERRIDE`, then `/etc/sense-o-auth.yaml`, then `~/.sense-o-auth.yaml`. The
file becomes a target for `API_ENDPOINT` and a `password` account for `AUTH_ENDPOINT`, `CLIENT_ID`, `SECRET`,
`USERNAME`, and `PASSWORD`, both named after the orchestrator's host unless `--name` gives another, with the account as
the target's default. `verify: False` turns off TLS checks on both, but a missing `verify` leaves them on, although the
py-client turns them off. A `SECRET` of `None` means the account has no client secret. Cached tokens and the
py-client's other keys are ignored, and the file must hold one-line `KEY: value` entries for the keys it imports. If
either name already exists, both are skipped unless `--overwrite` is passed.
