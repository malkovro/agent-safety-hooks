#!/usr/bin/env python3
"""Install, inspect or remove agent-safety-hooks for Claude Code and Codex.

    ./install.py install   [options]   copy this version to a stable place and register its hooks
    ./install.py status    [options]   show the installed version and what each runtime has registered
    ./install.py uninstall [options]   remove this package's registrations

The package is reactive only: it registers hooks and puts no rule text in model
context (CLAUDE.md, AGENTS.md). A hook explains the mistake and gives the safe
alternative only when it refuses a matching tool call. Install and uninstall
also remove guidance that earlier versions placed in CLAUDE.md / AGENTS.md, but
only text that matches it exactly (see LEGACY_GUIDANCE); anything else in those
files is left as it is.

Installing is safe to repeat. Each run replaces this package's own entries (and
adopts older registrations of the same guard scripts, wherever they pointed)
instead of adding duplicates, and leaves every other setting as it was. Files it
changes are backed up first under <prefix>/backups/<timestamp>/. Requires
Python 3.11+ for the Codex part (tomllib); the hooks themselves run on 3.9+.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

NAME = "agent-safety-hooks"
REPO = Path(__file__).resolve().parent

# Every hook this package registers: (event, tool matcher, script under hooks/).
# Adding a guard means adding a script, its test and one line here.
HOOKS = [
    ("PreToolUse", "Bash", "heroku-release-info-guard"),
]
PAYLOAD = ["VERSION", "README.md", "CHANGELOG.md", "install.py", "hooks"]

# Guidance that version 0.1.0 put into CLAUDE.md / AGENTS.md: between the MD_BEGIN
# and MD_END markers, or the same text written there without the markers. Install
# and uninstall remove exactly these texts (as whole blocks) and nothing else. Never edit an entry; add one only for text a released version installed.
LEGACY_GUIDANCE = [
    '## Heroku release inspection\n'
    '\n'
    "Never run `heroku releases:info` in its default text form or with `--shell`/`-s`: both print the release's config vars (secrets) into tool output. For release metadata use:\n"
    '\n'
    "    heroku releases:info <release> --app <app> --json | jq '{id, version, status, created_at, updated_at}'\n"
    '\n'
    'Select only the metadata fields you need before the output reaches you. Stripping a Config vars section after the raw output has been produced does not count. A pre-execution hook refuses the unsafe forms; do not work around it (scripts, `eval`, variables).\n',
]

CODEX_EVENT_KEYS = {"PreToolUse": "pre_tool_use"}
TOML_BEGIN = "# >>> agent-safety-hooks managed block: do not edit, rerun install.py >>>"
TOML_END = "# <<< agent-safety-hooks managed block <<<"
MD_BEGIN = "<!-- agent-safety-hooks:begin (managed: rerun install.py to change) -->"
MD_END = "<!-- agent-safety-hooks:end -->"


class InstallError(Exception):
    pass


def managed_scripts():
    return {script for _, _, script in HOOKS}


def script_of(command):
    """The managed script a hook command runs, or None. Matches by file name, so
    older registrations of the same guard (other paths) are recognised too."""
    if not isinstance(command, str):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if not words:
        return None
    if len(words) == 2 and os.path.basename(words[0]).startswith("python"):
        words = words[1:]  # `python3 /path/guard`
    name = os.path.basename(words[0])
    return name if name in managed_scripts() else None


def hook_command(prefix, script):
    return shlex.quote(str(prefix / "current" / "hooks" / script))


# ---------------------------------------------------------------- files

def atomic_write(path, text):
    """Write through a symlink to its target, keeping the target's mode."""
    real = Path(os.path.realpath(path))
    real.parent.mkdir(parents=True, exist_ok=True)
    mode = real.stat().st_mode & 0o7777 if real.exists() else 0o600
    fd, tmp = tempfile.mkstemp(dir=real.parent, prefix="." + real.name + ".")
    with os.fdopen(fd, "w", newline="") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, real)


