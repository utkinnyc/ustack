"""The SubagentStart hook: what Claude Code receives, and that it never breaks a subagent."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import subagent_rules

HOOKS = Path(subagent_rules.__file__).resolve().parent


class HookTest(unittest.TestCase):
    def test_hook_output_carries_the_rules(self) -> None:
        r = subprocess.run(
            [sys.executable, str(HOOKS / "subagent_rules.py")],
            input='{"hook_event_name": "SubagentStart"}',
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SubagentStart")
        self.assertTrue(out["additionalContext"].startswith("You are a subagent."))
        self.assertIn(subagent_rules.RULES.read_text(), out["additionalContext"])

    def test_missing_rules_add_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(subagent_rules.context(Path(tmp) / "RULES.md"))

    def test_hooks_json_runs_this_script(self) -> None:
        config = json.loads((HOOKS / "hooks.json").read_text())
        [entry] = config["hooks"]["SubagentStart"]
        [hook] = entry["hooks"]
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/subagent_rules.py", hook["command"])
        self.assertTrue((HOOKS / "subagent_rules.py").is_file())


if __name__ == "__main__":
    unittest.main()
