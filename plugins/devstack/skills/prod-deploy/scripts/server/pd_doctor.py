#!/usr/bin/env python3
"""Read-only report on this server and its prod-deploy apps. Changes nothing.

Usage: pd-doctor [--json] [APP ...]     state of the box and each app, plus a list of problems
       pd-doctor keys APP [--json]      which settings are filled in (never their values)
Runs without sudo; with sudo it can also see deploy.env.
Exit codes: 0 no problems, 1 problems found.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

PREFIX = Path(os.environ.get("PD_PREFIX", "/"))
APP_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
LITESTREAM_KEYS = (
    "LITESTREAM_BUCKET",
    "LITESTREAM_ENDPOINT",
    "LITESTREAM_ACCESS_KEY_ID",
    "LITESTREAM_SECRET_ACCESS_KEY",
)
DISK_WARN_PCT = 85


def under_prefix(path: str) -> Path:
    return PREFIX / path.lstrip("/")


def read_kv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text().splitlines():
        m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line.strip())
        if m:
            env[m[1]] = m[2].strip().strip("\"'")
    return env


def unit_state(unit: str) -> str:
    try:
        res = subprocess.run(
            ["systemctl", "is-active", unit], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return "unknown"
    return res.stdout.strip() or "unknown"


def apps_on_box() -> list[str]:
    conf_dir = under_prefix("/etc/prod-deploy")
    if not conf_dir.is_dir():
        return []
    return sorted(p.stem for p in conf_dir.glob("*.conf") if APP_NAME.fullmatch(p.stem))


def required_keys(conf: dict[str, str]) -> list[str]:
    wanted = conf.get("REQUIRED_KEYS", "").split()
    if conf.get("BACKUP") == "litestream":
        wanted += [k for k in LITESTREAM_KEYS if k not in wanted]
    return [*wanted, "GITHUB_TOKEN"]


def key_states(app: str, conf: dict[str, str]) -> dict[str, str]:
    """Every key in the app's env files: set / empty / unknown (needs sudo). Never the values."""
    root = under_prefix(f"/srv/{app}")
    required = required_keys(conf)
    states: dict[str, str] = {}
    for path in (root / f"{app}.env", root / "deploy.env"):
        expected = ["GITHUB_TOKEN"] if path.name == "deploy.env" else required[:-1]
        try:
            values = read_kv(path)
        except PermissionError:
            states.update({k: "unknown" for k in expected})
            continue
        except FileNotFoundError:
            values = {}
        for k in sorted(set(values) | set(expected)):
            states[k] = "set" if values.get(k) else "empty"
    return states


def missing_required(conf: dict[str, str], states: dict[str, str]) -> list[str]:
    return [k for k in required_keys(conf) if states.get(k) == "empty"]


def tail(path: Path, n: int) -> list[str]:
    try:
        return path.read_text().splitlines()[-n:]
    except (FileNotFoundError, PermissionError):
        return []


def app_report(app: str) -> dict[str, Any]:
    conf_path = under_prefix(f"/etc/prod-deploy/{app}.conf")
    if not conf_path.exists():
        return {"name": app, "problems": [f"{app}: no {conf_path}; not set up with pd-setup"]}
    conf = read_kv(conf_path)
    root = under_prefix(f"/srv/{app}")
    current = root / "current"
    kind = conf.get("KIND", "binary")
    report: dict[str, Any] = {
        "name": app,
        "kind": kind,
        "domain": conf.get("DOMAIN", ""),
        "health_path": conf.get("HEALTH_PATH", "/health"),
        "current": Path(os.readlink(current)).name if current.is_symlink() else None,
        "timer": unit_state(f"pd-deploy@{app}.timer"),
        "last_deploy_run": unit_state(f"pd-deploy@{app}.service"),
        "history": tail(root / "deploy-history.log", 5),
        "bad_releases": tail(root / "bad-releases", 5),
        "keys": key_states(app, conf),
    }
    if kind == "binary":
        report["service"] = unit_state(app)
    if conf.get("BACKUP") == "litestream":
        report["backup"] = unit_state(f"litestream@{app}")

    problems = []
    if report["current"] is None:
        problems.append(f"{app}: nothing deployed yet")
    if report.get("service") not in (None, "active"):
        problems.append(f"{app}: service is {report['service']}")
    if report["timer"] != "active":
        problems.append(f"{app}: deploy timer is {report['timer']} (no automatic deploys)")
    if report.get("backup") not in (None, "active"):
        problems.append(f"{app}: backups (litestream@{app}) are {report['backup']}")
    if report["history"] and " ERROR " in f" {report['history'][-1]} ":
        problems.append(f"{app}: last deploy failed: {report['history'][-1]}")
    empty = missing_required(conf, report["keys"])
    if empty:
        problems.append(f"{app}: settings not filled in: {', '.join(empty)}")
    report["problems"] = problems
    return report