class Backup:
    def __init__(self, prefix, stamp):
        self.dir = prefix / "backups" / stamp
        self.saved = {}

    def save(self, path):
        real = os.path.realpath(path)
        if real in self.saved:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        if os.path.exists(real):
            dest = self.dir / ("%d-%s" % (len(self.saved), os.path.basename(real)))
            shutil.copy2(real, dest)
            self.saved[real] = str(dest)
        else:
            self.saved[real] = None  # did not exist: restoring means removing it
        (self.dir / "files.json").write_text(json.dumps(self.saved, indent=2) + "\n")

    def restore(self):
        for real, copy in self.saved.items():
            if copy is None:
                if os.path.exists(real):
                    os.remove(real)
            else:
                shutil.copy2(copy, real)


# ---------------------------------------------------------------- Claude settings.json

def claude_edit(settings_path, prefix, install):
    data = json.loads(Path(settings_path).read_text()) if Path(settings_path).exists() else {}
    if not isinstance(data, dict):
        raise InstallError("%s is not a JSON object" % settings_path)
    hooks = data.get("hooks", {})
    removed = []
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for group in groups:
            handlers = group.get("hooks", []) if isinstance(group, dict) else []
            kept = [h for h in handlers if not (isinstance(h, dict) and script_of(h.get("command")))]
            removed += [h["command"] for h in handlers if h not in kept]
            if kept or not handlers:
                if len(kept) != len(handlers):
                    group = dict(group, hooks=kept)
                kept_groups.append(group)
        hooks[event] = kept_groups
    if install:
        for event, matcher, script in HOOKS:
            hooks.setdefault(event, []).append(
                {"matcher": matcher, "hooks": [{"type": "command", "command": hook_command(prefix, script)}]}
            )
    for event in [e for e, g in hooks.items() if g == []]:
        del hooks[event]
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n", removed


def claude_registered(settings_path):
    if not Path(settings_path).exists():
        return []
    data = json.loads(Path(settings_path).read_text())
    found = []
    for event, groups in (data.get("hooks") or {}).items():
        for group in groups if isinstance(groups, list) else []:
            for h in group.get("hooks", []) if isinstance(group, dict) else []:
                if isinstance(h, dict) and script_of(h.get("command")):
                    found.append((event, group.get("matcher"), h["command"]))
    return found


# ---------------------------------------------------------------- Codex config.toml

HEADER = re.compile(r"^\s*(\[\[?)\s*([^\]]+?)\s*(\]\]?)\s*(#.*)?$")
STATE_HEADER = re.compile(r'^\s*\[\s*hooks\s*\.\s*state\s*\.\s*"((?:[^"\\]|\\.)*)"\s*\]\s*(#.*)?$')
STATE_KEY = re.compile(r"^(.*):([a-z_]+):(\d+):(\d+)$")


def norm(name):
    return re.sub(r"\s+", "", name)


def sections(lines):
    """[(start, end, header_name, is_array)] for each table header; text before the
    first header is not a section."""
    heads = []
    for i, line in enumerate(lines):
        m = HEADER.match(line)
        if m and m.group(1) == m.group(3)[::-1].replace("]", "["):
            heads.append((i, norm(m.group(2)), m.group(1) == "[["))
    out = []
    for k, (i, name, arr) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        out.append((i, end, name, arr))
    return out


def codex_key_path(home):
    # Codex keys trust by CODEX_HOME resolved to an absolute real directory plus
    # config.toml, without resolving a symlinked config.toml itself.
    return os.path.join(os.path.realpath(home), "config.toml")


def strip_hooks(data):
    return {k: v for k, v in data.items() if k != "hooks"}


