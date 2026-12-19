#!/usr/bin/env python3
"""prod-deploy: run fixed, tested commands against your VPS from this Mac.

Read-only (safe to allow for an agent):
  status | doctor [APP] | logs APP | check APP | env keys APP | dns APP | config
Changes something (refused without --yes):
  deploy APP | rollback APP | restart APP | setup server | setup app [KIT] | env set APP KEY
Local only (writes ./deploy and the release workflow in the current repo):
  new-app NAME --domain D --repo OWNER/REPO

First use on a Mac (Python 3.9+, nothing to install):
  1. A Host in ~/.ssh/config (HostName, User, IdentityFile); `ssh <host> true` must work
     without a prompt.
  2. PD_SSH=<host> in ~/.config/prod-deploy/config, or exported. Optional: PD_SERVER_IP, if
     DNS checks should compare against another address. The environment wins over the file;
     `prod-deploy config` shows where each value came from.
  3. Optional: ln -s <this file> ~/.local/bin/prod-deploy
  4. Optional, private notes about the server for the agent: ~/.config/prod-deploy/vps.md
Changing verbs use `sudo -n` on the server; without passwordless sudo they exit 2 and print
the `ssh -t ... sudo ...` command to run yourself.

Auto mode, in ~/.claude/settings.json (or a project's .claude/settings.json):
  "allow": status, doctor, logs, check, dns, env keys, config  e.g. "Bash(prod-deploy status:*)"
  "ask":   deploy, rollback, restart, setup  (move deploy to allow to ship merges unprompted)
  "deny":  "Bash(prod-deploy env set:*)"  (secrets are typed by a person, in their terminal)

Exit codes: 0 ok, 1 failed, 2 needs you, 3 refused (pass --yes).
Every run is logged to ~/.local/state/prod-deploy/log (time, verb, arguments, exit, seconds).
On the server: /srv/<app>/deploy-history.log, the journal, /var/log/prod-deploy-setup.log.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shlex
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import warnings
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OK, FAILED, NEEDS_YOU, REFUSED = 0, 1, 2, 3
HERE = Path(__file__).resolve().parent
APP_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
SBIN = "/usr/local/sbin"
# The server's tools and each app's deploy/ are copied from this Mac into the login user's home,
# not cloned there: the server can't read a private repo without a token, and a clone keeps the
# token in git config.
KIT = "prod-deploy-kit"
VERBS = (
    "status",
    "doctor",
    "logs",
    "check",
    "dns",
    "config",
    "env",
    "deploy",
    "rollback",
    "restart",
    "setup",
    "new-app",
)
CERT_WARN_DAYS = 14


class Fail(Exception):
    """A clean, expected failure: message for the user, and an exit code."""

    def __init__(self, message: str, code: int = FAILED) -> None:
        super().__init__(message)
        self.code = code


# --- config and logging ---------------------------------------------------------------


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "prod-deploy" / "config"


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "prod-deploy"


def read_kv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line.strip())
            if m:
                values[m[1]] = m[2].strip().strip("\"'")
    return values


def setting(key: str) -> tuple[str, str]:
    """(value, where it came from)."""
    if os.environ.get(key):
        return os.environ[key], "environment"
    file_value = read_kv(config_path()).get(key, "")
    if file_value:
        return file_value, str(config_path())
    return "", "not set"


def ssh_alias() -> str:
    alias, _ = setting("PD_SSH")
    if not alias:
        raise Fail(
            f"PD_SSH is not set. Add a Host to ~/.ssh/config, then put PD_SSH=<that host> "
            f"in {config_path()} (or export it).",
            NEEDS_YOU,
        )
    if not re.fullmatch(r"[A-Za-z0-9._@-]+", alias):
        raise Fail(f"PD_SSH={alias!r} doesn't look like an ssh host alias")
    return alias


def log_run(argv: list[str], code: int, seconds: float) -> None:
    """argv is logged only after it parsed: a mistyped command may hold a pasted secret."""
    try:
        path = state_dir() / "log"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = {
            "ts": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}",
            "argv": argv,
            "exit": code,
            "seconds": round(seconds, 1),
        }
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass  # logging must never break a run


def unparsed(argv: list[str]) -> list[str]:
    verb = argv[0] if argv and argv[0] in VERBS else "?"
    return [verb, "<unparsed>"]


# --- the server, over ssh ---------------------------------------------------------------


def check_app(name: str) -> str:
    if not APP_NAME.fullmatch(name):
        raise Fail(f"bad app name {name!r}: lowercase letters, digits and '-' only")
    return name


def remote(
    command: str, *, capture: bool = False, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Runs one fixed command on the server. Never interactive (BatchMode)."""
    alias = ssh_alias()
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias, command]
    res = subprocess.run(
        cmd,
        # Without input, /dev/null: ssh must never read (and swallow) the caller's stdin.
        **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}),
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    err = res.stderr or ""
    if not capture and err:
        sys.stderr.write(err)
    if res.returncode == 255:
        raise Fail(f"can't reach {alias} over ssh: {err.strip() or 'connection failed'}")
    if "sudo: a password is required" in err or "sudo: a terminal is required" in err:
        raise Fail(
            "sudo on the server needs a password. Run it yourself in a terminal:\n"
            f"  ssh -t {alias} {command.replace('sudo -n ', 'sudo ')}",
            NEEDS_YOU,
        )
    if res.returncode == 127:
        raise Fail(
            f"a prod-deploy tool is missing on {alias}; run: prod-deploy setup server --yes",
            NEEDS_YOU,
        )
    return res