def box_report() -> dict[str, Any]:
    usage = shutil.disk_usage(PREFIX)
    disk_pct = round(100 * usage.used / usage.total)
    report: dict[str, Any] = {
        "host": socket.gethostname(),
        "disk_used_pct": disk_pct,
        "disk_free_gb": round(usage.free / 1e9, 1),
        "services": {u: unit_state(u) for u in ("caddy", "fail2ban", "ssh")},
    }
    meminfo = under_prefix("/proc/meminfo")
    if meminfo.exists():
        mem = {
            k: int(v.split()[0])
            for k, v in (line.split(":", 1) for line in meminfo.read_text().splitlines())
        }
        report["memory_available_mb"] = mem.get("MemAvailable", 0) // 1024
    if shutil.which("alloy") or under_prefix("/etc/alloy").is_dir():
        report["services"]["alloy"] = unit_state("alloy")
    problems = []
    if disk_pct >= DISK_WARN_PCT:
        problems.append(f"disk {disk_pct}% full")
    for unit, state in report["services"].items():
        if state != "active":
            problems.append(f"{unit} is {state}")
    report["problems"] = problems
    return report


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "keys":
        p = argparse.ArgumentParser(prog="pd-doctor keys", allow_abbrev=False)
        p.add_argument("app")
        p.add_argument("--json", action="store_true")
        a = p.parse_args(args[1:])
        if not APP_NAME.fullmatch(a.app):
            print(f"bad app name {a.app!r}", file=sys.stderr)
            return 1
        conf_path = under_prefix(f"/etc/prod-deploy/{a.app}.conf")
        if not conf_path.exists():
            print(f"no {conf_path}", file=sys.stderr)
            return 1
        conf = read_kv(conf_path)
        states = key_states(a.app, conf)
        if a.json:
            print(json.dumps(states, indent=2))
        else:
            for k, v in states.items():
                print(f"{k:32} {v}")
        return 1 if missing_required(conf, states) else 0

    p = argparse.ArgumentParser(
        prog="pd-doctor", description=__doc__.splitlines()[0], allow_abbrev=False
    )
    p.add_argument("apps", nargs="*")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(args)
    bad = [x for x in a.apps if not APP_NAME.fullmatch(x)]
    if bad:
        print(f"bad app name(s): {bad}", file=sys.stderr)
        return 1
    report = box_report()
    report["apps"] = [app_report(x) for x in (a.apps or apps_on_box())]
    problems = report["problems"] + [p for x in report["apps"] for p in x["problems"]]
    report["all_problems"] = problems
    if a.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['host']}: disk {report['disk_used_pct']}% used")
        for unit, state in report["services"].items():
            print(f"  {unit:10} {state}")
        for x in report["apps"]:
            print(f"{x['name']} ({x.get('kind', '?')}, {x.get('domain') or 'no domain'})")
            print(f"  current  {x.get('current') or 'none'}")
            for k in ("service", "timer", "backup"):
                if k in x:
                    print(f"  {k:8} {x[k]}")
            for line in x.get("history", [])[-3:]:
                print(f"  | {line}")
        print("problems: " + ("none" if not problems else ""))
        for prob in problems:
            print(f"  - {prob}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