def codex_edit(config_path, homes, prefix, hashes, install):
    """Return (new_text, removed_commands). hashes maps script -> trusted hash."""
    if tomllib is None:
        raise InstallError("the Codex part needs Python 3.11+ (tomllib); run install.py with a newer python3")
    text = Path(config_path).read_text() if Path(config_path).exists() else ""
    old = tomllib.loads(text)
    lines = text.splitlines()
    real_config = os.path.realpath(config_path)

    # Codex keys trust by a group's index in the file as it is now, managed block
    # included. orig_of[i] is that index for the i-th group left outside the block.
    all_group_lines = [s[0] for s in sections(lines) if s[3] and s[2] == "hooks.PreToolUse"]
    if len(all_group_lines) != len((old.get("hooks") or {}).get("PreToolUse") or []):
        raise InstallError(
            "%s: hooks.PreToolUse is not written as [[hooks.PreToolUse]] tables only; edit it by hand" % config_path
        )
    block_idx = set()
    # Drop the previous managed block.
    if TOML_BEGIN in lines:
        b = lines.index(TOML_BEGIN)
        if TOML_END not in lines[b:]:
            raise InstallError("%s: managed block has no end marker; fix it by hand" % config_path)
        e = b + lines[b:].index(TOML_END)
        block_idx = {i for i, n in enumerate(all_group_lines) if b < n < e}
        # Codex's own config writer puts new [hooks.state."..."] tables next to the
        # existing ones, i.e. inside this block. Keep every table in the block except
        # the guard's groups and the guard's own trust entries.
        inner = lines[b + 1:e]
        salvaged = []
        for s, t, name, _ in sections(inner):
            if name == "hooks.PreToolUse" or name.startswith("hooks.PreToolUse."):
                continue
            m = STATE_HEADER.match(inner[s])
            km = m and STATE_KEY.match(json.loads('"%s"' % m.group(1)))
            if km and km.group(2) == "pre_tool_use" and int(km.group(3)) in block_idx \
                    and os.path.realpath(km.group(1)) == real_config:
                continue
            salvaged += inner[s:t]
        lines = lines[:b] + salvaged + lines[e + 1:]
        base = tomllib.loads("\n".join(lines) + "\n")
    else:
        base = old
    orig_of = [i for i in range(len(all_group_lines)) if i not in block_idx]

    groups = (base.get("hooks") or {}).get("PreToolUse") or []
    secs = sections(lines)
    group_secs = [s for s in secs if s[3] and s[2] == "hooks.PreToolUse"]
    if len(group_secs) != len(groups):
        raise InstallError(
            "%s: hooks.PreToolUse is not written as [[hooks.PreToolUse]] tables only; edit it by hand" % config_path
        )
    removed_idx, removed_cmds = set(), []
    for i, group in enumerate(groups):
        cmds = [h.get("command") for h in group.get("hooks", [])]
        hits = [c for c in cmds if script_of(c)]
        if hits and len(hits) != len(cmds):
            raise InstallError("%s: hook group %d mixes this package's guard with other handlers; edit it by hand" % (config_path, i))
        if hits:
            removed_idx.add(i)
            removed_cmds += hits

    drop = set()
    for i in removed_idx:
        start = group_secs[i][0]
        # the group header, then its [[hooks.PreToolUse.hooks]] / [hooks.PreToolUse.*] sub-tables
        k = next(n for n, sec in enumerate(secs) if sec[0] == start)
        drop.update(range(secs[k][0], secs[k][1]))
        for sec in secs[k + 1:]:
            if not sec[2].startswith("hooks.PreToolUse."):
                break
            drop.update(range(sec[0], sec[1]))
        j = start - 1  # a comment directly above that names the guard
        while j >= 0 and lines[j].lstrip().startswith("#") and any(n in lines[j] for n in managed_scripts()):
            drop.add(j)
            j -= 1

    # Trust keys outside the block use original indices; the managed block's own
    # groups are removed too, so groups appended after it move up as well.
    removed_orig = block_idx | {orig_of[i] for i in removed_idx}

    def shift(i):
        return i - sum(1 for r in removed_orig if r < i)

    rekeyed = {}
    for s in secs:
        m = STATE_HEADER.match(lines[s[0]])
        if not m:
            continue
        key = json.loads('"%s"' % m.group(1))
        km = STATE_KEY.match(key)
        if not km or km.group(2) != "pre_tool_use" or os.path.realpath(km.group(1)) != real_config:
            continue
        i = int(km.group(3))
        if i in removed_orig:
            drop.update(range(s[0], s[1]))
        elif shift(i) != i:
            new_key = "%s:pre_tool_use:%d:%s" % (km.group(1), shift(i), km.group(4))
            lines[s[0]] = "[hooks.state.%s]" % json.dumps(new_key)
            rekeyed[key] = new_key

    kept = [l for n, l in enumerate(lines) if n not in drop]
    while kept and not kept[-1].strip():
        kept.pop()
    remaining = len(groups) - len(removed_idx)

    added_state = {}
    if install:
        block = [TOML_BEGIN, "# %s %s: %s" % (NAME, read_version(prefix / "current"), ", ".join(managed_scripts()))]
        n = remaining
        for event, matcher, script in HOOKS:
            block += ["", "[[hooks.%s]]" % event, "matcher = %s" % json.dumps(matcher), "",
                      "[[hooks.%s.hooks]]" % event, 'type = "command"',
                      "command = %s" % json.dumps(hook_command(prefix, script))]
            for home in homes:
                key = "%s:%s:%d:0" % (codex_key_path(home), CODEX_EVENT_KEYS[event], n)
                block += ["", "[hooks.state.%s]" % json.dumps(key), "trusted_hash = %s" % json.dumps(hashes[script])]
                added_state[key] = hashes[script]
            n += 1
        block.append(TOML_END)
        kept += ([""] if kept else []) + block
    new_text = "\n".join(kept) + "\n" if kept else ""

    # Everything outside hooks must be untouched, and hooks must change exactly as intended.
    try:
        new = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as exc:
        raise InstallError("%s: refusing to write, the result would not parse (%s); edit hooks by hand" % (config_path, exc))
    if strip_hooks(new) != strip_hooks(old):
        raise InstallError("%s: refusing to write, non-hook settings would change" % config_path)
    old_hooks, new_hooks = dict(old.get("hooks") or {}), dict(new.get("hooks") or {})
    want_groups = [g for i, g in enumerate(groups) if i not in removed_idx]
    if install:
        want_groups += [{"matcher": m, "hooks": [{"type": "command", "command": hook_command(prefix, s)}]} for _, m, s in HOOKS]
    if (new_hooks.get("PreToolUse") or []) != want_groups:
        raise InstallError("%s: refusing to write, PreToolUse hooks would not come out as intended" % config_path)
    for k in set(old_hooks) | set(new_hooks):
        if k not in ("PreToolUse", "state") and old_hooks.get(k) != new_hooks.get(k):
            raise InstallError("%s: refusing to write, hooks.%s would change" % (config_path, k))
    return new_text, removed_cmds