def q(*parts: str) -> str:
    return " ".join(shlex.quote(p) for p in parts)


def refuse(what: str, command: str) -> int:
    print(f"refused: {what} changes the server. It would run on {setting('PD_SSH')[0] or '?'}:")
    print(f"  {command}")
    print("Pass --yes to run it.")
    return REFUSED


# --- read-only verbs ----------------------------------------------------------------------


DOCTOR = (
    f"if sudo -n true 2>/dev/null; then sudo -n {SBIN}/pd-doctor --json {{apps}}; "
    f"else {SBIN}/pd-doctor --json {{apps}}; fi"
)


def doctor_report(apps: list[str]) -> dict[str, Any]:
    res = remote(DOCTOR.format(apps=q(*apps)), capture=True)
    try:
        report: dict[str, Any] = json.loads(res.stdout)
    except json.JSONDecodeError:
        raise Fail(f"pd-doctor gave no report: {res.stderr.strip() or res.stdout[:200]}") from None
    return report


def cmd_status(args: argparse.Namespace) -> int:
    report = doctor_report([])
    if args.json:
        summary = [
            {
                k: a.get(k)
                for k in ("name", "kind", "domain", "current", "service", "timer", "backup")
            }
            for a in report["apps"]
        ]
        print(json.dumps({"host": report["host"], "apps": summary}, indent=2))
        return OK
    print(f"{report['host']}: disk {report['disk_used_pct']}% used")
    for a in report["apps"]:
        state, current = a.get("service", "static"), a.get("current") or "not deployed"
        print(f"  {a['name']:16} {current:28} {state:9} {a.get('domain', '')}")
    return OK


def cmd_doctor(args: argparse.Namespace) -> int:
    report = doctor_report([check_app(args.app)] if args.app else [])
    problems = report.get("all_problems", [])
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"{report['host']}: disk {report['disk_used_pct']}% used, "
            f"{report.get('memory_available_mb', '?')} MB memory free"
        )
        for unit, state in report["services"].items():
            print(f"  {unit:10} {state}")
        for a in report["apps"]:
            print(f"{a['name']}: {a.get('current') or 'not deployed'}")
            for line in a.get("history", [])[-3:]:
                print(f"  | {line}")
        print("problems: " + ("none" if not problems else ""))
        for p in problems:
            print(f"  - {p}")
    return FAILED if problems else OK


