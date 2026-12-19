#!/usr/bin/env python3
"""Set up an Ubuntu server and the apps on it for prod-deploy. Safe to re-run.

Usage: sudo python3 pd_setup.py server [--alloy] [--swap 2G] [--dry-run]
       sudo python3 pd_setup.py app KIT_DIR [--dry-run]
       sudo pd-setup env-set APP KEY            (the value is read from stdin, never argv)

KIT_DIR is an app's deploy/ folder: app.conf, and optionally
  <app>.env.template   keys and comments for the settings file (__DOMAIN__, __RANDOM__ filled in)
  caddy-extra.caddy    lines inside the site block, e.g. an extra `handle`
  <app>.alloy          installed to /etc/alloy/conf.d/
  setup-hook           executable, run as root with APP and APP_ROOT, for app-only installs
An app first set up by an older kit is refused, with the steps to retire the old pieces.
Log of every run: /var/log/prod-deploy-setup.log
"""

from __future__ import annotations

import argparse
import grp
import hashlib
import os
import platform
import pwd
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import traceback
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn

PREFIX = Path(os.environ.get("PD_PREFIX", "/"))
HERE = Path(__file__).resolve().parent
APP_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
LITESTREAM_VERSION = os.environ.get("LITESTREAM_VERSION", "0.5.18")
LITESTREAM_KEYS = (
    "LITESTREAM_BUCKET",
    "LITESTREAM_ENDPOINT",
    "LITESTREAM_ACCESS_KEY_ID",
    "LITESTREAM_SECRET_ACCESS_KEY",
)
TOOLS = {"pd_deploy.py": "pd-deploy", "pd_doctor.py": "pd-doctor", "pd_setup.py": "pd-setup"}
# A plain file name: no path, never "." or "..".
SAFE_NAME = r"(?!\.\.?$)[A-Za-z0-9._-]{1,128}"
# App names that would take over a system account or another program's unit.
RESERVED = frozenset(
    {
        "root",
        "daemon",
        "bin",
        "sys",
        "sync",
        "games",
        "man",
        "lp",
        "mail",
        "news",
        "uucp",
        "proxy",
        "www-data",
        "backup",
        "list",
        "irc",
        "nobody",
        "syslog",
        "messagebus",
        "ubuntu",
        "admin",
        "ssh",
        "sshd",
        "caddy",
        "alloy",
        "litestream",
        "nginx",
        "apache2",
        "docker",
        "containerd",
        "postgres",
        "mysql",
        "redis",
        "fail2ban",
        "ufw",
        "cron",
        "snapd",
        "polkitd",
        "dbus",
        "prod-deploy",
        "pd-deploy",
        "pd-setup",
        "pd-doctor",
    }
)
SSH_KEY = re.compile(r"(^|\s)(ssh-[a-z0-9-]+|ecdsa-sha2-\S+|sk-\S+)\s+AAAA", re.M)


def under_prefix(path: str) -> Path:
    return PREFIX / path.lstrip("/")


LOG = under_prefix("/var/log/prod-deploy-setup.log")
CADDYFILE = under_prefix("/etc/caddy/Caddyfile")
CADDY_IMPORT = "import /etc/caddy/prod-deploy/*.caddy"

# --- fixed file contents -------------------------------------------------------------

AUTO_UPGRADES = """\
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
"""
# Reboot at 09:30 UTC when a kernel update needs it.
UNATTENDED = """\
Unattended-Upgrade::Remove-Unused-Dependencies "true";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "09:30";
"""
# First value wins: 10- beats cloud-init's 50-.
SSHD = """\
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
MaxAuthTries 4
X11Forwarding no
"""
FAIL2BAN = """\
[sshd]
enabled = true
backend = systemd
maxretry = 5
findtime = 10m
bantime = 1h
"""
# Exit 2 = waiting on the user (settings missing): not a failed unit.
DEPLOY_SERVICE = """\
[Unit]
Description=prod-deploy: deploy the latest release of %i
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/pd-deploy %i
SuccessExitStatus=2
TimeoutStartSec=15min
RuntimeDirectory=pd-deploy-%i
RuntimeDirectoryPreserve=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/srv/%i
"""
DEPLOY_TIMER = """\
[Unit]
Description=prod-deploy: check %i for a new release every 5 minutes

[Timer]
OnBootSec=2min
OnUnitInactiveSec=5min
RandomizedDelaySec=30s

[Install]
WantedBy=timers.target
"""
# Runs as the app user so the DB's -wal/-shm files are never root-owned.
LITESTREAM_SERVICE = """\
[Unit]
Description=Litestream backups for %i
Wants=network-online.target
After=network-online.target
ConditionPathExists=/etc/prod-deploy/%i.litestream.yml

[Service]
User=%i
Group=%i
EnvironmentFile=/srv/%i/%i.env
ExecStart=/usr/bin/litestream replicate -config /etc/prod-deploy/%i.litestream.yml
Restart=always
RestartSec=30
UMask=0027
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ReadWritePaths=/srv/%i/data
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
"""
GRAFANA_ENV = """\
# /etc/alloy/grafana.env. Edit with: sudo nano /etc/alloy/grafana.env
# FILL IN: from grafana.com > My Account > your stack > each tile's Details page.
# Loki URL ends in /loki/api/v1/push, Prometheus in /api/prom/push.
GRAFANA_LOKI_URL=
GRAFANA_LOKI_USER=
GRAFANA_PROM_URL=
GRAFANA_PROM_USER=
# FILL IN: an access policy token with logs and metrics: write.
GRAFANA_TOKEN=
"""