def codex_bin(arg):
    if arg:
        return arg
    if os.environ.get("AGENT_SAFETY_HOOKS_CODEX_BIN"):
        return os.environ["AGENT_SAFETY_HOOKS_CODEX_BIN"]
    # A wrapper `codex` on PATH may override CODEX_HOME; prefer the standalone binary.
    standalone = Path.home() / ".codex" / "packages" / "standalone" / "current" / "bin" / "codex"
    if standalone.exists():
        return str(standalone)
    return shutil.which("codex")


def codex_hooks_list(binary, home):
    """User-layer hooks as Codex itself reports them (codex app-server, hooks/list)."""
    env = dict(os.environ, CODEX_HOME=str(home))
    proc = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, env=env, cwd=str(home))

    def send(msg):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def recv(want):
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == want:
                if "error" in msg:
                    raise InstallError("codex app-server %s: %s" % (want, msg["error"]))
                return msg["result"]
        raise InstallError("codex app-server exited before answering (CODEX_HOME=%s)" % home)

    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": NAME, "version": "1"}}})
        recv(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "hooks/list", "params": {"cwds": [str(home)]}})
        result = recv(2)
    finally:
        proc.kill()
        proc.wait()
        proc.stdin.close()
        proc.stdout.close()
    hooks, problems = [], []
    for entry in result.get("data", []):
        hooks += [h for h in entry.get("hooks", []) if h.get("source") == "user"]
        problems += entry.get("errors", [])
    return hooks, problems


