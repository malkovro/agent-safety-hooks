# agent-safety-hooks

Hooks that stop common AI coding-agent mistakes before they run, for Claude Code
and Codex. Each hook looks at a tool call the agent is about to make, refuses
the dangerous form, and tells the agent the safe command to use instead. It never
rewrites or runs anything itself.

## Hooks

- `hooks/heroku-release-info-guard` (PreToolUse, Bash): refuses
  `heroku releases:info` in its default text form and with `-s`/`--shell`. Both
  fetch and print every config var of the release (secrets) into the tool output.
  It points to `heroku releases:info <release> --app <app> --json | jq '{id, version, status, created_at, updated_at}'`.
  Guidance: `instructions/heroku-release-inspection.md`.

## Install

Needs `python3` 3.11+ for the installer (the hooks run on 3.9+) and, for Codex,
the real `codex` binary.

    git clone git@github.com:malkovro/agent-safety-hooks.git
    cd agent-safety-hooks
    git checkout v0.1.0            # or any tag
    ./install.py install           # Claude in ~/.claude, Codex in $CODEX_HOME or ~/.codex
    ./install.py status            # installed version and per-runtime check; exit 1 if anything is off

Options:

- `--codex-home DIR` (repeatable): every Codex home to cover. Pass each home
  separately even when they share a `config.toml` via symlink, because Codex
  trusts a hook per home path, for example
  `--codex-home ~/.codex --codex-home ~/.codex-failover/api`.
  Homes covered by an earlier install (`codexHomes` in `install.json`) stay
  covered: a later `./install.py install` or `status` includes them even when
  not named again, so their trust is kept. To stop covering a home, uninstall
  and install again without it.
- `--codex-bin PATH`: the real Codex binary. Defaults to
  `$AGENT_SAFETY_HOOKS_CODEX_BIN`, then `~/.codex/packages/standalone/current/bin/codex`,
  then `codex` on `PATH`. A wrapper that sets `CODEX_HOME` itself gives wrong
  answers; `install` and `status` detect that and fail.
- `--no-claude`, `--no-codex`, `--claude-home DIR`, `--prefix DIR`.

### What install does

1. Copies the hooks, guidance and installer to
   `~/.local/share/agent-safety-hooks/versions/<version>/`, writes `BUILD.json`
   (version, git commit, dirty flag) there, and switches the `current` symlink
   to it atomically. Hooks are registered by the stable path
   `~/.local/share/agent-safety-hooks/current/hooks/<hook>`, so nothing depends
   on this checkout or any other working tree.
2. Backs up every file it is about to change to
   `~/.local/share/agent-safety-hooks/backups/<timestamp>/` (`files.json` maps
   each copy to its original path).
3. Claude: in `settings.json`, replaces any registration of a packaged hook
   (by script name, wherever it pointed) with one entry at the stable path.
   Other settings and hooks are kept.
4. Codex: in `config.toml`, removes older registrations of the packaged hooks
   and writes them inside a marked block at the end, together with a
   `[hooks.state."<home>/config.toml:pre_tool_use:<n>:0"] trusted_hash` entry
   per home. Codex silently skips hooks that are not trusted, so the installer
   takes the hash from `codex app-server` (`hooks/list`) and writes the hook and
   its trust in one atomic write. If removing an older group moves your own
   hooks to a new position, their trust entries are renumbered to match. The
   installer refuses to write if any setting outside `hooks` would change.
   Codex numbers trust by a group's position in the whole file, so hooks you
   append after the managed block are renumbered too when the block moves to
   the end (reinstall, upgrade) or is removed (uninstall).
   When Codex records trust itself (its trust prompt or app-server config
   write), it puts the new `[hooks.state."..."]` table next to the existing
   ones, inside the managed block; the installer keeps every such table that
   is not the guard's own trust and renumbers it like the others.
5. Adds the guidance to `CLAUDE.md` and each `AGENTS.md` inside
   `<!-- agent-safety-hooks:begin/end -->` markers. If the same heading is
   already there, written by hand, it leaves it alone and adds no copy.
6. Checks the result, using `hooks/list` for Codex: exactly one registration
   per hook, at the stable path, and trusted. If any check fails, it restores the
   backups, the previous `current` and, when the same version was reinstalled,
   that version's earlier `versions/<version>/` contents (kept aside until the
   checks pass).
7. Writes `~/.local/share/agent-safety-hooks/install.json` with the version,
   commit, previous version, hook commands, targets and every backup directory so far.

Running `install` again is safe. It gives the same result, without duplicate
entries.

### Installed version

    cat ~/.local/share/agent-safety-hooks/install.json
    readlink ~/.local/share/agent-safety-hooks/current       # versions/<version>
    ./install.py status

### Roll back

- Previous version: check out its tag and run `./install.py install` again.
  For a quick switch with the same registrations, point `current` at another
  directory under `versions/`:
  `ln -sfn versions/<old> ~/.local/share/agent-safety-hooks/current`.
  Codex trust covers the hook entry, not the script contents, so this needs no
  re-trust.
- Remove: `./install.py uninstall`, which also covers every Codex home listed
  in `install.json`. It removes the registrations, their trust entries and the
  marked guidance blocks, and keeps `versions/` and `backups/`.
- By hand: copy the files listed in `backups/<timestamp>/files.json` back.

## Limits

- Hooks see only the command text. A call hidden in a script file, `eval` or a
  variable-built command is not caught, which is why the guidance text is
  installed too.
- Codex: changing a hook's `command` or `matcher` by hand makes it untrusted,
  and Codex skips it without a warning. Rerun `install` instead.
- Codex in `codex exec --json`: the refusal message reaches stderr and the
  rollout, not the stdout event stream.

## Adding a hook for another common mistake

Add one when the mistake has been observed and has a clear safe alternative.

1. `hooks/<name>`: an executable that reads the hook JSON on stdin. To refuse, print
   `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "<what happened and the safe command>"}}`.
   Otherwise print nothing and exit 0. The same output works for Claude Code and
   Codex. Use only the Python standard library, compatible with 3.9.
2. `tests/test_<name>.py`: run the real script through stdin and stdout, with
   commands it must refuse and commands it must allow, including the safe
   replacement.
3. `instructions/<topic>.md`: start with a `## ` heading and state the unsafe
   form and the safe one.
4. In `install.py`, add one line to `HOOKS` (event, matcher, script name) and
   one to `INSTRUCTIONS`. For an event other than `PreToolUse`, also add its
   Codex key to `CODEX_EVENT_KEYS` (Codex lists it in `hooks/list` keys, for
   example `post_tool_use`).
5. Bump `VERSION`, add a `CHANGELOG.md` entry, open a PR, then tag the release
   and run `./install.py install` from the tag.

Each hook stays a separate script. Add shared code only once two hooks need the
same thing.

## Development

    python3 -m unittest discover -s tests -v

`tests/test_install.py` installs into temporary homes. Each test points `HOME`,
`CODEX_HOME` and `CLAUDE_CONFIG_DIR` into its temporary directory and passes
`--prefix`, `--claude-home` and every `--codex-home` explicitly, so no test can
fall back to your real homes. When trying the installer by hand, do the same:
`install`/`uninstall` without `--codex-home` act on `$CODEX_HOME` or `~/.codex`.
Its Codex tests run only when a real Codex binary is available
(`AGENT_SAFETY_HOOKS_CODEX_BIN` or the standalone install), so CI covers the
Claude side and the hooks.