def cmd_logs(args: argparse.Namespace) -> int:
    app = check_app(args.app)
    unit = {
        "app": app,
        "deploy": f"pd-deploy@{app}",
        "backup": f"litestream@{app}",
        "caddy": "caddy",
    }[args.unit]
    if not 1 <= args.lines <= 5000:
        raise Fail("-n must be between 1 and 5000")
    parts = ["journalctl", "-u", unit, "-n", str(args.lines), "--no-pager", "-o", "short-iso"]
    if args.since:
        if not re.fullmatch(r"[0-9A-Za-z: -]{1,32}", args.since):
            raise Fail("--since: use e.g. '1 hour ago' or '2026-01-31 10:00'")
        parts += ["--since", args.since]
    res = remote(q(*parts), capture=args.json)
    if args.json:
        print(json.dumps({"unit": unit, "lines": res.stdout.splitlines()}, indent=2))
    return OK if res.returncode == 0 else FAILED


def cmd_env_keys(args: argparse.Namespace) -> int:
    app = check_app(args.app)
    cmd = (
        f"if sudo -n true 2>/dev/null; then sudo -n {SBIN}/pd-doctor keys {q(app)} --json; "
        f"else {SBIN}/pd-doctor keys {q(app)} --json; fi"
    )
    res = remote(cmd, capture=True)
    try:
        states: dict[str, str] = json.loads(res.stdout)
    except json.JSONDecodeError:
        raise Fail(res.stderr.strip() or "no answer from pd-doctor") from None
    if args.json:
        print(json.dumps(states, indent=2))
    else:
        for key, state in states.items():
            print(f"{key:32} {state}")
    return OK if res.returncode == 0 else NEEDS_YOU


# --- check (from this Mac, like a visitor) --------------------------------------------------


def resolve(host: str) -> list[str]:
    try:
        return sorted({str(ai[4][0]) for ai in socket.getaddrinfo(host, 443, socket.AF_INET)})
    except socket.gaierror:
        return []


def server_ip() -> str:
    ip, _ = setting("PD_SERVER_IP")
    if ip:
        return ip
    res = subprocess.run(["ssh", "-G", ssh_alias()], capture_output=True, text=True, check=False)
    m = re.search(r"^hostname (\S+)$", res.stdout, re.M)
    if not m:
        raise Fail("can't find the server's address; set PD_SERVER_IP", NEEDS_YOU)
    ips = resolve(m[1])
    if not ips:
        raise Fail(f"can't resolve {m[1]}; set PD_SERVER_IP", NEEDS_YOU)
    return ips[0]


def https_get(url: str) -> tuple[int, dict[str, str]]:
    """(status, lower-cased headers); status 0 if unreachable."""
    req = urllib.request.Request(url, headers={"User-Agent": "prod-deploy-check"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}
    except (OSError, ssl.SSLError):
        return 0, {}


def cert_days_left(host: str) -> int | None:
    ctx = ssl.create_default_context()
    try:
        # Nested on purpose: one parenthesized `with` needs Python 3.10.
        with socket.create_connection((host, 443), timeout=10) as sock:  # noqa: SIM117
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
    except (OSError, ssl.SSLError):
        return None
    not_after = cert.get("notAfter") if cert else None
    if not isinstance(not_after, str):
        return None
    expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), timezone.utc)
    return (expires - datetime.now(timezone.utc)).days


@dataclass
class Result:
    check: str
    ok: bool
    detail: str


def app_conf(app: str) -> dict[str, str]:
    """The local ./deploy/app.conf if it is this app's, else the server's copy."""
    local = read_kv(Path("deploy/app.conf"))
    if local.get("APP") == app:
        return local
    res = remote(q("cat", f"/etc/prod-deploy/{app}.conf"), capture=True)
    if res.returncode != 0:
        raise Fail(f"no config for {app}: not in ./deploy/app.conf, not on the server")
    return read_kv_text(res.stdout)


def read_kv_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line.strip())
        if m:
            values[m[1]] = m[2].strip().strip("\"'")
    return values


def dns_result(domain: str, ip: str) -> Result:
    ips = resolve(domain)
    if not ips:
        return Result(
            "dns", False, f"{domain} doesn't resolve yet; add the A record (prod-deploy dns)"
        )
    if ip in ips:
        return Result("dns", True, f"{domain} -> {ip}")
    return Result("dns", False, f"{domain} -> {', '.join(ips)}, not {ip}")