def codex_hashes(binary, prefix):
    """Codex's trust hash for each managed hook entry. The hash covers the entry
    (command, matcher, ...) and not the path of the config file, so it is taken
    from a scratch CODEX_HOME holding only these entries; the real config is then
    written once, already trusted, with no window where the guard is skipped."""
    with tempfile.TemporaryDirectory(prefix="ash-codex-") as scratch:
        body = []
        for event, matcher, script in HOOKS:
            body += ["[[hooks.%s]]" % event, "matcher = %s" % json.dumps(matcher),
                     "[[hooks.%s.hooks]]" % event, 'type = "command"',
                     "command = %s" % json.dumps(hook_command(prefix, script)), ""]
        Path(scratch, "config.toml").write_text("\n".join(body))
        hooks, problems = codex_hooks_list(binary, scratch)
        if problems:
            raise InstallError("codex reported config errors for the managed hooks: %s" % problems)
    by_command = {h["command"]: h["currentHash"] for h in hooks}
    out = {}
    for _, _, script in HOOKS:
        cmd = hook_command(prefix, script)
        if cmd not in by_command:
            raise InstallError("codex did not list the managed hook %s" % cmd)
        out[script] = by_command[cmd]
    return out


def codex_check(binary, home, prefix):
    """Problems with the managed hooks as Codex sees them under this home ([] = fine)."""
    hooks, errors = codex_hooks_list(binary, home)
    issues = ["config error: %s" % e for e in errors]
    want_source = codex_key_path(home)
    for _, _, script in HOOKS:
        mine = [h for h in hooks if script_of(h.get("command")) == script]
        if len(mine) != 1:
            issues.append("%s registered %d times" % (script, len(mine)))
            continue
        h = mine[0]
        if h["command"] != hook_command(prefix, script):
            issues.append("%s points at %s" % (script, h["command"]))
        if h.get("trustStatus") != "trusted":
            issues.append("%s is %s (Codex skips untrusted hooks silently)" % (script, h.get("trustStatus")))
        if h.get("sourcePath") != want_source:
            issues.append("%s came from %s, expected %s (is the codex binary a wrapper that changes CODEX_HOME?)"
                          % (script, h.get("sourcePath"), want_source))
    return issues


# ---------------------------------------------------------------- legacy guidance (Markdown)

def read_exact(path):
    """File text with its line endings as they are (no newline translation)."""
    with open(path, newline="") as f:
        return f.read()


_BREAKS = re.compile(r"(?:\r?\n)+")


def _cut(text, start, end, nl):
    """text without text[start:end]. Only the line breaks next to the cut change:
    what is left on both sides is joined by one blank line."""
    before = re.sub(r"(?:\r?\n)+\Z", "", text[:start])
    after = re.sub(r"\A(?:\r?\n)+", "", text[end:])
    if not before.strip():
        before = ""
    if before and after:
        return before + nl + nl + after
    if before:
        return before + nl
    return after if after.strip() else ""


def _standalone(text, start, end):
    """Is text[start:end] a whole section: file start or a blank line before it,
    and after it the file end or (after blank lines) a heading of level 1 or 2,
    so no text of the user's runs on under the same heading?"""
    pre, post = text[:start], text[end:]
    if pre.strip() and not re.search(r"\r?\n\r?\n\Z", pre):
        return False
    if post and not re.match(r"\r?\n", post):
        return False
    rest = post.lstrip("\r\n")
    return not rest.strip() or re.match(r"#{1,2}[ \t]", rest) is not None


_BEGIN = re.compile(r"(?m)^" + re.escape(MD_BEGIN) + r"[ \t]*(?=\r?\n|\Z)")
_END = re.compile(r"(?m)^" + re.escape(MD_END) + r"[ \t]*(?=\r?\n|\Z)")


