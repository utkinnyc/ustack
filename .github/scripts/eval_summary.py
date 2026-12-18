#!/usr/bin/env python3
"""Turn a `claude plugin eval --json` result into a Markdown table for the job summary.

  eval_summary.py <plugin> <results.json>
"""
import json
import sys

plugin, path = sys.argv[1], sys.argv[2]
try:
    r = json.load(open(path))
except (OSError, ValueError) as e:
    print(f"### {plugin}: no results ({e})")
    sys.exit(0)

agg = r.get("aggregates", {})
cases = r.get("cases", [])
full = sum(1 for c in cases if c.get("aggregates", {}).get("score", 0) >= 1)
head = f"### {plugin}: {full}/{len(cases)} cases fully passed"
head += f", score {agg.get('overallScore', 0):.2f}"
if "meanDelta" in agg:
    head += f", {agg['meanDelta']:+.2f} vs without the plugin"
head += f" · ${r.get('costUsd', 0):.2f} · {r.get('durationSeconds', 0) // 60} min"
if r.get("partial"):
    head += " · **partial (cost ceiling or credential)**"
print(head + "\n")
print("| Case | Score | Δ vs without | Failed graders | Cost |\n|---|---|---|---|---|")
for c in r.get("cases", []):
    a = c.get("aggregates", {})
    runs = c.get("arms", {}).get("with", [])
    failed = sorted({g["name"] for run in runs for g in run.get("graders", []) if g.get("scored", True) and not g.get("passed")})
    cost = sum((run.get("costUsd") or 0) + (run.get("judgeCostUsd") or 0) for arm in c.get("arms", {}).values() for run in arm)
    delta = f"{a['delta']:+.2f}" if "delta" in a else "-"
    print(f"| {c.get('name')} | {a.get('score', 0):.2f} | {delta} | {', '.join(failed) or '-'} | ${cost:.2f} |")