def run_checks(
    app: str, conf: dict[str, str], wait_dns_min: int, others: list[str]
) -> list[Result]:
    domain = conf.get("DOMAIN", "")
    if not domain:
        raise Fail(f"no DOMAIN in {app}'s app.conf")
    ip = server_ip()
    dns = dns_result(domain, ip)
    deadline = time.time() + wait_dns_min * 60
    while not dns.ok and time.time() < deadline:
        time.sleep(15)
        dns = dns_result(domain, ip)

    results = []
    health = conf.get("HEALTH_PATH", "/health") if conf.get("KIND", "binary") == "binary" else "/"
    status, headers = https_get(f"https://{domain}{health}")
    proxied = "cf-ray" in headers
    if not dns.ok and proxied and resolve(domain):
        dns = Result("dns", True, f"{domain} is proxied by Cloudflare (orange cloud)")
    results.append(dns)

    days = cert_days_left(domain)
    if days is None:
        results.append(Result("https", False, f"no valid certificate on https://{domain} yet"))
    else:
        results.append(
            Result("https", days >= CERT_WARN_DAYS, f"certificate valid for {days} more days")
        )
    results.append(
        Result(
            "health", status == 200, f"GET https://{domain}{health} -> {status or 'unreachable'}"
        )
    )
    if conf.get("CHECK_401"):
        path = conf["CHECK_401"]
        code, _ = https_get(f"https://{domain}{path}")
        results.append(
            Result("auth", code == 401, f"GET {path} without a token -> {code} (want 401)")
        )
    for other in others:
        code, _ = https_get(f"https://{other}/")
        results.append(
            Result(f"other:{other}", 0 < code < 500, f"https://{other}/ -> {code or 'unreachable'}")
        )
    return results


def other_domains(mine: str) -> list[str]:
    """Other sites on the same Caddy, so a change to one can't silently break another."""
    try:
        res = remote("cat /etc/prod-deploy/*.conf 2>/dev/null; true", capture=True)
    except Fail:
        return []
    lines = res.stdout.splitlines()
    domains = [ln.split("=", 1)[1].strip() for ln in lines if ln.startswith("DOMAIN=")]
    return [d for d in domains if d and d != mine]


def cmd_check(args: argparse.Namespace) -> int:
    app = check_app(args.app)
    conf = app_conf(app)
    others = [] if args.only else other_domains(conf.get("DOMAIN", ""))
    results = run_checks(app, conf, args.wait_dns, others)
    if args.json:
        print(json.dumps([r.__dict__ for r in results], indent=2))
    else:
        for r in results:
            print(f"{'ok  ' if r.ok else 'FAIL'} {r.check:8} {r.detail}")
    return OK if all(r.ok for r in results) else FAILED


def cmd_dns(args: argparse.Namespace) -> int:
    app = check_app(args.app)
    conf = app_conf(app)
    ip = server_ip()
    hosts = [conf.get("DOMAIN", ""), *conf.get("REDIRECT_FROM", "").split()]
    records = [
        {"type": "A", "name": h, "content": ip, "proxy": "DNS only (grey cloud)"}
        for h in hosts
        if h
    ]
    if args.json:
        print(json.dumps(records, indent=2))
        return OK
    print("Add these at your DNS provider (Cloudflare: DNS > Records > Add record):")
    for r in records:
        print(f"  {r['type']:2} {r['name']:32} -> {r['content']:15}  {r['proxy']}")
    print("Cloudflare SSL/TLS mode: Full (strict), never Flexible.")
    print(
        "Keep the grey cloud until HTTPS works; turn the orange cloud on after that if you want it."
    )
    print(f"Then wait for it:  prod-deploy check {app} --wait-dns 30")
    return OK


def cmd_config(args: argparse.Namespace) -> int:
    rows = {k: setting(k) for k in ("PD_SSH", "PD_SERVER_IP")}
    if args.json:
        print(json.dumps({k: {"value": v, "from": src} for k, (v, src) in rows.items()}, indent=2))
    else:
        print(f"config file: {config_path()}")
        for k, (v, src) in rows.items():
            print(f"  {k:13} {v or '-':24} ({src})")
        print(f"log: {state_dir() / 'log'}")
    return OK