def _marked_blocks(text):
    """([(start, end, content)], unpaired): 0.1.0 marked blocks, each marker alone
    on its own line, and the number of begin markers that have no end marker."""
    blocks, unpaired, pos = [], 0, 0
    while True:
        b = _BEGIN.search(text, pos)
        if not b:
            return blocks, unpaired
        e = _END.search(text, b.end())
        nb = _BEGIN.search(text, b.end())
        if not e or (nb and nb.start() < e.start()):
            unpaired += 1
            pos = b.end()
            continue
        brk = re.match(r"\r?\n", text[e.end():])
        stop = e.end() + (brk.end() if brk else 0)
        blocks.append((b.start(), stop, text[b.end():e.start()]))
        pos = stop


def _known_patterns():
    # Each known text, matching LF or CRLF line breaks.
    return [re.compile(r"\r?\n".join(re.escape(line) for line in g.strip().split("\n")))
            for g in LEGACY_GUIDANCE]


def _nl(s):
    return "\r\n" if "\r\n" in s else "\n"


def md_clean(text):
    """Remove this package's guidance from a CLAUDE.md / AGENTS.md text.
    Returns (new_text, removed, kept): removed lists what was taken out; kept lists
    what looks like this package's but is not exactly a known text, so was left
    alone (a hand-edited marked block, a begin marker without its end marker).
    Line endings are kept (LF or CRLF, also mixed)."""
    removed = []
    while True:
        blocks, _ = _marked_blocks(text)
        for b, e, inner in blocks:
            if _is_known(inner):
                text = _cut(text, b, e, _nl(text[b:e]))
                removed.append("marked block")
                break
        else:
            break
    for pattern in _known_patterns():
        pos = 0
        while True:
            m = pattern.search(text, pos)
            if not m:
                break
            inside = any(b <= m.start() < e for b, e, _ in _marked_blocks(text)[0])
            if not inside and _standalone(text, m.start(), m.end()):
                text = _cut(text, m.start(), m.end(), _nl(m.group(0)))
                removed.append(m.group(0).splitlines()[0])
                pos = 0
            else:
                pos = m.start() + 1
    blocks, unpaired = _marked_blocks(text)
    kept = ["marked block with changed content"] * len(blocks) + ["begin marker without end marker"] * unpaired
    return text, removed, kept


def _is_known(inner):
    """Is the content of a marked block exactly one or more known texts joined by
    blank lines (as 0.1.0 wrote them)?"""
    rest = inner.replace("\r\n", "\n").strip()
    known = sorted((g.strip() for g in LEGACY_GUIDANCE), key=len, reverse=True)
    if not rest:
        return False
    while rest:
        for g in known:
            if rest.startswith(g) and (len(rest) == len(g) or rest[len(g):].startswith("\n\n")):
                rest = rest[len(g):].lstrip("\n")
                break
        else:
            return False
    return True


def guidance_files(claude, homes):
    files = [claude / "CLAUDE.md"] if claude else []
    return files + unique_by_real([h / "AGENTS.md" for h in homes])


# ---------------------------------------------------------------- package copy

def read_version(root):
    return Path(root, "VERSION").read_text().strip()


def source_revision():
    try:
        rev = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True, check=True).stdout.strip()
        return rev, bool(dirty)
    except (OSError, subprocess.CalledProcessError):
        return None, None


def place_package(prefix):
    version = read_version(REPO)
    versions = prefix / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=versions, prefix=".staging-"))
    try:
        for item in PAYLOAD:
            src = REPO / item
            (shutil.copytree if src.is_dir() else shutil.copy2)(src, staging / item)
    except BaseException:
        shutil.rmtree(staging)
        raise
    rev, dirty = source_revision()
    (staging / "BUILD.json").write_text(json.dumps({"version": version, "commit": rev, "dirty": dirty}, indent=2) + "\n")
    target = versions / version
    replaced = None
    if target.exists():
        # Reinstalling the same version: keep the old copy aside until the install
        # is verified, so a failed install can put it back (see restore_version).
        replaced = Path(tempfile.mkdtemp(dir=versions, prefix=".old-")) / version
        os.replace(target, replaced)
    os.replace(staging, target)
    current = prefix / "current"
    previous = os.readlink(current) if current.is_symlink() else None
    link = prefix / (".current-%d" % os.getpid())
    os.symlink(os.path.join("versions", version), link)
    os.replace(link, current)  # atomic switch: the registered path never disappears
    return version, rev, dirty, previous, replaced


