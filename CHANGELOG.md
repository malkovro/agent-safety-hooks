# Changelog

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
