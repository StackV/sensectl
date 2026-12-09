# Git hooks

This repository runs [gitleaks](https://github.com/gitleaks/gitleaks) as a pre-commit hook. The single hook
`.githooks/pre-commit` scans only changed/staged lines of a commit.

Installing the hook is opt-in, and nothing in CI enforces the check yet.

## Setup

```bash
brew install gitleaks
git config core.hooksPath .githooks
```

The second command points this clone at the committed hooks directory, so changes to the hook take effect on the next
commit without reinstalling. It also replaces `.git/hooks`: a personal hook kept there stops running until it is moved
into `.githooks/` or the setting is removed with `git config --unset core.hooksPath`.

If gitleaks is missing, the hook fails rather than passing silently, so a clone with the hook enabled is always
checking. To run the check against whatever is staged without committing, run `.githooks/pre-commit`.

## When the Hook Blocks

The output names the file, line, and rule, with the secret itself redacted. If the secret is real, take it out of the
change: a test uses an obvious placeholder such as `kc-client-s3cret`, and a real credential belongs in your own
sensectl config or a CI secret. If it was ever pushed anywhere, rotate it as well, since deleting it in a later commit
leaves it in history.

Do not bypass the hook with `git commit --no-verify` to get a secret through.

## False positives

Some code trips a rule without containing a secret, such as a test fixture. Add an entry to `[[allowlists]]` in
`.gitleaks.toml`, scoped as narrowly as the case allows: name the rule in `targetRules`, and match the specific value
or line rather than a whole file. A comment above the entry says why the match is safe. For a one-off line, a trailing
`gitleaks:allow` comment on it also works.

`gitleaks dir .` scans the whole working tree with the same config.