def restore_version(prefix, version, replaced):
    """Undo place_package's replacement of an existing versions/<version>."""
    target = prefix / "versions" / version
    failed = Path(tempfile.mkdtemp(dir=prefix / "versions", prefix=".failed-"))
    os.replace(target, failed / version)
    os.replace(replaced, target)
    shutil.rmtree(failed)
    os.rmdir(replaced.parent)


# ---------------------------------------------------------------- commands

def targets(args, prefix):
    """Claude home and Codex homes to act on. The Codex homes are the ones asked
    for plus every home a previous install covered (install.json): their trust
    entries live in the same managed block, so leaving one out would drop its
    trust. To stop covering a home, uninstall and install again without it."""
    claude = None if args.no_claude else Path(args.claude_home).expanduser()
    if args.no_codex:
        return claude, []
    homes = [Path(h).expanduser() for h in (args.codex_home or [os.environ.get("CODEX_HOME") or "~/.codex"])]
    manifest = prefix / "install.json"
    earlier = (json.loads(manifest.read_text()).get("codexHomes") or []) if manifest.exists() else []
    homes += [Path(h) for h in earlier if Path(h).is_dir()]
    return claude, unique_by_real(homes)


def unique_by_real(paths):
    seen, out = set(), []
    for p in paths:
        r = os.path.realpath(p)
        if r not in seen:
            seen.add(r)
            out.append(p)
    return out


def apply(args, install):
    prefix = Path(args.prefix).expanduser()
    claude, homes = targets(args, prefix)
    binary = codex_bin(args.codex_bin) if homes else None
    if homes and not binary:
        raise InstallError("no codex binary found; pass --codex-bin or --no-codex")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report: dict = {"action": "install" if install else "uninstall"}
    if install:
        version, rev, dirty, previous, replaced = place_package(prefix)
        report.update(version=version, commit=rev, dirty=dirty, previous=previous)
    report["codexHomes"] = [str(h) for h in homes]
    backup = Backup(prefix, stamp)
    try:
        writes = []
        if claude:
            settings = claude / "settings.json"
            text, removed = claude_edit(settings, prefix, install)
            writes.append((settings, text))
            report["claude"] = {"settings": str(settings), "replaced": removed}
        if homes:
            hashes = codex_hashes(binary, prefix) if install else {}
            report["codex"] = []
            configs = {}
            for home in homes:
                configs.setdefault(os.path.realpath(home / "config.toml"), []).append(home)
            for real, its_homes in configs.items():
                text, removed = codex_edit(its_homes[0] / "config.toml", its_homes, prefix, hashes, install)
                writes.append((its_homes[0] / "config.toml", text))
                report["codex"].append({"config": real, "homes": [str(h) for h in its_homes], "replaced": removed})
        # No rule text in model context: take out guidance earlier versions added.
        report["guidance"] = {}
        for path in guidance_files(claude, homes):
            if not Path(path).exists():
                continue
            text, removed, kept = md_clean(read_exact(path))
            writes.append((path, text))
            report["guidance"][str(path)] = {"removed": removed, "keptChanged": kept}
        for path, text in writes:
            old = read_exact(path) if Path(path).exists() else None
            if old == text or (old is None and not text):
                continue
            backup.save(path)
            atomic_write(path, text)
        problems = []
        for home in homes:
            issues = codex_check(binary, home, prefix) if install else [
                i for i in codex_check(binary, home, prefix) if "registered 0 times" not in i]
            problems += ["codex %s: %s" % (home, i) for i in issues]
        if claude:
            found = claude_registered(claude / "settings.json")
            if install and sorted(c for _, _, c in found) != sorted(hook_command(prefix, s) for _, _, s in HOOKS):
                problems.append("claude: registered %s" % found)
            if not install and found:
                problems.append("claude: still registered %s" % found)
        if problems:
            raise InstallError("verification failed, changes rolled back:\n  " + "\n  ".join(problems))
    except Exception:
        backup.restore()
        if install:
            if replaced:
                restore_version(prefix, version, replaced)
            current = prefix / "current"
            if report["previous"]:
                link = prefix / (".current-%d" % os.getpid())
                os.symlink(report["previous"], link)
                os.replace(link, current)
            else:
                current.unlink()
        raise
    report["backups"] = str(backup.dir) if backup.saved else None
    if install and replaced:
        shutil.rmtree(replaced.parent)
    if install:
        earlier = prefix / "install.json"
        backups = json.loads(earlier.read_text()).get("backups", []) if earlier.exists() else []
        backups = [b for b in (backups if isinstance(backups, list) else [backups]) if b]
        if report["backups"]:
            backups.append(report["backups"])
        manifest = {"name": NAME, "version": report["version"], "commit": report["commit"], "dirty": report["dirty"],
                    "installedAt": stamp, "previous": report["previous"], "prefix": str(prefix),
                    "hooks": {s: hook_command(prefix, s) for _, _, s in HOOKS},
                    "claudeHome": str(claude) if claude else None, "codexHomes": [str(h) for h in homes],
                    "backups": backups}
        atomic_write(prefix / "install.json", json.dumps(manifest, indent=2) + "\n")
    else:
        Path(prefix / "install.json").unlink(missing_ok=True)
    print(json.dumps(report, indent=2))


