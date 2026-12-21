# Changelog

## 0.2.1

- Documentation only; hooks and installer behavior are unchanged from 0.2.0.
- README states the project's purpose (targeted pre-execution hooks for common
  agent mistakes) and why it is reactive, with the Heroku guard as its first
  rule. Limits now note where the guard errs on the side of refusing: the unsafe
  text as a plain shell word (for example after `echo`), inside backticks or
  `$(...)`, or as the argument of `sh -c`.
- New `AGENTS.md` with contributor rules. It is repository documentation and is
  not part of the installed copy.

## 0.2.0

- Reactive only: the installer no longer copies rule guidance into `CLAUDE.md` or
  `AGENTS.md`. The agent gets the explanation and the safe alternative only in the
  hook's refusal, which now also says not to work around the check.
- `install` and `uninstall` remove the guidance 0.1.0 installed (its marked block,
  or the same text without markers when it stands as a whole block) and nothing
  else; a marked block edited by hand is kept and reported. `status` reports any
  package guidance left in those files and is not ok while some remains.
- Rule Markdown moved from `instructions/` to `docs/` and is no longer part of the
  installed copy.
- README: upgrade notes and the supported handling of OpenClaw-managed Codex homes.

## 0.1.0

- First release. One guard: `heroku-release-info-guard` refuses `heroku releases:info`
  in its default text form and with `-s`/`--shell` (both print the release's config
  vars) and points the agent at `--json | jq '{id, version, status, created_at, updated_at}'`.
- `install.py` installs to a stable, versioned location and registers the guard for
  Claude Code (`settings.json`) and Codex (`config.toml` plus hook trust), with the
  matching guidance in `CLAUDE.md` / `AGENTS.md`. Repeatable, backs up what it
  changes, adopts older registrations of the same guard instead of duplicating them.
  A reinstall keeps covering (and trusting) every Codex home of the earlier install,
  and a failed reinstall of the same version puts the earlier installed copy back.
  Codex hooks the user appended after the managed block keep their trust through
  reinstall, upgrade and uninstall (their trust indices are renumbered).
  Trust that Codex itself writes inside the managed block for the user's own
  hooks is kept (and renumbered) too; only the guard's own entries are removed.
