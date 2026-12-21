"""install.py against temporary homes.

Requirements protected here: installing puts no rule text in model context
(CLAUDE.md, AGENTS.md) and removes exactly the guidance 0.1.0 installed, keeping
everything else; it keeps every unrelated setting, replaces
older registrations of the same guard instead of duplicating them, gives the
same files when repeated, registers the guard at the stable installed path (not
this checkout), and for Codex leaves the guard and the user's own hooks trusted
(Codex silently skips untrusted hooks), keeps the trust of every home covered
by an earlier install when a reinstall names fewer homes, keeps the trust of
user hooks appended after the managed block through reinstall, upgrade and
uninstall, including trust that Codex's own config writer records inside the
managed block, and when a reinstall fails verification puts back exactly what was
installed before. The Codex trust tests need the real Codex binary because
trust hashes come from it; they are skipped without one.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install.py"
GUARD = "heroku-release-info-guard"
LEGACY = "/Users/example/Projects/legacy-checkout/bin/" + GUARD
UNSAFE = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
          "tool_input": {"command": "heroku releases:info v12 --app sentinel-demo-app"}}


def codex_binary():
    for candidate in (os.environ.get("AGENT_SAFETY_HOOKS_CODEX_BIN"),
                      str(Path.home() / ".codex/packages/standalone/current/bin/codex")):
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    return None


# Located once, before setUp points HOME at a temporary directory.
CODEX_BIN = codex_binary()


def run(*args, installer=INSTALL):
    # os.environ is patched in setUp: HOME, CODEX_HOME and CLAUDE_CONFIG_DIR point
    # into the test's temporary directory, so no default can reach a real home.
    proc = subprocess.run([sys.executable, str(installer), *args], capture_output=True, text=True, timeout=300)
    return proc


def read(path):
    return Path(path).read_text()


def exact(path):
    return Path(path).read_bytes().decode()


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ash-test-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        # Every default the installer could fall back to stays inside self.tmp.
        isolated = {"HOME": str(self.tmp / "home"), "CODEX_HOME": str(self.tmp / "default-codex-home"),
                    "CLAUDE_CONFIG_DIR": str(self.tmp / "default-claude-home")}
        patcher = mock.patch.dict(os.environ, isolated)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.prefix = self.tmp / "share" / "agent-safety-hooks"
        self.claude = self.tmp / ".claude"
        self.claude.mkdir()
        self.stable = str(self.prefix / "current" / "hooks" / GUARD)

    def install(self, *extra, command="install", installer=INSTALL):
        proc = run(command, "--prefix", str(self.prefix), "--claude-home", str(self.claude), *extra, installer=installer)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return proc

    @unittest.skipIf(sys.version_info < (3, 11), "installer needs tomllib")
    def test_claude_install_is_repeatable_and_keeps_other_settings(self):
        settings = {
            "permissions": {"allow": ["mcp__example__tool"]},
            "model": "opus",
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": LEGACY}]}],
                "Stop": [{"hooks": [{"type": "command", "command": "/opt/user/notify-done"}]}],
            },
        }
        (self.claude / "settings.json").write_text(json.dumps(settings))
        (self.claude / "CLAUDE.md").write_text("# Notes\n\nKeep answers short.\n")

        self.install("--no-codex")
        first = {f: read(self.claude / f) for f in ("settings.json", "CLAUDE.md")}
        self.install("--no-codex")
        self.assertEqual({f: read(self.claude / f) for f in first}, first, "second install changed the files")

        data = json.loads(first["settings.json"])
        self.assertEqual(data["hooks"]["PreToolUse"],
                         [{"matcher": "Bash", "hooks": [{"type": "command", "command": self.stable}]}])
        self.assertEqual({k: v for k, v in data.items() if k != "hooks"},
                         {k: v for k, v in settings.items() if k != "hooks"})
        self.assertEqual(data["hooks"]["Stop"], settings["hooks"]["Stop"])
        # Reactive only: no rule text added to model context.
        self.assertEqual(first["CLAUDE.md"], "# Notes\n\nKeep answers short.\n")

        # The registered command is the installed copy, independent of this checkout, and it refuses.
        manifest = json.loads(read(self.prefix / "install.json"))
        self.assertEqual(manifest["version"], read(ROOT / "VERSION").strip())
        self.assertEqual(os.readlink(self.prefix / "current"), "versions/" + manifest["version"])
        hook = subprocess.run(["sh", "-c", self.stable], input=json.dumps(UNSAFE), capture_output=True, text=True)
        decision = json.loads(hook.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("heroku releases:info v12 --app sentinel-demo-app --json | jq", decision["permissionDecisionReason"])

        self.install("--no-codex", command="uninstall")
        data = json.loads(read(self.claude / "settings.json"))
        self.assertNotIn("PreToolUse", data["hooks"])
        self.assertEqual(data["hooks"]["Stop"], settings["hooks"]["Stop"])
        self.assertEqual(read(self.claude / "CLAUDE.md"), "# Notes\n\nKeep answers short.\n")

    def test_legacy_guidance_is_exactly_what_0_1_0_shipped(self):
        sys.path.insert(0, str(ROOT))
        import install as ash
        # sha256 of instructions/heroku-release-inspection.md at v0.1.0
        self.assertEqual(hashlib.sha256(ash.LEGACY_GUIDANCE[0].encode()).hexdigest(),
                         "7621f26ca23da80aa959da3bfba067b5635ac0ebe78114355bf5bf896d0598a9")
        shipped = subprocess.run(["git", "-C", str(ROOT), "show", "v0.1.0:instructions/heroku-release-inspection.md"],
                                 capture_output=True, text=True)
        if shipped.returncode == 0:
            self.assertEqual(shipped.stdout, ash.LEGACY_GUIDANCE[0])

    @unittest.skipIf(sys.version_info < (3, 11), "installer needs tomllib")
    def test_install_removes_only_0_1_0_guidance(self):
        sys.path.insert(0, str(ROOT))
        import install as ash
        g = ash.LEGACY_GUIDANCE[0]
        marked = ash.MD_BEGIN + "\n" + g.strip() + "\n" + ash.MD_END + "\n"
        changed = g.replace("Never run", "Please never run")
        cases = {
            # what 0.1.0's install wrote after the user's notes
            "marked-after-notes": ("# Notes\n\nKeep answers short.\n\n" + marked, "# Notes\n\nKeep answers short.\n"),
            # only the marked block (0.1.0 created the file)
            "marked-only": (marked, ""),
            # the same text without markers, alone in the file
            "unmarked-only": (g, ""),
            # unmarked between the user's own sections
            "unmarked-between": ("# Mine\n\nA.\n\n" + g + "\n## Other\n\nB.\n", "# Mine\n\nA.\n\n## Other\n\nB.\n"),
            # changed by hand: not ours any more, keep it
            "unmarked-changed": ("# Mine\n\n" + changed, "# Mine\n\n" + changed),
            # quoted inside a larger block: not a whole block, keep it
            "quoted": ("> " + g, "> " + g),
            # unrelated instructions only
            "unrelated": ("# Mine\n\nUse tabs.\n", "# Mine\n\nUse tabs.\n"),
            # CRLF file: the guidance goes, every other line ending stays CRLF
            "crlf": ("# Mine\r\n\r\nA.\r\n\r\n" + marked.replace("\n", "\r\n") + "\r\n" + g.replace("\n", "\r\n")
                     + "\r\n## Other\r\n\r\nB.\r\n", "# Mine\r\n\r\nA.\r\n\r\n## Other\r\n\r\nB.\r\n"),
            # the user's own paragraph continues under the same heading: keep it all
            "user-text-under-heading": ("# Mine\n\nA.\n\n" + g + "\nMy own note on releases.\n",
                                        "# Mine\n\nA.\n\n" + g + "\nMy own note on releases.\n"),
            # the begin marker quoted in the user's text does not pair with the real block
            "marker-quoted": ("Note: `" + ash.MD_BEGIN + "` marks managed text.\n\n" + marked,
                              "Note: `" + ash.MD_BEGIN + "` marks managed text.\n"),
            # mixed line endings: the user's CRLF lines, 0.1.0's LF block
            "mixed": ("A\r\n\r\n" + marked + "\nB\r\nC\r\n", "A\n\nB\r\nC\r\n"),  # only the junction changes
            # no trailing newline, extra blank lines at the end of the user's text
            "tail-kept": (marked + "\nuser\n\n\n", "user\n\n\n"),
        }
        for name, (before, want) in cases.items():
            with self.subTest(case=name):
                (self.claude / "CLAUDE.md").write_bytes(before.encode())
                self.install("--no-codex")
                self.assertEqual(exact(self.claude / "CLAUDE.md"), want)
                self.install("--no-codex")  # repeat: nothing comes back, nothing else goes
                self.assertEqual(exact(self.claude / "CLAUDE.md"), want)
                st = run("status", "--prefix", str(self.prefix), "--claude-home", str(self.claude), "--no-codex")
                self.assertEqual(st.returncode, 0, st.stdout)
                self.assertEqual(json.loads(st.stdout)["guidance"][str(self.claude / "CLAUDE.md")], "none")

    @unittest.skipIf(sys.version_info < (3, 11), "installer needs tomllib")
    def test_marked_block_changed_by_hand_is_kept_and_reported(self):
        sys.path.insert(0, str(ROOT))
        import install as ash
        g = ash.LEGACY_GUIDANCE[0]
        marked = ash.MD_BEGIN + "\n" + g + ash.MD_END + "\n"
        cases = [
            ("# Notes\n\n" + ash.MD_BEGIN + "\n## Heroku release inspection\n\nMy own words.\n" + ash.MD_END + "\n",
             None, "marked block with changed content"),
            # 0.1.0 text plus the user's own lines inside the markers: keep all of it
            ("# Notes\n\n" + ash.MD_BEGIN + "\nmy note\n\n" + g + "\nmore\n" + ash.MD_END + "\n",
             None, "marked block with changed content"),
            # end marker deleted: keep, and report rather than call it clean
            ("A\n\n" + ash.MD_BEGIN + "\n" + g, None, "begin marker without end marker"),
            # a lone begin marker, then a real block: the real block goes, the lone marker is reported
            (ash.MD_BEGIN + "\nmine\n\n" + marked, ash.MD_BEGIN + "\nmine\n", "begin marker without end marker"),
        ]
        for text, want, reason in cases:
            with self.subTest(text=text[:40]):
                (self.claude / "CLAUDE.md").write_text(text)
                out = json.loads(self.install("--no-codex").stdout)
                self.assertEqual(exact(self.claude / "CLAUDE.md"), want or text)
                self.assertEqual(out["guidance"][str(self.claude / "CLAUDE.md")]["keptChanged"], [reason])
                st = run("status", "--prefix", str(self.prefix), "--claude-home", str(self.claude), "--no-codex")
                self.assertEqual(st.returncode, 1)

    @unittest.skipIf(sys.version_info < (3, 11), "installer needs tomllib")
    def test_upgrade_from_0_1_0_install_removes_its_guidance(self):
        # Install the real 0.1.0 release, then this version over it.
        old = self.tmp / "v0.1.0"
        old.mkdir()
        archive = subprocess.run("git -C '%s' archive v0.1.0 | tar -x -C '%s'" % (ROOT, old), shell=True,
                                 capture_output=True, text=True)
        if archive.returncode != 0 or not (old / "install.py").exists():
            self.skipTest("tag v0.1.0 not available in this checkout")
        settings = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/opt/user/notify"}]}]}}
        (self.claude / "settings.json").write_text(json.dumps(settings))
        notes = "# Notes\n\nKeep answers short.\n"
        (self.claude / "CLAUDE.md").write_text(notes)
        self.install("--no-codex", installer=old / "install.py")
        self.assertIn("## Heroku release inspection", read(self.claude / "CLAUDE.md"))

        self.install("--no-codex")
        self.assertEqual(read(self.claude / "CLAUDE.md"), notes)
        manifest = json.loads(read(self.prefix / "install.json"))
        self.assertEqual((manifest["version"], manifest["previous"]), (read(ROOT / "VERSION").strip(), "versions/0.1.0"))
        first = {f: read(self.claude / f) for f in ("settings.json", "CLAUDE.md")}
        for _ in range(2):
            self.install("--no-codex")
            self.assertEqual({f: read(self.claude / f) for f in first}, first)
        data = json.loads(first["settings.json"])
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["hooks"]["Stop"], settings["hooks"]["Stop"])
        self.assertEqual(data["hooks"]["PreToolUse"],
                         [{"matcher": "Bash", "hooks": [{"type": "command", "command": self.stable}]}])
        self.assertFalse((self.prefix / "current" / "instructions").exists())

    @unittest.skipIf(CODEX_BIN is None or sys.version_info < (3, 11), "needs the real Codex binary and Python 3.11+")
    def test_codex_install_keeps_trust_and_settings_across_homes(self):
        sys.path.insert(0, str(ROOT))
        import install as ash
        import tomllib

        binary = CODEX_BIN
        main, alt = self.tmp / ".codex", self.tmp / ".codex-failover" / "api"
        main.mkdir()
        alt.mkdir(parents=True)
        config = main / "config.toml"
        config.write_text(
            'model = "gpt-5.5"\n\n[projects."/work/app"]\ntrust_level = "trusted"\n\n'
            "# Guard; source: %s\n[[hooks.PreToolUse]]\nmatcher = \"Bash\"\n\n"
            '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "%s"\n\n'
            '[[hooks.PreToolUse]]\nmatcher = "apply_patch"\n\n'
            '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "/opt/user/my-own-guard"\n' % (LEGACY, LEGACY)
        )
        (alt / "config.toml").symlink_to(config)
        (main / "AGENTS.md").write_text("# House rules\n\nRun tests.\n\n" + ash.MD_BEGIN + "\n"
                                        + ash.LEGACY_GUIDANCE[0] + ash.MD_END + "\n")
        (alt / "AGENTS.md").symlink_to(main / "AGENTS.md")
        # Trust both existing hooks in both homes, as Codex would have recorded it.
        state = []
        for home in (main, alt):
            for h in ash.codex_hooks_list(binary, home)[0]:
                state.append('\n[hooks.state."%s"]\ntrusted_hash = "%s"\n' % (h["key"], h["currentHash"]))
        config.write_text(read(config) + "".join(state))
        before = tomllib.loads(read(config))

        homes = ["--codex-home", str(main), "--codex-home", str(alt), "--codex-bin", binary, "--no-claude"]
        self.install(*homes)
        first = read(config)
        self.install(*homes)
        self.assertEqual(read(config), first, "second install changed config.toml")
        self.assertTrue((alt / "config.toml").is_symlink())
        self.assertTrue((alt / "AGENTS.md").is_symlink())
        self.assertEqual(read(main / "AGENTS.md"), "# House rules\n\nRun tests.\n")

        after = tomllib.loads(first)
        self.assertEqual({k: v for k, v in after.items() if k != "hooks"},
                         {k: v for k, v in before.items() if k != "hooks"})
        for home in (main, alt):
            hooks = {h["command"]: h for h in ash.codex_hooks_list(binary, home)[0]}
            self.assertEqual(set(hooks), {self.stable, "/opt/user/my-own-guard"})
            self.assertEqual({h["trustStatus"] for h in hooks.values()}, {"trusted"})
        self.assertEqual(run("status", "--prefix", str(self.prefix), *homes).returncode, 0)

        self.install(*homes, command="uninstall")
        for home in (main, alt):
            hooks = ash.codex_hooks_list(binary, home)[0]
            self.assertEqual([(h["command"], h["trustStatus"]) for h in hooks], [("/opt/user/my-own-guard", "trusted")])
        self.assertNotIn(ash.TOML_BEGIN, read(config))

    @unittest.skipIf(CODEX_BIN is None or sys.version_info < (3, 11), "needs the real Codex binary and Python 3.11+")
    def test_codex_reinstall_with_fewer_homes_keeps_trust_of_earlier_homes(self):
        sys.path.insert(0, str(ROOT))
        import install as ash

        binary = CODEX_BIN
        main, alt = self.tmp / ".codex", self.tmp / ".codex-failover" / "api"
        main.mkdir()
        alt.mkdir(parents=True)
        config = main / "config.toml"
        config.write_text('model = "gpt-5.5"\n')
        (alt / "config.toml").symlink_to(config)

        self.install("--codex-home", str(main), "--codex-home", str(alt), "--codex-bin", binary, "--no-claude")
        first = read(config)
        # An ordinary reinstall naming only the main home must not drop the failover home's trust.
        self.install("--codex-home", str(main), "--codex-bin", binary, "--no-claude")
        self.assertEqual(read(config), first)
        for home in (main, alt):
            hooks = ash.codex_hooks_list(binary, home)[0]
            self.assertEqual([(h["command"], h["trustStatus"]) for h in hooks], [(self.stable, "trusted")], home)
        manifest = json.loads(read(self.prefix / "install.json"))
        self.assertEqual(manifest["codexHomes"], [str(main), str(alt)])
        status = run("status", "--prefix", str(self.prefix), "--codex-home", str(main), "--codex-bin", binary, "--no-claude")
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        self.assertIn(str(alt), json.loads(status.stdout)["codex"])

    @unittest.skipIf(CODEX_BIN is None or sys.version_info < (3, 11), "needs the real Codex binary and Python 3.11+")
    def test_codex_user_hook_appended_after_managed_block_keeps_trust(self):
        # Appending is the normal way to add a hook, so a user group can sit after
        # the managed block. Codex keys trust by group index; reinstall, upgrade and
        # uninstall must renumber it, never collide with it or orphan it.
        sys.path.insert(0, str(ROOT))
        import install as ash

        binary = CODEX_BIN
        main, alt = self.tmp / ".codex", self.tmp / ".codex-failover" / "api"
        main.mkdir()
        alt.mkdir(parents=True)
        config = main / "config.toml"
        config.write_text('model = "gpt-5.5"\n\n[[hooks.PreToolUse]]\nmatcher = "apply_patch"\n\n'
                          '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "/opt/user/my-own-guard"\n')
        (alt / "config.toml").symlink_to(config)

        def trust_untrusted():
            state = ""
            for home in (main, alt):
                for h in ash.codex_hooks_list(binary, home)[0]:
                    if h["trustStatus"] != "trusted":
                        state += '\n[hooks.state."%s"]\ntrusted_hash = "%s"\n' % (h["key"], h["currentHash"])
            config.write_text(read(config) + state)

        def seen():
            return {str(home): sorted((h["command"], h["trustStatus"]) for h in ash.codex_hooks_list(binary, home)[0])
                    for home in (main, alt)}

        def expect(*commands):
            return {str(home): sorted((c, "trusted") for c in commands) for home in (main, alt)}

        trust_untrusted()
        homes = ["--codex-home", str(main), "--codex-home", str(alt), "--codex-bin", binary, "--no-claude"]
        self.install(*homes)
        config.write_text(read(config) + '\n[[hooks.PreToolUse]]\nmatcher = "Bash"\n\n'
                          '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "/opt/user/late-guard"\n')
        trust_untrusted()
        users = ("/opt/user/my-own-guard", "/opt/user/late-guard")
        self.assertEqual(seen(), expect(self.stable, *users))

        # Reinstall of the same version (late-guard is the group after the block).
        self.install(*homes)
        self.assertEqual(seen(), expect(self.stable, *users))
        settled = read(config)
        self.install(*homes)
        self.assertEqual(read(config), settled, "repeated install changed config.toml")

        # Upgrade: a newer version from another checkout, with a user hook again after the block.
        config.write_text(read(config) + '\n[[hooks.PreToolUse]]\nmatcher = "Bash"\n\n'
                          '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "/opt/user/later-guard"\n')
        trust_untrusted()
        users += ("/opt/user/later-guard",)
        newer = self.tmp / "newer-checkout"
        shutil.copytree(ROOT, newer, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        (newer / "VERSION").write_text("99.0.0-test\n")
        self.install(*homes, installer=newer / "install.py")
        self.assertEqual(os.readlink(self.prefix / "current"), "versions/99.0.0-test")
        self.assertEqual(seen(), expect(self.stable, *users))

        # Uninstall with a user hook after the block (the upgrade moved the block last).
        self.assertTrue(read(config).rstrip().endswith(ash.TOML_END))
        config.write_text(read(config) + '\n[[hooks.PreToolUse]]\nmatcher = "Bash"\n\n'
                          '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "/opt/user/last-guard"\n')
        trust_untrusted()
        users += ("/opt/user/last-guard",)
        self.assertEqual(seen(), expect(self.stable, *users))
        self.install(*homes, command="uninstall", installer=newer / "install.py")
        self.assertNotIn(ash.TOML_BEGIN, read(config))
        self.assertEqual(seen(), expect(*users))
        self.assertTrue((alt / "config.toml").is_symlink())

    @unittest.skipIf(CODEX_BIN is None or sys.version_info < (3, 11), "needs the real Codex binary and Python 3.11+")
    def test_codex_recorded_trust_inside_managed_block_survives(self):
        # Codex's own config writer (app-server config/value/write, the writer behind
        # its trust prompt) puts a new [hooks.state."..."] table next to the existing
        # ones, which are inside the managed block. Reinstall, upgrade and uninstall
        # must keep those user entries and renumber them, removing only the guard's.
        sys.path.insert(0, str(ROOT))
        import install as ash

        binary = CODEX_BIN
        main, alt = self.tmp / ".codex", self.tmp / ".codex-failover" / "api"
        main.mkdir()
        alt.mkdir(parents=True)
        config = main / "config.toml"
        config.write_text('model = "gpt-5.5"\n\n[[hooks.PreToolUse]]\nmatcher = "apply_patch"\n\n'
                          '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "/opt/user/my-own-guard"\n')
        (alt / "config.toml").symlink_to(config)

        def codex_write(home, key_path, value):
            proc = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, cwd=str(home),
                                    env=dict(os.environ, CODEX_HOME=str(home)))
            try:
                for msg in ({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "t", "version": "1"}}},
                            {"method": "initialized"},
                            {"id": 2, "method": "config/value/write",
                             "params": {"keyPath": key_path, "value": value, "mergeStrategy": "upsert"}}):
                    proc.stdin.write(json.dumps(msg) + "\n")
                    proc.stdin.flush()
                for line in proc.stdout:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if msg.get("id") == 2:
                        self.assertNotIn("error", msg)
                        return
                self.fail("codex app-server exited before answering")
            finally:
                proc.kill()
                proc.wait()
                proc.stdin.close()
                proc.stdout.close()

        def codex_trusts_untrusted():
            for home in (main, alt):
                for h in ash.codex_hooks_list(binary, home)[0]:
                    if h["trustStatus"] != "trusted":
                        codex_write(home, "hooks.state.%s.trusted_hash" % json.dumps(h["key"]), h["currentHash"])

        def add_hook(command, above_block=False):
            group = ('\n[[hooks.PreToolUse]]\nmatcher = "Bash"\n\n'
                     '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "%s"\n' % command)
            text = read(config)
            if above_block:
                b = text.index(ash.TOML_BEGIN)
                text = text[:b] + group.lstrip("\n") + "\n" + text[b:]
            else:
                text += group
            config.write_text(text)

        def block_text():
            text = read(config)
            return text[text.index(ash.TOML_BEGIN):text.index(ash.TOML_END)]

        def seen():
            return {str(home): sorted((h["command"], h["trustStatus"]) for h in ash.codex_hooks_list(binary, home)[0])
                    for home in (main, alt)}

        def expect(*commands):
            return {str(home): sorted((c, "trusted") for c in commands) for home in (main, alt)}

        codex_trusts_untrusted()
        homes = ["--codex-home", str(main), "--codex-home", str(alt), "--codex-bin", binary, "--no-claude"]
        self.install(*homes)
        users = ("/opt/user/my-own-guard",)
        self.assertEqual(seen(), expect(self.stable, *users))

        # Reinstall of the same version: one user hook after the block, one inserted above it.
        add_hook("/opt/user/late-guard")
        add_hook("/opt/user/early-guard", above_block=True)
        codex_trusts_untrusted()
        users += ("/opt/user/late-guard", "/opt/user/early-guard")
        self.assertIn("pre_tool_use:3:0", block_text(), "Codex did not write the user's trust inside the block")
        self.assertTrue((alt / "config.toml").is_symlink())
        self.install(*homes)
        self.assertEqual(seen(), expect(self.stable, *users))
        settled = read(config)
        self.install(*homes)
        self.assertEqual(read(config), settled, "repeated install changed config.toml")

        # Upgrade from another checkout.
        add_hook("/opt/user/later-guard")
        codex_trusts_untrusted()
        users += ("/opt/user/later-guard",)
        self.assertIn("pre_tool_use:4:0", block_text())
        newer = self.tmp / "newer-checkout"
        shutil.copytree(ROOT, newer, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        (newer / "VERSION").write_text("99.0.0-test\n")
        self.install(*homes, installer=newer / "install.py")
        self.assertEqual(os.readlink(self.prefix / "current"), "versions/99.0.0-test")
        self.assertEqual(seen(), expect(self.stable, *users))

        # Uninstall.
        add_hook("/opt/user/last-guard")
        codex_trusts_untrusted()
        users += ("/opt/user/last-guard",)
        self.assertIn("pre_tool_use:5:0", block_text())
        self.assertEqual(seen(), expect(self.stable, *users))
        self.install(*homes, command="uninstall", installer=newer / "install.py")
        self.assertNotIn(ash.TOML_BEGIN, read(config))
        self.assertEqual(seen(), expect(*users))
        self.assertTrue((alt / "config.toml").is_symlink())

    @unittest.skipIf(sys.version_info < (3, 11), "installer needs tomllib")
    def test_failed_reinstall_of_same_version_restores_previous_installation(self):
        sys.path.insert(0, str(ROOT))
        import install as ash
        settings = {"model": "opus"}
        (self.claude / "settings.json").write_text(json.dumps(settings))
        self.install("--no-codex")
        # 0.1.0 guidance in both files: the failed install must put it back too.
        guidance = "# Notes\n\n" + ash.MD_BEGIN + "\n" + ash.LEGACY_GUIDANCE[0] + ash.MD_END + "\n"
        (self.claude / "CLAUDE.md").write_text(guidance)
        version_dir = self.prefix / "versions" / read(ROOT / "VERSION").strip()
        (version_dir / "MARKER").write_text("contents of the earlier install\n")

        def snapshot():
            files = {str(f.relative_to(self.prefix)): f.read_bytes() for f in sorted(self.prefix.rglob("*"))
                     if f.is_file() and "backups" not in f.parts}
            dirs = sorted(d.name for d in (self.prefix / "versions").iterdir())
            return files, dirs, os.readlink(self.prefix / "current"), read(self.claude / "settings.json")

        before = snapshot()
        # A Codex that never trusts anything makes the post-write verification fail.
        codex_home = self.tmp / ".codex"
        codex_home.mkdir()
        (codex_home / "config.toml").write_text('model = "gpt-5.5"\n')
        (codex_home / "AGENTS.md").write_text(guidance)
        fake = self.tmp / "untrusting-codex"
        fake.write_text("#!%s\n%s" % (sys.executable, UNTRUSTING_CODEX))
        fake.chmod(0o755)
        proc = run("install", "--prefix", str(self.prefix), "--claude-home", str(self.claude),
                   "--codex-home", str(codex_home), "--codex-bin", str(fake))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("verification failed", proc.stderr)
        self.assertEqual(snapshot(), before)
        self.assertEqual(read(codex_home / "config.toml"), 'model = "gpt-5.5"\n')
        self.assertEqual(read(version_dir / "MARKER"), "contents of the earlier install\n")
        self.assertEqual(exact(self.claude / "CLAUDE.md"), guidance)
        self.assertEqual(exact(codex_home / "AGENTS.md"), guidance)


# Stand-in for `codex app-server` that lists the hooks in $CODEX_HOME/config.toml
# and reports every one of them untrusted.
UNTRUSTING_CODEX = r"""
import json, os, sys, tomllib
home = os.environ["CODEX_HOME"]
source = os.path.join(os.path.realpath(home), "config.toml")
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("id") == 1:
        print(json.dumps({"id": 1, "result": {}}), flush=True)
    elif msg.get("id") == 2:
        with open(os.path.join(home, "config.toml"), "rb") as f:
            groups = tomllib.load(f).get("hooks", {}).get("PreToolUse", [])
        hooks = [{"source": "user", "command": h["command"], "currentHash": "sha256:fake", "key": "%s:pre_tool_use:%d:%d" % (source, i, j),
                  "trustStatus": "untrusted", "sourcePath": source}
                 for i, g in enumerate(groups) for j, h in enumerate(g.get("hooks", []))]
        print(json.dumps({"id": 2, "result": {"data": [{"hooks": hooks, "errors": []}]}}), flush=True)
"""


if __name__ == "__main__":
    unittest.main()