# --- verbs that change the server -----------------------------------------------------------


def stream(command: str, as_json: bool) -> int:
    res = remote(command, capture=as_json)
    code = {0: OK, 2: NEEDS_YOU}.get(res.returncode, FAILED)
    if as_json:
        print(json.dumps({"exit": code, "output": res.stdout.splitlines()}, indent=2))
    return code


def cmd_deploy(args: argparse.Namespace) -> int:
    parts = ["sudo", "-n", f"{SBIN}/pd-deploy", check_app(args.app), "deploy"]
    if args.force:
        parts.append("--force")
    command = q(*parts)
    return stream(command, args.json) if args.yes else refuse("deploy", command)


def cmd_rollback(args: argparse.Namespace) -> int:
    parts = ["sudo", "-n", f"{SBIN}/pd-deploy", check_app(args.app), "rollback"]
    if args.to:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", args.to):
            raise Fail(f"bad tag {args.to!r}")
        parts += ["--to", args.to]
    command = q(*parts)
    return stream(command, args.json) if args.yes else refuse("rollback", command)


def cmd_restart(args: argparse.Namespace) -> int:
    command = q("sudo", "-n", f"{SBIN}/pd-deploy", check_app(args.app), "restart")
    return stream(command, args.json) if args.yes else refuse("restart", command)


def cmd_env_set(args: argparse.Namespace) -> int:
    app = check_app(args.app)
    if not KEY_NAME.fullmatch(args.key):
        raise Fail(f"bad key {args.key!r}: uppercase letters, digits and _ only")
    command = q("sudo", "-n", f"{SBIN}/pd-setup", "env-set", app, args.key)
    if not args.yes:
        return refuse("env set", command)
    # The value is typed by a person, never passed by an agent or shown.
    in_terminal = Fail(
        f"env set reads the value from interactive input with echo off; run it in your own "
        f"terminal:\n  prod-deploy env set {app} {args.key} --yes",
        NEEDS_YOU,
    )
    if not sys.stdin.isatty():
        raise in_terminal
    with warnings.catch_warnings():
        # getpass falls back to reading with echo on when it can't turn echo off: refuse instead.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            value = getpass.getpass(f"{args.key} for {app} (input hidden, empty to clear): ")
        except getpass.GetPassWarning:
            raise in_terminal from None
    if "\n" in value:
        raise Fail("the value must be one line")
    res = remote(command, capture=True, stdin=value + "\n")
    sys.stdout.write(res.stdout)
    if res.returncode == 0:
        print(f"Restart to use it: prod-deploy restart {app} --yes")
    return OK if res.returncode == 0 else FAILED


def rsync(src: Path, dest: str) -> None:
    """Mirrors src into ~/dest on the server (--delete: the copy is exactly src)."""
    alias = ssh_alias()
    res = remote(f"command -v rsync >/dev/null && mkdir -p {q(dest)}", capture=True)
    if res.returncode != 0:
        raise Fail(
            f"rsync isn't installed on {alias} (or ~/{dest} can't be made). Run:\n"
            f"  ssh -t {alias} sudo apt-get install -y rsync",
            NEEDS_YOU,
        )
    cmd = [
        "rsync",
        "-a",
        "--delete",
        "--exclude",
        "__pycache__",
        "-e",
        "ssh -o BatchMode=yes -o ConnectTimeout=10",
        f"{src}/",
        f"{alias}:{dest}/",
    ]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise Fail(f"copying {src} to the server failed: {res.stderr.strip()}")


def setup_command(args: argparse.Namespace, base: str, app: str) -> str:
    parts = ["sudo", "-n", "python3", f"{base}/server/pd_setup.py", args.what]
    if args.what == "app":
        parts.append(f"{base}/apps/{app}")
    if getattr(args, "alloy", False):
        parts.append("--alloy")
    if args.dry_run:
        parts.append("--dry-run")
    return q(*parts)