# --- app config ----------------------------------------------------------------------


@dataclass(frozen=True)
class AppConf:
    name: str
    kind: str
    domain: str
    repo: str
    port: int
    web: bool
    api_paths: str
    spa: bool
    db: str
    backup: str
    memory_max: str
    jit: bool
    kill_signal: str
    max_body: str
    redirect_from: list[str]


def read_kv(path: Path) -> dict[str, str]:
    return read_kv_text(path.read_text())


def read_kv_text(text: str) -> dict[str, str]:
    """KEY=value lines; a later copy of a key wins."""
    env: dict[str, str] = {}
    for line in text.splitlines():
        m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line.strip())
        if m:
            env[m[1]] = m[2].strip().strip("\"'")
    return env


def parse_conf(path: Path) -> AppConf:
    """Raises ValueError naming the bad field."""
    c = read_kv(path)

    def need(key: str, pattern: str) -> str:
        value = c.get(key, "")
        if not re.fullmatch(pattern, value):
            raise ValueError(f"{key}={value!r} in {path} is missing or malformed")
        return value

    name = need("APP", APP_NAME.pattern)
    if name in RESERVED or name.startswith("systemd"):
        raise ValueError(f"APP={name!r} is a system account or service name; pick another")
    kind = need("KIND", "binary|static")
    domain = need("DOMAIN", r"[a-z0-9.-]+\.[a-z]{2,}")
    repo = need("REPO", r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
    port = int(need("PORT", r"[0-9]{2,5}")) if kind == "binary" else 0
    if kind == "binary":
        need("BINARY_ASSET", SAFE_NAME)
    web = bool(c.get("WEB_ASSET"))
    if web:
        need("WEB_ASSET", SAFE_NAME)
    if kind == "static" and not web:
        raise ValueError(f"KIND=static needs WEB_ASSET in {path}")
    backup = c.get("BACKUP", "none")
    if backup not in ("litestream", "none"):
        raise ValueError(f"BACKUP must be litestream or none in {path}")
    db = c.get("DB", "")
    if db and not re.fullmatch(SAFE_NAME, db):
        raise ValueError(f"DB={db!r} must be a plain file name")
    if backup == "litestream" and not db:
        raise ValueError(f"BACKUP=litestream needs DB in {path}")
    redirect = c.get("REDIRECT_FROM", "").split()
    for host in redirect:
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
            raise ValueError(f"REDIRECT_FROM has a bad host {host!r}")
    api_paths = c.get("API_PATHS", "/api/* /health")
    if not re.fullmatch(r"[A-Za-z0-9/*_. -]+", api_paths):
        raise ValueError(f"API_PATHS={api_paths!r} has unexpected characters")
    return AppConf(
        name=name,
        kind=kind,
        domain=domain,
        repo=repo,
        port=port,
        web=web,
        api_paths=api_paths,
        spa=c.get("SPA", "yes" if kind == "binary" else "no") == "yes",
        db=db,
        backup=backup,
        memory_max=need("MEMORY_MAX", r"[0-9]+[KMG]") if "MEMORY_MAX" in c else "1G",
        jit=c.get("JIT", "no") == "yes",
        kill_signal=need("KILL_SIGNAL", "SIG[A-Z]+") if "KILL_SIGNAL" in c else "SIGTERM",
        max_body=need("MAX_BODY", r"[0-9]+[KMG]?B") if "MAX_BODY" in c else "10MB",
        redirect_from=redirect,
    )


# --- generated files (pure, tested) --------------------------------------------------


def app_service(a: AppConf) -> str:
    root = f"/srv/{a.name}"
    mdwe = (
        "# No MemoryDenyWriteExecute: JIT=yes in app.conf."
        if a.jit
        else "MemoryDenyWriteExecute=yes"
    )
    return f"""\
# Written by pd-setup from /etc/prod-deploy/{a.name}.conf; change app.conf and re-run.
[Unit]
Description={a.name} (prod-deploy)
Wants=network-online.target
After=network-online.target
# No binary before the first deploy; not a failure.
ConditionPathExists={root}/current/{a.name}
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
User={a.name}
Group={a.name}
WorkingDirectory={root}/data
EnvironmentFile={root}/{a.name}.env
Environment=HOME={root}/home
ExecStart={root}/current/{a.name}
KillSignal={a.kill_signal}
TimeoutStopSec=30
Restart=on-failure
RestartSec=5
UMask=0027

NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ReadWritePaths={root}/data {root}/home
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RemoveIPC=yes
CapabilityBoundingSet=
AmbientCapabilities=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
{mdwe}
MemoryMax={a.memory_max}
TasksMax=512
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
"""


def caddy_site(a: AppConf, extra: str = "") -> str:
    web_root = f"/srv/{a.name}/current/web"
    lines = [
        f"# Written by pd-setup from /etc/prod-deploy/{a.name}.conf; change app.conf and re-run.",
        f"{a.domain} {{",
    ]
    if a.kind == "binary":
        lines += ["\trequest_body {", f"\t\tmax_size {a.max_body}", "\t}"]
    lines += [
        "\theader {",
        '\t\tStrict-Transport-Security "max-age=31536000"',
        "\t\tX-Content-Type-Options nosniff",
        "\t\t-Server",
        "\t}",
        "\tencode zstd gzip",
    ]
    if extra.strip():
        lines += ["", "\t# From caddy-extra.caddy"]
        lines += [f"\t{ln}" if ln.strip() else "" for ln in extra.strip("\n").splitlines()]
        lines.append("")
    files = [f"\t\troot * {web_root}"]
    if a.spa:
        files.append("\t\ttry_files {path} /index.html")
    files.append("\t\tfile_server")
    if a.kind == "binary" and a.web:
        lines += [
            f"\t@api path {a.api_paths}",
            "\thandle @api {",
            f"\t\treverse_proxy 127.0.0.1:{a.port}",
            "\t}",
            "\thandle {",
            *files,
            "\t}",
        ]
    elif a.kind == "binary":
        lines.append(f"\treverse_proxy 127.0.0.1:{a.port}")
    else:
        lines += ["\thandle {", *files, "\t}"]
    lines += [
        "\tlog {",
        f"\t\toutput file /var/log/caddy/{a.name}.log {{",
        "\t\t\tmode 0640",
        "\t\t\troll_size 10MiB",
        "\t\t\troll_keep 5",
        "\t\t}",
        "\t}",
        "}",
    ]
    for host in a.redirect_from:
        lines += [f"{host} {{", f"\tredir https://{a.domain}{{uri}} permanent", "}"]
    return "\n".join(lines) + "\n"


def litestream_yml(a: AppConf) -> str:
    return f"""\
# Written by pd-setup. ${{VARS}} and the LITESTREAM_ACCESS_KEY_ID / LITESTREAM_SECRET_ACCESS_KEY
# credentials come from /srv/{a.name}/{a.name}.env.
dbs:
  - path: /srv/{a.name}/data/{a.db}
    replica:
      type: s3
      bucket: ${{LITESTREAM_BUCKET}}
      path: {a.db}
      endpoint: ${{LITESTREAM_ENDPOINT}}
      region: auto
      force-path-style: true

snapshot:
  interval: 24h
  retention: 168h
"""


def deploy_env(a: AppConf) -> str:
    return f"""\
# /srv/{a.name}/deploy.env (root only). Edit with: prod-deploy env set {a.name} GITHUB_TOKEN
# FILL IN: fine-grained token, repository access = only {a.repo},
# permissions = Contents: Read-only (nothing else). Set an expiry and a reminder.
GITHUB_TOKEN=
"""


def app_env_template(a: AppConf, kit_template: str) -> str:
    text = kit_template.replace("__DOMAIN__", a.domain).replace("__APP__", a.name)
    if a.backup == "litestream":
        have = set(re.findall(r"^([A-Z0-9_]+)=", text, re.M))
        add = [k for k in LITESTREAM_KEYS if k not in have]
        if add:
            text = (
                text.rstrip("\n")
                + "\n\n# --- Backups (Litestream, e.g. a private Cloudflare R2 bucket)\n"
            )
            text += "".join(f"{k}=\n" for k in add)
    return text


def merge_env(existing: str | None, template: str, random: str) -> tuple[str, list[str]]:
    """New keys are appended; filled-in values are never touched. Returns (text, added keys)."""
    text = template.replace("__RANDOM__", random)
    if existing is None:
        return text, []
    have = {ln.split("=", 1)[0].strip() for ln in existing.splitlines() if "=" in ln}
    new = [ln for ln in text.splitlines() if re.match(r"[A-Z0-9_]+=", ln)]
    new = [ln for ln in new if ln.split("=", 1)[0] not in have]
    merged = existing.rstrip("\n") + "\n" + "".join(f"{ln}\n" for ln in new)
    return merged, [ln.split("=", 1)[0] for ln in new]


def set_key(text: str, key: str, value: str) -> str:
    """KEY=value where the first KEY= line was (or at the end); any other KEY= lines go."""
    out: list[str] = []
    done = False
    for ln in text.splitlines():
        if ln.strip().startswith(f"{key}="):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(ln)
    if not done:
        while out and not out[-1].strip():
            out.pop()
        out.append(f"{key}={value}")
    return "\n".join(out) + "\n"


def has_ssh_key(authorized_keys: str) -> bool:
    return any(
        SSH_KEY.search(ln)
        for ln in authorized_keys.splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    )


def sshd_ports(sshd_t: str) -> list[str]:
    """The ports in `sshd -T` output."""
    return sorted(set(re.findall(r"^port ([0-9]{1,5})$", sshd_t, re.M)), key=int)


# --- side effects --------------------------------------------------------------------

_step = "preflight"
_dry = False


def say(text: str) -> None:
    print(text, flush=True)
    if not _dry:
        with LOG.open("a") as f:
            f.write(text + "\n")


def step(title: str) -> None:
    global _step
    _step = title
    say(f"\n==> {title}")


def die(msg: str) -> NoReturn:
    say(f"\nERROR in step '{_step}': {msg}" + ("" if _dry else f"\nFull log: {LOG}"))
    sys.exit(1)


def run(cmd: str, env: dict[str, str] | None = None) -> None:
    """Logs the command and its output; raises CalledProcessError on failure."""
    say(f"$ {cmd}")
    if _dry:
        return
    full_env = {**os.environ, **(env or {})}
    with subprocess.Popen(
        shlex.split(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=full_env
    ) as p:
        assert p.stdout is not None
        for line in p.stdout:
            say(f"  {line.rstrip()}")
    if p.returncode != 0:
        raise subprocess.CalledProcessError(p.returncode, cmd)


def output(cmd: str) -> str | None:
    """None if the command failed or doesn't exist (also in a dry run)."""
    try:
        res = subprocess.run(shlex.split(cmd), capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return None
    return res.stdout if res.returncode == 0 else None


def write(path: str, text: str, mode: int = 0o644, owner: str = "root:root") -> None:
    say(f"write {path} ({oct(mode)[2:]} {owner})")
    if _dry:
        return
    dest = under_prefix(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    user, group = owner.split(":")
    replace_file(dest, text, pwd.getpwnam(user).pw_uid, grp.getgrnam(group).gr_gid, mode)


def replace_file(dest: Path, text: str, uid: int, gid: int, mode: int) -> None:
    """The new file is private from its first byte, gets its owner and mode, then renames over
    dest: a reader sees the old file or the new one, never a half or wrongly readable one."""
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            os.fchown(f.fileno(), uid, gid)
            os.fchmod(f.fileno(), mode)
            f.write(text)
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def chown(path: Path, owner: str, mode: int) -> None:
    user, group = owner.split(":")
    shutil.chown(path, user, group)
    path.chmod(mode)


def make_dir(path: str, owner: str, mode: int) -> None:
    say(f"mkdir {path} ({oct(mode)[2:]} {owner})")
    if _dry:
        return
    dest = under_prefix(path)
    dest.mkdir(parents=True, exist_ok=True)
    chown(dest, owner, mode)


def download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "prod-deploy-setup"})
    with urllib.request.urlopen(req, timeout=120) as r, dest.open("wb") as f:
        shutil.copyfileobj(r, f)


def env_file(path: str, template: str, owner: str, mode: int) -> None:
    dest = under_prefix(path)
    existing = dest.read_text() if dest.exists() else None
    text, added = merge_env(existing, template, secrets.token_hex(32))
    for key in added:
        say(f"  adding new key {key} to {path}")
    if existing is not None and not added:
        say(f"  {path}: no new keys; existing values kept")
        if not _dry:
            chown(dest, owner, mode)
        return
    write(path, text, mode, owner)


# --- server --------------------------------------------------------------------------


def preflight() -> str:
    login_user = os.environ.get("SUDO_USER", "")
    if not _dry and login_user in ("", "root"):
        die("run via sudo from your normal login user (root login gets disabled)")
    os_release = under_prefix("/etc/os-release")
    if not _dry and "ID=ubuntu" not in (os_release.read_text() if os_release.exists() else ""):
        die("this setup supports Ubuntu only")
    return login_user or "ubuntu"


def packages() -> None:
    step("Base packages and automatic security updates")
    os.environ["DEBIAN_FRONTEND"] = "noninteractive"
    run("apt-get update")
    run("apt-get install -y gnupg git sqlite3 ufw fail2ban unattended-upgrades")
    write("/etc/apt/apt.conf.d/20auto-upgrades", AUTO_UPGRADES)
    write("/etc/apt/apt.conf.d/52prod-deploy-unattended", UNATTENDED)
    run("systemctl enable --now unattended-upgrades")


def ssh(login_user: str) -> None:
    step("SSH: keys only, no root login")
    if not _dry:  # don't lock the user out
        keys = Path(pwd.getpwnam(login_user).pw_dir) / ".ssh" / "authorized_keys"
        if not keys.is_file() or not has_ssh_key(keys.read_text(errors="replace")):
            die(f"no SSH public key line in {keys}; add one before running this")
    write("/etc/ssh/sshd_config.d/10-prod-deploy.conf", SSHD)
    run("sshd -t")
    run("systemctl reload ssh")


def firewall() -> None:
    step("Firewall (only SSH, HTTP, HTTPS) and fail2ban (bans repeated SSH failures)")
    run("ufw default deny incoming")
    run("ufw default allow outgoing")
    # Every port sshd listens on, not just 22: a moved SSH port must stay reachable.
    ports = sshd_ports(output("sshd -T") or "")
    if not ports:
        if not _dry:
            die("couldn't read SSH's ports from `sshd -T`; not enabling the firewall")
        ports = ["22"]
    for port in [f"{p}/tcp" for p in ports] + ["80/tcp", "443/tcp", "443/udp"]:  # udp: HTTP/3
        run(f"ufw allow {port}")
    run("ufw --force enable")
    write("/etc/fail2ban/jail.d/prod-deploy.local", FAIL2BAN)
    run("systemctl enable fail2ban")
    run("systemctl restart fail2ban")


def swap(size: str) -> None:
    if not _dry and output("swapon --show --noheadings"):
        return
    step(f"Adding a {size} swap file")
    run(f"fallocate -l {size} /swapfile")
    run("chmod 600 /swapfile")
    run("mkswap /swapfile")
    run("swapon /swapfile")
    fstab = under_prefix("/etc/fstab")
    if not _dry and "/swapfile " not in fstab.read_text():
        fstab.write_text(fstab.read_text() + "/swapfile none swap sw 0 0\n")
    write("/etc/sysctl.d/90-prod-deploy-swap.conf", "vm.swappiness=10\n")
    run("sysctl -q -p /etc/sysctl.d/90-prod-deploy-swap.conf")


def caddy() -> None:
    step("Caddy")
    if not shutil.which("caddy") or _dry:
        base = "https://dl.cloudsmith.io/public/caddy/stable"
        keyring = "/usr/share/keyrings/caddy-stable-archive-keyring.gpg"
        say(f"download {base}/gpg.key -> {keyring}")
        if not _dry:
            with tempfile.TemporaryDirectory() as tmp:
                download(f"{base}/gpg.key", Path(tmp) / "caddy.key")
                run(f"gpg --batch --yes --dearmor -o {keyring} {tmp}/caddy.key")
            download(f"{base}/debian.deb.txt", Path("/etc/apt/sources.list.d/caddy-stable.list"))
        run("apt-get update")
        run("apt-get install -y caddy")
    make_dir("/etc/caddy/prod-deploy", "root:root", 0o755)
    if not _dry:
        original = CADDYFILE.read_text()
        if CADDY_IMPORT not in original.splitlines():
            CADDYFILE.write_text(f"{original.rstrip()}\n\n{CADDY_IMPORT}\n")
    say(f"ensure '{CADDY_IMPORT}' in /etc/caddy/Caddyfile")


def tools() -> None:
    step("prod-deploy tools and template units")
    make_dir("/usr/local/lib/prod-deploy", "root:root", 0o755)
    for src, name in TOOLS.items():
        write(f"/usr/local/lib/prod-deploy/{src}", (HERE / src).read_text(), 0o755)
        run(f"ln -sfn /usr/local/lib/prod-deploy/{src} /usr/local/sbin/{name}")
    make_dir("/etc/prod-deploy", "root:root", 0o755)
    write("/etc/systemd/system/pd-deploy@.service", DEPLOY_SERVICE)
    write("/etc/systemd/system/pd-deploy@.timer", DEPLOY_TIMER)
    write("/etc/systemd/system/litestream@.service", LITESTREAM_SERVICE)
    run("systemctl daemon-reload")


def alloy() -> None:
    step("Grafana Alloy (logs and metrics to Grafana Cloud)")
    if not shutil.which("alloy") or _dry:
        say("download https://apt.grafana.com/gpg.key -> /etc/apt/keyrings/grafana.gpg")
        if not _dry:
            with tempfile.TemporaryDirectory() as tmp:
                download("https://apt.grafana.com/gpg.key", Path(tmp) / "grafana.key")
                keyring = "/etc/apt/keyrings/grafana.gpg"
                run(f"gpg --batch --yes --dearmor -o {keyring} {tmp}/grafana.key")
        write(
            "/etc/apt/sources.list.d/grafana.list",
            "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main\n",
        )
        run("apt-get update")
        run("apt-get install -y alloy")
    run("usermod -aG systemd-journal alloy")
    make_dir("/etc/alloy/conf.d", "root:root", 0o755)
    # Alloy merges every *.alloy in conf.d; each app adds its own file there.
    defaults = under_prefix("/etc/default/alloy")
    say('set CONFIG_FILE="/etc/alloy/conf.d" in /etc/default/alloy')
    if not _dry and defaults.exists():
        defaults.write_text(
            re.sub(
                r"^CONFIG_FILE=.*$",
                'CONFIG_FILE="/etc/alloy/conf.d"',
                defaults.read_text(),
                flags=re.M,
            )
        )
    write(
        "/etc/systemd/system/alloy.service.d/override.conf",
        "[Service]\nEnvironmentFile=/etc/alloy/grafana.env\n",
    )
    env_file("/etc/alloy/grafana.env", GRAFANA_ENV, "root:alloy", 0o640)
    run("systemctl daemon-reload")
    run("systemctl enable alloy")
    restart_alloy_if_ready()


def restart_alloy_if_ready() -> None:
    env = under_prefix("/etc/alloy/grafana.env")
    if not _dry and env.exists() and re.search(r"^GRAFANA_TOKEN=.+", env.read_text(), re.M):
        run("systemctl restart alloy")
    else:
        say("  alloy waits for GRAFANA_TOKEN in /etc/alloy/grafana.env")


def setup_server(alloy_too: bool, swap_size: str) -> None:
    login_user = preflight()
    say("Keep a second SSH session to this server open until the end: this run switches SSH to")
    say("keys only and turns on the firewall, and that session is your way back in.")
    if platform.machine() != "x86_64":
        say(f"note: this machine is {platform.machine()}; release binaries must match it")
    packages()
    ssh(login_user)
    firewall()
    swap(swap_size)
    caddy()
    tools()
    if alloy_too:
        alloy()
    say("""
Server ready. Before closing the spare session, check a fresh login works from your Mac:
  ssh <host> true
Next, for each app, from the app's repo on your Mac: prod-deploy setup app --yes""")


# --- app -----------------------------------------------------------------------------


def litestream_binary() -> None:
    if not _dry and LITESTREAM_VERSION in (output("litestream version") or ""):
        return
    v = LITESTREAM_VERSION
    base = f"https://github.com/benbjohnson/litestream/releases/download/v{v}"
    deb = f"litestream-{v}-linux-x86_64.deb"
    say(f"download {base}/{deb} (checksum verified)")
    if _dry:
        return
    with tempfile.TemporaryDirectory() as tmp:
        path, sums = Path(tmp) / deb, Path(tmp) / "checksums.txt"
        download(f"{base}/{deb}", path)
        download(f"{base}/checksums.txt", sums)
        table = {}
        for line in sums.read_text().splitlines():
            if line.strip():
                digest, fname = line.split()[:2]
                table[fname] = digest
        if hashlib.sha256(path.read_bytes()).hexdigest() != table.get(deb):
            die("Litestream checksum mismatch")
        run(f"apt-get install -y {path}")


def install_caddy_site(a: AppConf, text: str) -> None:
    site = f"/etc/caddy/prod-deploy/{a.name}.caddy"
    dest = under_prefix(site)
    before = dest.read_text() if dest.exists() else None
    write(site, text)
    if _dry:
        run("caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile")
        run("systemctl reload caddy")
        return
    if output("caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile") is None:
        if before is None:
            dest.unlink()
        else:
            dest.write_text(before)
        die(
            f"Caddy config invalid; put {site} back. If the Caddyfile already has a site block "
            f"for {a.domain} (e.g. from an older setup), remove that block and run again."
        )
    # `caddy validate` (as root) can leave root-owned log files.
    run("chown -R caddy:caddy /var/log/caddy")
    run("systemctl reload caddy")


def check_name_free(a: AppConf) -> None:
    """The app's user and unit names must not belong to something already on the box."""
    try:
        home = pwd.getpwnam(a.name).pw_dir
    except KeyError:
        home = None
    if home is not None and home != f"/srv/{a.name}/home":
        die(f"a user {a.name!r} already exists (home {home}); pick another APP name")
    for d in ("/lib/systemd/system", "/usr/lib/systemd/system"):
        if under_prefix(f"{d}/{a.name}.service").exists():
            die(f"{d}/{a.name}.service belongs to an installed package; pick another APP name")


def old_setup(a: AppConf) -> list[str]:
    """Pieces of an older per-app setup that would run next to this one, each with its fix."""
    found = []
    if under_prefix(f"/etc/systemd/system/{a.name}-deploy.timer").exists():
        found.append(
            f"an old {a.name}-deploy.timer would deploy next to pd-deploy@{a.name}.timer:\n"
            f"    sudo systemctl disable --now {a.name}-deploy.timer"
        )
    if a.backup == "litestream" and (output("systemctl is-active litestream.service") or "") == (
        "active\n"
    ):
        found.append(
            f"a box-wide litestream.service is running; once litestream@{a.name} has this\n"
            f"    app's database, remove it from that config (or: sudo systemctl disable --now "
            f"litestream)"
        )
    caddyfile = CADDYFILE.read_text() if CADDYFILE.exists() else ""
    for ln in caddyfile.splitlines():
        words = ln.split()
        if words[:1] == ["import"] and a.name in ln and ln.strip() != CADDY_IMPORT:
            found.append(f"/etc/caddy/Caddyfile imports an old site file: delete `{ln.strip()}`")
        elif words and re.sub(r"^https?://", "", words[0]).rstrip("{,") == a.domain:
            found.append(f"/etc/caddy/Caddyfile has a site block for {a.domain}: delete it")
    env_path = under_prefix(f"/srv/{a.name}/{a.name}.env")
    env = read_kv(env_path) if env_path.exists() else {}
    if (
        a.backup == "litestream"
        and any(k.startswith("R2_") and v for k, v in env.items())
        and not env.get("LITESTREAM_BUCKET")
    ):
        found.append(
            "backups moved to LITESTREAM_BUCKET, LITESTREAM_ENDPOINT (e.g. "
            "https://<account>.r2.cloudflarestorage.com),\n    LITESTREAM_ACCESS_KEY_ID and "
            f"LITESTREAM_SECRET_ACCESS_KEY: set them from the old R2_* values with\n"
            f"    prod-deploy env set {a.name} <KEY> --yes"
        )
    return found


def start_backups(a: AppConf) -> None:
    env_path = under_prefix(f"/srv/{a.name}/{a.name}.env")
    env = read_kv(env_path) if env_path.exists() else {}
    db = under_prefix(f"/srv/{a.name}/data/{a.db}")
    if not _dry and all(env.get(k) for k in LITESTREAM_KEYS) and db.exists():
        run(f"systemctl restart litestream@{a.name}.service")  # picks up a changed config
    else:
        say("  backups start with the next deploy once the LITESTREAM_* settings are filled in")


def setup_app(kit: Path) -> None:
    preflight()
    conf_path = kit / "app.conf"
    if not conf_path.is_file():
        die(f"no {conf_path}")
    try:
        a = parse_conf(conf_path)
    except ValueError as e:
        die(str(e))
    if not under_prefix("/usr/local/sbin/pd-deploy").exists() and not _dry:
        die("run 'pd_setup.py server' first (pd-deploy isn't installed)")
    check_name_free(a)
    old = old_setup(a)
    if old:
        steps = "".join(f"\n  - {x}" for x in old)
        if not _dry:
            die(f"retire the older setup of {a.name} first, then run again:{steps}")
        say(f"An older setup of {a.name} is in the way; the real run stops until:{steps}")
    root = f"/srv/{a.name}"

    step(f"{a.name}: config and user")
    write(f"/etc/prod-deploy/{a.name}.conf", conf_path.read_text())
    if _dry or output(f"id {a.name}") is None:
        run(f"useradd --system --home-dir {root}/home --shell /usr/sbin/nologin {a.name}")
    make_dir(root, f"root:{a.name}", 0o751)  # o+x (no listing) lets Caddy reach current/web
    make_dir(f"{root}/releases", "root:root", 0o755)
    make_dir(f"{root}/data", f"{a.name}:{a.name}", 0o750)
    make_dir(f"{root}/home", f"{a.name}:{a.name}", 0o750)
    make_dir(f"{root}/backups", f"{a.name}:{a.name}", 0o750)
    login_user = os.environ.get("SUDO_USER", "")
    if login_user and login_user != "root":
        run(f"usermod -aG {a.name} {login_user}")  # read logs and data without sudo

    step(f"{a.name}: settings files (existing values are kept)")
    template_path = kit / f"{a.name}.env.template"
    template = template_path.read_text() if template_path.exists() else ""
    env_file(f"{root}/{a.name}.env", app_env_template(a, template), f"root:{a.name}", 0o640)
    env_file(f"{root}/deploy.env", deploy_env(a), "root:root", 0o600)

    if a.backup == "litestream":
        step(f"{a.name}: Litestream {LITESTREAM_VERSION} backups")
        litestream_binary()
        write(
            f"/etc/prod-deploy/{a.name}.litestream.yml", litestream_yml(a), 0o640, f"root:{a.name}"
        )

    step(f"{a.name}: systemd units")
    if a.kind == "binary":
        write(f"/etc/systemd/system/{a.name}.service", app_service(a))
    run("systemctl daemon-reload")
    if a.kind == "binary":
        run(f"systemctl enable {a.name}.service")
    if a.backup == "litestream":
        run(f"systemctl enable litestream@{a.name}.service")
    run(f"systemctl enable --now pd-deploy@{a.name}.timer")
    if not _dry and (under_prefix(root) / "current").is_symlink() and a.kind == "binary":
        run(f"systemctl restart {a.name}")  # picks up a changed unit or settings
    if a.backup == "litestream":
        start_backups(a)

    step(f"{a.name}: Caddy for https://{a.domain}")
    extra = kit / "caddy-extra.caddy"
    install_caddy_site(a, caddy_site(a, extra.read_text() if extra.exists() else ""))

    alloy_file = kit / f"{a.name}.alloy"
    if alloy_file.exists():
        step(f"{a.name}: Alloy config")
        write(f"/etc/alloy/conf.d/{a.name}.alloy", alloy_file.read_text())
        restart_alloy_if_ready()

    hook = kit / "setup-hook"
    if hook.exists():
        step(f"{a.name}: setup-hook from the kit")
        run(shlex.quote(str(hook)), env={"APP": a.name, "APP_ROOT": root})

    say(f"""
{a.name} is set up. Next:
  1. Fill in the settings (from your Mac; values are typed, never shown):
       prod-deploy env keys {a.name}
       prod-deploy env set {a.name} <KEY>
  2. Deploy now instead of waiting for the timer:  prod-deploy deploy {a.name} --yes
  3. Check from outside:  prod-deploy check {a.name}""")


# --- env-set -------------------------------------------------------------------------


def env_set(app: str, key: str) -> None:
    if not APP_NAME.fullmatch(app):
        die(f"bad app name {app!r}")
    if not KEY_NAME.fullmatch(key):
        die(f"bad key {key!r}: uppercase letters, digits and _ only")
    value = sys.stdin.readline().rstrip("\n")
    if "\n" in value or "\r" in value:
        die("the value must be one line")
    name = "deploy.env" if key == "GITHUB_TOKEN" else f"{app}.env"
    path = under_prefix(f"/srv/{app}/{name}")
    if not path.exists():
        die(f"{path} missing; run pd-setup app first")
    st = path.stat()
    replace_file(
        path, set_key(path.read_text(), key, value), st.st_uid, st.st_gid, st.st_mode & 0o777
    )
    # Never echo the value.
    say(f"{key} {'set' if value else 'cleared'} in {path}; restart the app to use it")


def main(argv: list[str] | None = None) -> None:
    global _dry
    parser = argparse.ArgumentParser(
        prog="pd-setup", description=__doc__.splitlines()[0], allow_abbrev=False
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser(
        "server", allow_abbrev=False, help="harden the box, install Caddy and the prod-deploy tools"
    )
    s.add_argument("--alloy", action="store_true", help="also install Grafana Alloy")
    s.add_argument("--swap", default="2G", help="swap file size if there is none (default 2G)")
    s.add_argument("--dry-run", action="store_true")
    a = sub.add_parser("app", allow_abbrev=False, help="set up one app from its deploy/ kit")
    a.add_argument("kit", type=Path)
    a.add_argument("--dry-run", action="store_true")
    e = sub.add_parser(
        "env-set", allow_abbrev=False, help="set one setting; the value comes from stdin"
    )
    e.add_argument("app")
    e.add_argument("key")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:  # prod-deploy reads exit 2 as "needs you"; a usage error is not
        sys.exit(1 if e.code == 2 else e.code)

    _dry = getattr(args, "dry_run", False)
    if not _dry and os.geteuid() != 0:
        sys.exit("ERROR: run with sudo")
    if args.cmd == "env-set":
        env_set(args.app, args.key)
        return
    if not _dry:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.touch(mode=0o600)
    started = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%SZ}"
    say(
        f"\n=== pd-setup {args.cmd} started {started}"
        + (" (dry run: nothing changes)" if _dry else "")
    )
    try:
        if args.cmd == "server":
            if not re.fullmatch(r"[0-9]+[MG]", args.swap):
                die(f"--swap {args.swap!r}: use e.g. 2G")
            setup_server(args.alloy, args.swap)
        else:
            setup_app(args.kit.resolve())
    except subprocess.CalledProcessError as err:
        die(f"`{err.cmd}` exited with code {err.returncode} (its output is just above)")
    except SystemExit:
        raise
    except Exception as err:
        say(traceback.format_exc())
        die(f"unexpected {type(err).__name__}: {err}")
    say(f"=== pd-setup {args.cmd} finished OK {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%SZ}")


if __name__ == "__main__":
    main()
