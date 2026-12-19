#!/usr/bin/env python3
"""SubagentStart hook: give every subagent the devstack rules.

Subagents start with a fresh context, so rules loaded in the main session don't reach them.
Claude Code takes SubagentStart context as JSON (hookSpecificOutput.additionalContext).
A missing rules file adds nothing rather than breaking every subagent.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

RULES = Path(__file__).resolve().parent.parent / "rules" / "RULES.md"
PREFIX = (
    "You are a subagent. Follow the devstack rules below. Where a rule says to ask the user or "
    "stop for approval, stop and report back to the agent that spawned you instead.\n\n"
)


def context(rules: Path = RULES) -> dict[str, Any] | None:
    try:
        text = rules.read_text()
    except OSError:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "SubagentStart",
            "additionalContext": PREFIX + text,
        }
    }


def main() -> int:
    out = context()
    if out is None:
        print(f"devstack: no rules at {RULES}", file=sys.stderr)
    else:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