def status(args):
    prefix = Path(args.prefix).expanduser()
    claude, homes = targets(args, prefix)
    out = {"prefix": str(prefix)}
    manifest = prefix / "install.json"
    out["installed"] = json.loads(manifest.read_text()) if manifest.exists() else None
    current = prefix / "current"
    out["current"] = os.readlink(current) if current.is_symlink() else None
    if (current / "BUILD.json").exists():
        out["build"] = json.loads((current / "BUILD.json").read_text())
    ok = out["installed"] is not None
    if claude:
        found = claude_registered(claude / "settings.json")
        out["claude"] = {"registered": [c for _, _, c in found]}
        ok &= sorted(c for _, _, c in found) == sorted(hook_command(prefix, s) for _, _, s in HOOKS)
    out["guidance"] = {}
    for path in guidance_files(claude, homes):
        if Path(path).exists():
            _, removed, kept = md_clean(read_exact(path))
            out["guidance"][str(path)] = (removed + kept) or "none"
            ok &= not (removed or kept)
    if homes:
        binary = codex_bin(args.codex_bin)
        out["codex"] = {}
        for home in homes:
            issues = codex_check(binary, home, prefix) if binary else ["no codex binary"]
            out["codex"][str(home)] = issues or "ok"
            ok &= not issues
    out["ok"] = bool(ok)
    print(json.dumps(out, indent=2))
    return 0 if ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["install", "status", "uninstall"])
    p.add_argument("--prefix", default="~/.local/share/" + NAME, help="stable install location (default: %(default)s)")
    p.add_argument("--claude-home", default="~/.claude", help="Claude config dir (default: %(default)s)")
    p.add_argument("--codex-home", action="append", help="Codex home; repeat for several (default: $CODEX_HOME or ~/.codex)")
    p.add_argument("--codex-bin", help="real codex binary (default: $AGENT_SAFETY_HOOKS_CODEX_BIN, the standalone install, or PATH)")
    p.add_argument("--no-claude", action="store_true")
    p.add_argument("--no-codex", action="store_true")
    args = p.parse_args(argv)
    try:
        if args.command == "status":
            return status(args)
        apply(args, install=args.command == "install")
    except InstallError as exc:
        print("%s: %s" % (NAME, exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
