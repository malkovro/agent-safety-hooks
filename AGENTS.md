# Contributing to agent-safety-hooks

This file is for agents and people changing this repository. It is not
installed anywhere and is not guidance for agents using the hooks.

## Purpose

Correct common coding-agent mistakes with targeted pre-execution hooks for
Claude Code and Codex. A hook refuses a matching tool call before it runs and
returns the explanation and a safe alternative at that moment only. The Heroku
release-inspection guard is the first rule, not the scope of the project.

## Rules for changes

- **Reactive only.** Never make the installer, a hook or any other part of the
  package write per-rule guidance into `CLAUDE.md`, `AGENTS.md` or any other
  file loaded into model context. The refusal message is where the agent learns
  the rule. Do not copy rule-specific guidance into this file either.
- **Focused rules.** Add a hook only for a mistake that has been observed and
  has a clear safe alternative. One script per mistake; no general command
  policy or framework. Add shared code only once two hooks need the same thing.
- **Useful refusals.** The deny reason must stand alone: what was refused, why,
  and the exact safe command, filled in from the refused call where possible.
  A hook never rewrites or runs a command itself; non-matching calls produce no
  output and exit 0.
- **Repeatable install that preserves configuration.** `install.py install`
  must give the same result when run again, without duplicates. In user
  configuration it changes only this package's own registrations (plus the
  Codex trust indices that shift with them) and keeps unrelated settings,
  hooks, trust and instructions. It never edits other configuration (for
  example OpenClaw's `openclaw.json`) or works around an approval or hook
  policy.
- **Runtime constraints.** Hooks use only the Python standard library and run
  on Python 3.9+. The installer needs 3.11+.

## Adding a hook

1. `hooks/<name>`: an executable that reads the hook JSON on stdin. To refuse,
   print `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "..."}}`;
   otherwise print nothing and exit 0. The same output works for Claude Code
   and Codex.
2. `tests/test_<name>.py`: run the real script through stdin and stdout, with
   calls it must refuse, calls it must allow (including the safe alternative
   and near misses), and the content of the refusal.
3. Optionally `docs/<topic>.md`, documentation for people. It is not installed.
4. `install.py`: add one line to `HOOKS` (event, matcher, script name). Only
   `PreToolUse` hooks are supported today: the Codex part of the installer
   writes and checks only `PreToolUse` groups and `pre_tool_use` trust, and
   refuses to write if any other hook event would change. A hook on another
   event needs installer changes (`codex_edit`, `CODEX_EVENT_KEYS`) and tests
   first.

## Tests

    python3 -m unittest discover -s tests -v

- Installer tests must use temporary homes: set `HOME`, `CODEX_HOME` and
  `CLAUDE_CONFIG_DIR` into the test directory and pass `--prefix`,
  `--claude-home` and every `--codex-home` explicitly. Never let a test fall
  back to real homes.
- A change to a hook or to how hooks are registered also needs an actual
  interception check: in a real Claude Code and Codex session with the package
  installed and no rule text in any instruction file, a matching call is
  refused before it runs and the agent can continue with the safe alternative,
  while a non-matching call runs normally. Use synthetic data only.
- Codex trust tests run only with a real Codex binary
  (`AGENT_SAFETY_HOOKS_CODEX_BIN` or the standalone install).

## Releases

Changes go through a pull request with passing CI. For a release, bump
`VERSION`, add a `CHANGELOG.md` entry, merge, tag `vX.Y.Z` on main, and install
from the tag with `./install.py install`.

Keep examples synthetic (`example-app`, placeholder release numbers). Do not
commit real app names, task links, incident details or credentials.
