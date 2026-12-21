# agent-safety-hooks

Coding agents repeat avoidable mistakes, such as running a command whose
output leaks secrets into their own context. This project corrects such mistakes
with targeted pre-execution hooks for Claude Code and Codex. A hook looks at the
tool call the agent is about to make. If it matches a known mistake, the hook
refuses the call before it runs and tells the agent why, plus a safe alternative
to use instead. Any other call passes through untouched. The hooks never
rewrite or run anything themselves.

## Why reactive

A rule written into `CLAUDE.md` or `AGENTS.md` takes up model context in every
session, including the many sessions where it does not apply. With many rules,
that crowds out instructions that matter. So this package puts **no rule text in
model context**: the installer adds nothing to `CLAUDE.md`, `AGENTS.md` or any
other instruction file. The agent gets the corrective guidance only at the moment
it makes the matching mistake, in the hook's refusal. Rule documents in `docs/`
are for people and are not installed.

## Hooks

The project is not tied to one tool. The Heroku guard below is its first rule.

- `hooks/heroku-release-info-guard` (PreToolUse, Bash): refuses
  `heroku releases:info` in its default text form and with `-s`/`--shell`. Both
  fetch and print every config var of the release (secrets) into the tool output.
  The refusal points to `heroku releases:info <release> --app <app> --json | jq '{id, version, status, created_at, updated_at}'`.
  Rule documentation: `docs/heroku-release-inspection.md`.

## Boundaries

- One hook per observed mistake that has a clear safe alternative. This is not
  a general command policy, sandbox or security framework.
- A hook refuses and explains. It does not run a substitute command for the
  agent.
- In your configuration the installer changes only its own hook registrations
  (and the Codex trust indices that shift with them, see step 4 below) and
  removes guidance that 0.1.0 installed. Your other settings, hooks, trust and
  instructions are kept. It does not override another tool's approval or hook
  policy (see [OpenClaw-managed Codex homes](#openclaw-managed-codex-homes)).
- Hooks see command text only; see [Limits](#limits).

## Install

Needs `python3` 3.11+ for the installer (the hooks run on 3.9+) and, for Codex,
the real `codex` binary.

    git clone https://github.com/malkovro/agent-safety-hooks.git
    cd agent-safety-hooks
    git checkout v0.2.1            # or any tag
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

1. Copies the hooks, the installer, `README.md`, `CHANGELOG.md` and `VERSION` to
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
5. Removes guidance that version 0.1.0 placed in `CLAUDE.md` and each
   `AGENTS.md` (see [Upgrading from 0.1.0](#upgrading-from-010)). It adds none.
6. Checks the result, using `hooks/list` for Codex: exactly one registration
   per hook, at the stable path, and trusted. If any check fails, it restores the
   backups, the previous `current` and, when the same version was reinstalled,
   that version's earlier `versions/<version>/` contents (kept aside until the
   checks pass).
7. Writes `~/.local/share/agent-safety-hooks/install.json` with the version,
   commit, previous version, hook commands, targets and every backup directory so far.

Running `install` again is safe. It gives the same result, without duplicate
entries, and never adds text to an instruction file.

### Upgrading from 0.1.0

Version 0.1.0 also copied each rule's guidance into `~/.claude/CLAUDE.md` and
`<codex home>/AGENTS.md`. From 0.2.0 on, `install` and `uninstall` remove that
guidance, and only that guidance:

- a `<!-- agent-safety-hooks:begin ... -->` / `<!-- agent-safety-hooks:end -->`
  block (each marker alone on its line) whose content is exactly the text 0.1.0
  installed;
- the same text written without the markers, when it is a whole section: start
  of file or a blank line before it, and after it the end of the file or the
  next `#`/`##` heading. If your own text continues under that heading, the
  section is not touched.

Everything else in those files is kept byte for byte (LF or CRLF line endings
included), apart from the line breaks where the removed block was. A marked
block whose content was changed by hand is left in place, including any 0.1.0
text inside it, and reported (`keptChanged`), as is a begin marker whose end
marker is missing; `status` then reports it under
`guidance` and is not ok until you remove it yourself. A file that held nothing
but the old guidance is left empty rather than deleted, so symlinks to it (for
example a failover home's `AGENTS.md`) keep working. Rerun `install` once per
machine with every Codex home of the earlier install; they are read from
`install.json` automatically.

Sessions already running keep the instructions they started with; new sessions
no longer load them.

### OpenClaw-managed Codex homes

OpenClaw's Codex harness runs Codex with a per-agent home
(`~/.openclaw/agents/<agent>/agent/codex-home` with the default
`appServer.homeScope: "agent"`). Its `config.toml` is native Codex
configuration, which OpenClaw edits only in place through Codex itself; it is
not OpenClaw's own configuration (`openclaw.json`). The supported handling is:

- Cover it like any other Codex home: `./install.py install --codex-home ~/.openclaw/agents/<agent>/agent/codex-home`.
  `install.json` remembers it for later installs, `status` checks it with
  `hooks/list`, and `install` removes 0.1.0 guidance from its `AGENTS.md`.
- The installer writes only its marked block (hook plus Codex trust) in that
  file's user layer and touches nothing outside `hooks`. It never edits
  `openclaw.json`, OpenClaw's tool policy, approvals, sandbox or model settings,
  and needs no OpenClaw approval to be bypassed.
- Turns in which OpenClaw turns native Codex hooks off by its own policy are
  not covered by this package. The installer does not try to re-enable hooks
  or change that policy; see OpenClaw's Codex harness documentation for which
  turns those are.
- With `homeScope: "user"`, OpenClaw uses the native `~/.codex` home, which the
  default install already covers.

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
  in `install.json`. It removes the registrations, their trust entries and any
  0.1.0 guidance, and keeps `versions/` and `backups/`.
- By hand: copy the files listed in `backups/<timestamp>/files.json` back.

## Limits

- Hooks see only the command text. A call hidden in a script file, `eval` or a
  variable-built command is not caught.
- The other way round, the Heroku guard errs on the side of refusing: the
  unsafe command text as a plain shell word (for example after `echo`, or in a
  heredoc body) is refused too, and so is text inside backticks or `$(...)`,
  even within quotes, and the argument of `sh -c`/`bash -c`. A quoted argument
  without those (`git commit -m "..."`, `grep "..."`) is allowed.
- Codex: changing a hook's `command` or `matcher` by hand makes it untrusted,
  and Codex skips it without a warning. Rerun `install` instead.
- Codex in `codex exec --json`: the refusal message reaches stderr and the
  rollout, not the stdout event stream.

## Contributing

Contributor rules (when to add a hook, how to write its refusal, required
tests, release steps) are in [AGENTS.md](AGENTS.md).

## Development

    python3 -m unittest discover -s tests -v

`tests/test_install.py` installs into temporary homes. Each test points `HOME`,
`CODEX_HOME` and `CLAUDE_CONFIG_DIR` into its temporary directory and passes
`--prefix`, `--claude-home` and every `--codex-home` explicitly, so no test can
fall back to your real homes. When trying the installer by hand, do the same:
`install`/`uninstall` without `--codex-home` act on `$CODEX_HOME` or `~/.codex`.
Its Codex trust tests run only when a real Codex binary is available
(`AGENT_SAFETY_HOOKS_CODEX_BIN` or the standalone install), so CI covers the
Claude side and the hooks.
