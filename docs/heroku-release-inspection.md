# Rule: Heroku release inspection

Repository documentation for `hooks/heroku-release-info-guard`. The installer
does not copy this text into `CLAUDE.md`, `AGENTS.md` or any other model
context; the agent sees the explanation only in the hook's refusal.

## Mistake

`heroku releases:info` in its default text form, or with `-s`/`--shell`,
fetches the release's config vars and prints them (secrets) into the tool
output. In Heroku CLI 11.x only the `--json` form returns before that request.

## Safe alternative

    heroku releases:info <release> --app <app> --json | jq '{id, version, status, created_at, updated_at}'

Select only the metadata fields you need before the output reaches the agent.
Filtering a "Config vars" section out of raw output afterwards does not count:
the secrets have already been printed.

## What the hook does

On a Bash tool call that runs the unsafe form (also after `;`, `&&`, `|`, in a
subshell, `sh -c '...'` or `$(...)`), the PreToolUse hook denies the call
before it runs. The denial says why and gives the safe command with the release
and app from the refused call. It never runs or rewrites anything itself. Any
other command passes through.

## Limits

The hook sees only the command text. A call hidden in a script file, `eval` or
a variable-built command is not caught.