def cmd_setup(args: argparse.Namespace) -> int:
    server_dir = HERE / "server"
    kit, app = None, ""
    if args.what == "app":
        kit = Path(args.kit or "deploy").resolve()
        app = check_app(read_kv(kit / "app.conf").get("APP", ""))
    if not (args.yes or args.dry_run):
        copies = f"rsync {server_dir}/ -> ~/{KIT}/server/"
        if kit:
            copies += f" and {kit}/ -> ~/{KIT}/apps/{app}/"
        return refuse(f"setup {args.what}", f"{copies}, then {setup_command(args, KIT, app)}")

    # A dry run copies into a throwaway folder, so the kit the server uses stays as it was.
    base = KIT
    if args.dry_run:
        res = remote("mktemp -d prod-deploy-preview.XXXXXX", capture=True)
        base = res.stdout.strip()
        if res.returncode != 0 or not re.fullmatch(r"prod-deploy-preview\.[A-Za-z0-9]+", base):
            raise Fail(f"couldn't make a preview folder on the server: {res.stderr.strip()}")
    try:
        rsync(server_dir, f"{base}/server")
        if kit:
            rsync(kit, f"{base}/apps/{app}")
        return stream(setup_command(args, base, app), args.json)
    finally:
        if base != KIT:
            remote(f"rm -rf {q(base)}", capture=True)


# --- new-app (local files only) -------------------------------------------------------------


def cmd_new_app(args: argparse.Namespace) -> int:
    app = check_app(args.name)
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", args.domain):
        raise Fail(f"--domain {args.domain!r} doesn't look like a host name")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        raise Fail("--repo must be owner/name")
    templates = HERE / "templates"
    values = {
        "__APP__": app,
        "__DOMAIN__": args.domain,
        "__REPO__": args.repo,
        "__PORT__": str(args.port),
    }
    files = {
        Path("deploy/app.conf"): templates / f"app.{args.kind}.conf",
        Path(f"deploy/{app}.env.template"): templates / "app.env.template",
        Path(".github/workflows/release.yml"): templates / f"release.{args.kind}.yml",
    }
    existing = [str(p) for p in files if p.exists()]
    if existing and not args.overwrite:
        raise Fail(f"already there: {', '.join(existing)} (pass --overwrite to replace)")
    for dest, src in files.items():
        text = src.read_text()
        for k, v in values.items():
            text = text.replace(k, v)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
        print(f"wrote {dest}")
    print(f"""
Next:
  1. Repo:    review deploy/app.conf (optional keys are in its comments) and fill in the build
              step of .github/workflows/release.yml. Merge; check a release exists:
              gh release list
  2. Browser: a GitHub fine-grained token for this one repo, Contents read-only, with an expiry
              and a reminder (when it expires, deploys stop; doctor shows it). For backups, a
              private bucket and a token scoped to it.
  3. DNS:     prod-deploy dns {app}      (shows the records to add), then
              prod-deploy check {app} --wait-dns 30
  4. Server:  prod-deploy setup server --yes   (once per box), then
              prod-deploy setup app --dry-run, then --yes
  5. Secrets: prod-deploy env keys {app}, then, in your own terminal,
              prod-deploy env set {app} <KEY> --yes   for each empty one, GITHUB_TOKEN included
  6. Live:    prod-deploy deploy {app} --yes, then prod-deploy check {app}
  7. App-specific steps go in deploy/README.md.
From then on, merge to main = deploy: CI publishes a release and the server pulls it within
~5 minutes. Roll back with: prod-deploy rollback {app} --yes""")
    return OK


# --- main ----------------------------------------------------------------------------------


