#!/usr/bin/env python3
"""Pick which plugins the evals workflow runs, and how. Prints GitHub step outputs.

Cost: the workflow caps each plugin at $0.60 per agent run (cases x runs x arms).

  pull_request   plugins with an evals/ folder that the PR changes (a change under the
                 root evals/fixtures/ selects every plugin whose cases load from it);
                 one run per case, plugin arm only: a cheap smoke test
  schedule       one plugin per week, rotating; with and without the plugin, to see
                 whether it still beats the plain model
  dispatch       the plugin named in the input (or this week's), with the chosen ablation
"""
import datetime
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVALED = sorted(p.parent.name for p in ROOT.glob("plugins/*/evals") if any(p.glob("*/case.yaml")))
USES_SHARED = {p for p in EVALED if "evals/fixtures/" in "".join(f.read_text() for f in (ROOT / "plugins" / p / "evals").rglob("*.sh"))}


def changed_plugins(base):
    files = subprocess.run(["git", "diff", "--name-only", f"origin/{base}...HEAD"],
                           capture_output=True, text=True, check=True, cwd=ROOT).stdout.split()
    picked = {f.split("/")[1] for f in files if f.startswith("plugins/") and f.count("/") >= 2}
    if any(f.startswith("evals/") for f in files):
        picked |= USES_SHARED
    return sorted(picked & set(EVALED))


def this_weeks():
    week = datetime.date.today().isocalendar()[1]
    return EVALED[week % len(EVALED)] if EVALED else None


event = os.environ.get("EVENT", "")
if event == "pull_request":
    plugins, ablation, runs = changed_plugins(os.environ.get("BASE", "main")), "none", 1
elif event == "workflow_dispatch":
    name = os.environ.get("INPUT_PLUGIN") or this_weeks()
    plugins, ablation, runs = [name] if name in EVALED else [], os.environ.get("INPUT_ABLATION") or "with-without", 1
else:
    plugins, ablation, runs = [this_weeks()] if EVALED else [], "with-without", 1

print(f"plugins={json.dumps(plugins)}")
print(f"ablation={ablation}")
print(f"runs={runs}")
