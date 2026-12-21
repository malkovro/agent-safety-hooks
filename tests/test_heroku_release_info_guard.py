"""`hooks/heroku-release-info-guard` refuses `heroku releases:info` forms that print config vars.

Safety requirement: in heroku CLI 11.x `releases:info` without --json (the default
text form and -s/--shell) fetches and prints every release config var (secrets)
into the worker's tool output; --json returns before that request. The guard is
the PreToolUse hook for both Claude Code and Codex, so the test drives the real
script through its hook protocol (JSON on stdin, deny JSON on stdout) and never
runs heroku.
"""
import json
import os
import subprocess
import sys
import unittest

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "heroku-release-info-guard")

DENY = [
    "heroku releases:info v12 --app example-app",
    "heroku releases:info v12 -a example-app",
    "heroku releases:info -a x",
    "heroku releases:info --app=x v12",
    "heroku releases:info -ax v12",
    "heroku releases:info v12 -s -a x",
    "heroku releases:info v12 --shell --app x",
    "heroku releases:info v12 -sa x",
    "heroku releases:info v12 -r production",
    "HEROKU_APP=x heroku releases:info v12",
    "nocorrect heroku releases:info v12 -a x",
    "/opt/homebrew/bin/heroku releases:info v12 -a x",
    '"$HEROKU_BIN" releases:info v12 -a x',
    "heroku releases:info v12 -a x -- --json",
    "heroku releases:info v12 -a x | grep -v DATABASE_URL",
    "heroku releases:info v12 -a x | sed '/Config vars/,$d'",
    "cd /tmp && heroku releases:info v12 -a x",
    "heroku releases -a x; heroku releases:info v12 -a x",
    "heroku releases:info v12 -a x --json && heroku releases:info v11 -a x",
    "true\nheroku releases:info v12 -a x",
    "bash -lc 'heroku releases:info v12 -a x'",
    'echo "$(heroku releases:info v12 -a x)"',
    "(heroku releases:info v12 -a x) 2>&1",
    "# list it\nheroku releases:info v12 -a x",
    "echo '#x'; heroku releases:info v12 -a x",
]

ALLOW = [
    "heroku releases:info v12 --app example-app --json | jq '{id, version, status, created_at, updated_at}'",
    "heroku releases:info v12 -a x --json",
    "heroku releases:info --json -a x",
    "heroku releases:info v12 --json --shell -a x",
    "heroku releases:info v12 -a x --json=true",
    "heroku releases:info --help",
    "heroku releases -a x",
    "heroku releases -a x --json | jq '.[0]'",
    "heroku config:get DATABASE_URL -a x",
    "heroku ps -a x",
    "heroku logs --tail -a x",
    "heroku apps:info -a x",
    "git log --grep 'releases:info'",
    "ls -la",
    "cat >> notes <<'EOF'\n# heroku releases:info guard\nEOF",
]


def run_guard(command, tool_name="Bash"):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool_name, "tool_input": {"command": command}}
    proc = subprocess.run([sys.executable, GUARD], input=json.dumps(payload), capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)["hookSpecificOutput"] if proc.stdout.strip() else None


class HerokuReleaseInfoGuardTest(unittest.TestCase):
    def test_denies_forms_that_print_config_vars(self):
        for command in DENY:
            with self.subTest(command=command):
                out = run_guard(command)
                assert out is not None, "expected deny"
                self.assertEqual(out["permissionDecision"], "deny")
                self.assertEqual(out["hookEventName"], "PreToolUse")

    def test_allows_json_form_and_other_commands(self):
        for command in ALLOW:
            with self.subTest(command=command):
                self.assertIsNone(run_guard(command))

    def test_reason_offers_safe_command_with_parsed_release_and_app(self):
        out = run_guard("heroku releases:info v12 -s --app example-app")
        assert out is not None
        self.assertIn(
            "heroku releases:info v12 --app example-app --json | jq '{id, version, status, created_at, updated_at}'",
            out["permissionDecisionReason"],
        )


if __name__ == "__main__":
    unittest.main()