class Parser(argparse.ArgumentParser):
    """No abbreviations: `--y` must not count as `--yes`. Subparsers inherit the class."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)


def parser() -> argparse.ArgumentParser:
    p = Parser(
        prog="prod-deploy",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    common = Parser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="verb", required=True)

    sub.add_parser(
        "status", help="each app: release, service, domain", parents=[common]
    ).set_defaults(fn=cmd_status)
    d = sub.add_parser("doctor", help="status plus a list of problems", parents=[common])
    d.add_argument("app", nargs="?")
    d.set_defaults(fn=cmd_doctor)
    lg = sub.add_parser(
        "logs", help="journal of an app's service, deploys, backups or Caddy", parents=[common]
    )
    lg.add_argument("app")
    lg.add_argument("--unit", choices=["app", "deploy", "backup", "caddy"], default="app")
    lg.add_argument("-n", "--lines", type=int, default=100)
    lg.add_argument("--since")
    lg.set_defaults(fn=cmd_logs)
    c = sub.add_parser(
        "check", help="from this Mac: DNS, certificate, health, other sites", parents=[common]
    )
    c.add_argument("app")
    c.add_argument(
        "--wait-dns", type=int, default=0, metavar="MIN", help="wait up to MIN minutes for DNS"
    )
    c.add_argument("--only", action="store_true", help="skip the other sites on the server")
    c.set_defaults(fn=cmd_check)
    dn = sub.add_parser("dns", help="the DNS records to add for an app", parents=[common])
    dn.add_argument("app")
    dn.set_defaults(fn=cmd_dns)
    sub.add_parser("config", help="show where settings come from", parents=[common]).set_defaults(
        fn=cmd_config
    )

    env = sub.add_parser("env", help="app settings on the server").add_subparsers(
        dest="env_verb", required=True
    )
    ek = env.add_parser(
        "keys", help="which settings are filled in (never values)", parents=[common]
    )
    ek.add_argument("app")
    ek.set_defaults(fn=cmd_env_keys)
    es = env.add_parser("set", help="type a value for one setting (hidden)", parents=[common])
    es.add_argument("app")
    es.add_argument("key")
    es.add_argument("--yes", action="store_true")
    es.set_defaults(fn=cmd_env_set)

    for name, fn, help_text in (
        ("deploy", cmd_deploy, "deploy the latest release now"),
        ("rollback", cmd_rollback, "go back to the previous good release"),
        ("restart", cmd_restart, "restart the app and check its health"),
    ):
        v = sub.add_parser(name, help=help_text, parents=[common])
        v.add_argument("app")
        v.add_argument("--yes", action="store_true", help="really do it")
        v.set_defaults(fn=fn)
        if name == "deploy":
            v.add_argument("--force", action="store_true", help="retry a release marked bad")
        if name == "rollback":
            v.add_argument("--to", help="a specific release tag")

    s = sub.add_parser("setup", help="set up the server, or one app on it")
    ss = s.add_subparsers(dest="what", required=True)
    sv = ss.add_parser("server", parents=[common])
    sv.add_argument("--alloy", action="store_true", help="also install Grafana Alloy")
    sa = ss.add_parser("app", parents=[common])
    sa.add_argument("kit", nargs="?", help="the app's deploy/ folder (default ./deploy)")
    for x in (sv, sa):
        x.add_argument("--yes", action="store_true")
        x.add_argument(
            "--dry-run", action="store_true", help="copy the kit and show what setup would do"
        )
        x.set_defaults(fn=cmd_setup)

    n = sub.add_parser(
        "new-app", help="write deploy/ and the release workflow into this repo", parents=[common]
    )
    n.add_argument("name")
    n.add_argument("--domain", required=True)
    n.add_argument("--repo", required=True, help="owner/name on GitHub")
    n.add_argument("--kind", choices=["binary", "static"], default="binary")
    n.add_argument("--port", type=int, default=8080)
    n.add_argument("--overwrite", action="store_true")
    n.set_defaults(fn=cmd_new_app)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    started = time.time()
    code = FAILED
    logged = unparsed(argv)
    try:
        try:
            args = parser().parse_args(argv)
        except SystemExit as e:  # usage errors exit 2, which here means "needs you"
            code = OK if e.code in (0, None) else FAILED
        else:
            logged = argv
            code = int(args.fn(args))
    except Fail as e:
        print(f"prod-deploy: {e}", file=sys.stderr)
        code = e.code
    except KeyboardInterrupt:
        code = FAILED
    log_run(logged, code, time.time() - started)
    return code


if __name__ == "__main__":
    sys.exit(main())
