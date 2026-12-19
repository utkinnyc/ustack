#!/usr/bin/env python3
"""Pull-based deploy of one app, run as root by pd-deploy@<app>.timer every ~5 min.

Usage: sudo pd-deploy <app> [deploy [--force] [--allow-empty-db] | rollback [--to TAG] | restart]
Exit codes: 0 ok or nothing to do, 1 failed, 2 needs the user (settings missing).
What went wrong: tail /srv/<app>/deploy-history.log; journalctl -u pd-deploy@<app>
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, NoReturn
from urllib.parse import urlparse

# Tests point these elsewhere; on a server they are never set.
PREFIX = Path(os.environ.get("PD_PREFIX", "/"))
GITHUB_API = os.environ.get("PD_GITHUB_API", "https://api.github.com")

APP_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
SAFE_NAME = re.compile(r"[A-Za-z0-9._-]{1,128}")
DEPLOYED_MARK = ".deployed"  # in a release folder: it once passed its health check
NEEDS_USER = 2
# Litestream reads the credentials from the environment; bucket and endpoint fill its config.
LITESTREAM_KEYS = (
    "LITESTREAM_BUCKET",
    "LITESTREAM_ENDPOINT",
    "LITESTREAM_ACCESS_KEY_ID",
    "LITESTREAM_SECRET_ACCESS_KEY",
)


def under_prefix(path: str) -> Path:
    return PREFIX / path.lstrip("/")


def safe_name(value: str) -> bool:
    """A plain file or tag name: no '/', and not '.' or '..'."""
    return bool(SAFE_NAME.fullmatch(value)) and value not in (".", "..")


# Named in every log line and error, so a failure says where it happened.
_step = "start"
_tag: str | None = None
_history: Path | None = None


def step(name: str) -> None:
    global _step
    _step = name


def log(msg: str) -> None:
    print(f"[{_step}] {msg}", flush=True)


def append(path: Path, line: str) -> None:
    with path.open("a") as f:
        f.write(f"{line}\n")


def record(event: str) -> None:
    if _history is not None:
        append(_history, f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {event}")


def die(msg: str) -> NoReturn:
    """Only errors while installing a release go to the history (no spam during outages)."""
    log(f"ERROR: {msg}")
    if _tag:
        record(f"ERROR {_tag} during '{_step}': {msg}")
    sys.exit(1)


def stop(msg: str, code: int = 0) -> NoReturn:
    """0: the timer simply tries again. 2: waiting on the user."""
    if msg:
        log(msg)
    sys.exit(code)


def read_kv(path: Path) -> dict[str, str]:
    """KEY=VALUE lines; # comments and blank lines ignored; quotes around values stripped."""
    env: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line.strip())
            if m:
                env[m[1]] = m[2].strip().strip("\"'")
    return env


@dataclass(frozen=True)
class App:
    name: str
    kind: str  # "binary" or "static"
    repo: str
    binary_asset: str
    web_asset: str
    port: int
    health_path: str
    db: str
    backup: str  # "litestream" or "none"
    required_keys: list[str] = field(default_factory=list)
    keep_releases: int = 5
    health_timeout: int = 45

    @property
    def root(self) -> Path:
        return under_prefix(f"/srv/{self.name}")

    @property
    def releases(self) -> Path:
        return self.root / "releases"

    @property
    def current(self) -> Path:
        return self.root / "current"

    @property
    def db_path(self) -> Path | None:
        return self.root / "data" / self.db if self.db else None

    @property
    def snapshot(self) -> Path:
        return self.root / "backups" / "pre-deploy.db"

    @property
    def app_env(self) -> Path:
        return self.root / f"{self.name}.env"

    @property
    def deploy_env(self) -> Path:
        return self.root / "deploy.env"

    @property
    def history(self) -> Path:
        return self.root / "deploy-history.log"

    @property
    def bad_list(self) -> Path:
        return self.root / "bad-releases"

    @property
    def litestream_conf(self) -> Path:
        return under_prefix(f"/etc/prod-deploy/{self.name}.litestream.yml")


def load_app(name: str) -> App:
    if not APP_NAME.fullmatch(name):
        die(f"bad app name {name!r}: lowercase letters, digits and '-' only")
    path = under_prefix(f"/etc/prod-deploy/{name}.conf")
    if not path.exists():
        die(f"{path} missing; run: sudo pd-setup app <kit dir>")
    c = read_kv(path)
    kind = c.get("KIND", "binary")
    if kind not in ("binary", "static"):
        die(f"KIND must be binary or static in {path}, not {kind!r}")
    repo = c.get("REPO", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        die(f"REPO must be owner/name in {path}")
    app = App(
        name=name,
        kind=kind,
        repo=repo,
        binary_asset=c.get("BINARY_ASSET", ""),
        web_asset=c.get("WEB_ASSET", ""),
        port=int(c.get("PORT") or 0),
        health_path=c.get("HEALTH_PATH", "/health"),
        db=c.get("DB", ""),
        backup=c.get("BACKUP", "none"),
        required_keys=c.get("REQUIRED_KEYS", "").split(),
        keep_releases=int(c.get("KEEP_RELEASES") or 5),
        health_timeout=int(c.get("HEALTH_TIMEOUT") or 45),
    )
    if kind == "binary" and not (app.binary_asset and app.port):
        die(f"KIND=binary needs BINARY_ASSET and PORT in {path}")
    if kind == "static" and not app.web_asset:
        die(f"KIND=static needs WEB_ASSET in {path}")
    for key, value in (
        ("BINARY_ASSET", app.binary_asset),
        ("WEB_ASSET", app.web_asset),
        ("DB", app.db),
    ):
        if value and not safe_name(value):
            die(f"{key}={value!r} in {path} must be a plain file name")
    if app.backup not in ("litestream", "none"):
        die(f"BACKUP must be litestream or none in {path}")
    if app.backup == "litestream":
        if not app.db:
            die(f"BACKUP=litestream needs DB in {path}")
        app.required_keys.extend(k for k in LITESTREAM_KEYS if k not in app.required_keys)
    return app


def command(cmd: list[str], env: dict[str, str] | None = None, quiet: bool = False) -> bool:
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if res.returncode != 0 and not quiet:
        err = (res.stderr or res.stdout).strip().splitlines()[-5:]
        log(f"command failed (exit {res.returncode}): {' '.join(cmd)}")
        for line in err:
            log(f"  | {line}")
    return res.returncode == 0


def systemctl(*args: str) -> bool:
    return command(["systemctl", *args], quiet="is-active" in args)


def as_app(app: App, cmd: list[str], env: dict[str, str] | None = None) -> bool:
    drop = ["setpriv", f"--reuid={app.name}", f"--regid={app.name}", "--init-groups", "--"]
    return command(drop + cmd, env)


def health_ok(app: App) -> bool:
    if app.kind == "static":
        ok = (app.current / "web" / "index.html").is_file()
        log("index.html present" if ok else "no index.html in current/web")
        return ok
    url = f"http://127.0.0.1:{app.port}{app.health_path}"
    last = f"{app.name} service is not running"
    for _ in range(app.health_timeout):
        if systemctl("is-active", "--quiet", app.name):
            try:
                with urllib.request.urlopen(url, timeout=3) as r:
                    if r.status == 200:
                        log(f"{app.health_path} OK")
                        return True
                    last = f"{app.health_path} returned HTTP {r.status}"
            except urllib.error.HTTPError as e:
                last = f"{app.health_path} returned HTTP {e.code}"
            except OSError as e:
                last = f"{app.health_path} unreachable ({e})"
        else:
            last = f"{app.name} service is not running"
        time.sleep(1)
    log(f"no healthy answer within {app.health_timeout}s; last: {last}")
    return False


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Don't send the GitHub token to the object-storage host downloads redirect to."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urlparse(newurl).hostname != urlparse(req.full_url).hostname:
            new.remove_header("Authorization")
        return new


_opener = urllib.request.build_opener(_DropAuthOnRedirect)


@dataclass(frozen=True)
class Release:
    tag: str
    assets: dict[str, int]


@dataclass(frozen=True)
class GitHub:
    repo: str
    token: str

    def get(self, url: str, accept: str, dest: Path | None = None) -> bytes:
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": accept,
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        for attempt in range(3):
            try:
                with _opener.open(req, timeout=120) as r:
                    if dest is None:
                        return bytes(r.read())
                    with dest.open("wb") as f:
                        shutil.copyfileobj(r, f)
                    return b""
            except urllib.error.HTTPError:
                raise  # 4xx/5xx won't fix themselves within seconds
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == 2:
                    raise
                log(f"request failed ({e}); retrying")
                time.sleep(5)
        raise AssertionError("unreachable")

    def latest(self) -> Release:
        try:
            body = self.get(
                f"{GITHUB_API}/repos/{self.repo}/releases/latest", "application/vnd.github+json"
            )
        except urllib.error.URLError as e:
            # Journal only: no _tag yet, so an outage doesn't fill the history.
            die(f"GitHub API request failed ({e}); token expired or no Contents: read access?")
        data = json.loads(body)
        tag = str(data.get("tag_name") or "")
        if not safe_name(tag):
            die(f"unexpected release tag: {tag!r}")
        return Release(tag, {a["name"]: int(a["id"]) for a in data.get("assets", [])})

    def fetch(self, release: Release, name: str, stage: Path, bad_list: Path) -> Path:
        asset_id, sum_id = release.assets.get(name), release.assets.get(f"{name}.sha256")
        if asset_id is None or sum_id is None:
            stop(f"release {release.tag} has no {name} / {name}.sha256 yet; will retry")
        path, sum_path = stage / name, stage / f"{name}.sha256"
        for aid, dest in ((asset_id, path), (sum_id, sum_path)):
            url = f"{GITHUB_API}/repos/{self.repo}/releases/assets/{aid}"
            try:
                self.get(url, "application/octet-stream", dest)
            except urllib.error.URLError as e:
                die(f"download of {dest.name} failed ({e})")

        expected = (sum_path.read_text().split() or [""])[0]
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            die(f"malformed checksum file for {name} in {release.tag}")
        actual = sha256(path)
        if actual != expected:
            append(bad_list, release.tag)
            die(f"{name} sha256 mismatch (expected {expected}, got {actual}); marked bad")
        log(f"sha256 verified: {name} {actual}")
        return path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_extract(archive: Path, dest: Path) -> None:
    """Refuses absolute paths, '..', links and devices (Python's "data" filter where available)."""
    with tarfile.open(archive) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
            return
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if m.name.startswith("/") or ".." in parts or not (m.isfile() or m.isdir()):
                die(f"refusing unsafe entry in {archive.name}: {m.name}")
        tar.extractall(dest)


def current_tag(app: App) -> str | None:
    return Path(os.readlink(app.current)).name if app.current.is_symlink() else None


def switch_to(app: App, tag: str) -> None:
    """rename() swaps the link atomically."""
    tmp = app.root / ".current.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(f"releases/{tag}")
    tmp.replace(app.current)


def is_bad(app: App, tag: str) -> bool:
    return app.bad_list.exists() and tag in app.bad_list.read_text().split()


def assemble(app: App, gh: GitHub, release: Release, stage: Path) -> Path:
    """Download and verify everything into stage/<tag>; nothing lands in releases/ half-done."""
    built = stage / release.tag
    built.mkdir(mode=0o755)
    if app.kind == "binary":
        binary = gh.fetch(release, app.binary_asset, stage, app.bad_list)
        shutil.copyfile(binary, built / app.name)
        (built / app.name).chmod(0o755)
        shutil.copyfile(stage / f"{app.binary_asset}.sha256", built / f"{app.name}.sha256")
    if app.web_asset:
        archive = gh.fetch(release, app.web_asset, stage, app.bad_list)
        web = built / "web"
        safe_extract(archive, web)
        for p in [web, *web.rglob("*")]:
            p.chmod(0o755 if p.is_dir() else 0o644)
    return built


def publish(app: App, built: Path) -> None:
    dest = app.releases / built.name
    if dest.exists():  # a retried tag (--force)
        shutil.rmtree(dest)
    built.rename(dest)


def mark_deployed(app: App, tag: str) -> None:
    (app.releases / tag / DEPLOYED_MARK).touch()


def release_dirs(app: App) -> list[Path]:
    """Newest first."""
    dirs = [d for d in app.releases.iterdir() if d.is_dir() and not d.name.startswith(".")]
    return sorted(dirs, key=lambda d: d.stat().st_mtime, reverse=True)


def established(app: App) -> bool:
    """Was any release of this app ever live? Then a missing DB is a problem, not a new app."""
    if app.releases.is_dir() and any((d / DEPLOYED_MARK).exists() for d in release_dirs(app)):
        return True
    return app.history.exists() and " DEPLOYED " in app.history.read_text()


def prune(app: App, keep_tag: str) -> None:
    for old in release_dirs(app)[app.keep_releases :]:
        if old.name != keep_tag:
            shutil.rmtree(old)


def restore_if_missing(app: App, app_env: dict[str, str], allow_empty: bool) -> None:
    """Restore a missing DB from backup. An app that was live before never starts empty."""
    db = app.db_path
    if db is None or db.exists():
        return
    if app.backup == "litestream":
        log(f"no database at {db}; restoring from backup if a replica exists")
        unit = f"litestream@{app.name}"
        systemctl("stop", unit)  # must not watch the path while it is restored
        # Secrets via the environment: argv is world-readable.
        env = {**os.environ, **app_env}
        cmd = ["litestream", "restore", "-config", str(app.litestream_conf), "-if-replica-exists"]
        if not as_app(app, [*cmd, str(db)], env):
            die(f"litestream restore failed; fix the backup settings in {app.app_env} and retry")
        if db.exists():
            record(f"RESTORED {db.name} from backup")
        if not systemctl("start", unit):
            log(f"warning: {unit} did not start")
        if db.exists():
            return
    if established(app) and not allow_empty:
        die(
            f"no database at {db} and no backup to restore, but {app.name} has been live before; "
            "put the database back, or deploy --allow-empty-db to start with an empty one"
        )
    log("no database yet; the app creates a fresh one")


def ensure_backup(app: App) -> None:
    """Backups run whenever the settings are complete and the DB exists (also after a migration)."""
    db = app.db_path
    if app.backup != "litestream" or db is None or not db.exists():
        return
    unit = f"litestream@{app.name}"
    if not systemctl("is-active", "--quiet", unit):
        log(f"{unit} is not running; starting it")
        if not systemctl("start", unit):
            log(f"warning: {unit} did not start; backups are off (journalctl -u {unit})")


def snapshot_db(app: App) -> bool:
    """Lets a rollback undo a migration the old binary won't accept."""
    db = app.db_path
    if db is None or not db.exists() or not shutil.which("sqlite3"):
        return False
    if app.snapshot.exists():
        app.snapshot.unlink()
    if as_app(app, ["sqlite3", str(db), f".backup '{app.snapshot}'"]):
        log(f"database snapshot: {app.snapshot}")
        return True
    log("warning: database snapshot failed; continuing without it")
    return False


def sqlite_ok(app: App, path: Path) -> bool:
    if not shutil.which("sqlite3"):
        return True
    drop = ["setpriv", f"--reuid={app.name}", f"--regid={app.name}", "--init-groups", "--"]
    cmd = [*drop, "sqlite3", str(path), "PRAGMA integrity_check"]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return res.returncode == 0 and res.stdout.strip() == "ok"


def stopped(unit: str) -> bool:
    return systemctl("stop", unit) and not systemctl("is-active", "--quiet", unit)


def restore_snapshot(app: App) -> bool:
    """Swap the pre-deploy snapshot in. The failed DB is kept; nothing is overwritten in place."""
    db = app.db_path
    assert db is not None
    units = [app.name] + ([f"litestream@{app.name}"] if app.backup == "litestream" else [])
    if not all(stopped(u) for u in units):
        log("could not stop the app and its backups; not touching the database")
        return False
    tmp = db.with_name(f".{db.name}.restore")
    shutil.copyfile(app.snapshot, tmp)
    command(["chown", f"{app.name}:{app.name}", str(tmp)])
    tmp.chmod(0o640)
    if not sqlite_ok(app, tmp):
        tmp.unlink()
        log("the snapshot fails its integrity check; not using it")
        return False
    kept = app.root / "backups" / f"failed-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    kept.mkdir(parents=True, exist_ok=True)
    for side in (db, Path(f"{db}-wal"), Path(f"{db}-shm")):
        if side.exists():
            side.rename(kept / side.name)
    tmp.replace(db)
    log(f"restored the snapshot; the failed database is in {kept}")
    if app.backup == "litestream":
        systemctl("start", f"litestream@{app.name}")
    return restart(app)


def missing_settings(app: App, app_env: dict[str, str], token: str) -> list[str]:
    missing = [] if token else [f"GITHUB_TOKEN ({app.deploy_env})"]
    return missing + [f"{k} ({app.app_env})" for k in app.required_keys if not app_env.get(k)]


def show_journal(app: App) -> None:
    log(f"last 30 lines of the {app.name} service log:")
    journal = ["journalctl", "-u", app.name, "-n", "30", "--no-pager", "-o", "cat"]
    res = subprocess.run(journal, capture_output=True, text=True, check=False)
    for line in res.stdout.splitlines():
        log(f"  | {line}")


def restart(app: App) -> bool:
    """Clears systemd's start limit first, so a crash-looping release can't block a rollback."""
    if app.kind != "binary":
        return True
    systemctl("reset-failed", app.name)
    if systemctl("restart", app.name):
        return True
    log(f"systemctl restart {app.name} failed")
    return False


def live(app: App) -> bool:
    return restart(app) and health_ok(app)


def deploy(app: App, force: bool, allow_empty: bool) -> None:
    global _tag
    step("check settings")
    if not app.deploy_env.exists():
        die(f"missing {app.deploy_env}; run pd-setup app")
    app_env, deploy_env = read_kv(app.app_env), read_kv(app.deploy_env)
    missing = missing_settings(app, app_env, deploy_env.get("GITHUB_TOKEN", ""))
    if missing:
        stop(f"not deploying: fill in {', '.join(missing)}", NEEDS_USER)
    ensure_backup(app)

    gh = GitHub(app.repo, deploy_env["GITHUB_TOKEN"])
    step("ask GitHub")
    release = gh.latest()
    tag, previous = release.tag, current_tag(app)
    app.releases.mkdir(exist_ok=True)

    if tag == previous and not (force and is_bad(app, tag)):
        # DB moved aside for a manual restore.
        db = app.db_path
        stopped_without_db = app.kind == "binary" and db and not db.exists()
        if stopped_without_db and not systemctl("is-active", "--quiet", app.name):
            step("database")
            restore_if_missing(app, app_env, allow_empty)
            if not live(app):
                die(f"{app.name} is unhealthy after the database restore")
        log(f"up to date ({tag})")
        return
    if is_bad(app, tag) and not force:
        log(f"latest release {tag} is marked bad; waiting for a newer one (--force retries it)")
        return

    _tag = tag
    step("download")
    log(f"new release {tag} (current: {previous or 'none'})")
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=app.releases) as tmp:
        publish(app, assemble(app, gh, release, Path(tmp)))

    step("database")
    restore_if_missing(app, app_env, allow_empty)
    have_snapshot = snapshot_db(app)

    step("switch")
    switch_to(app, tag)
    log(f"switched current -> releases/{tag}")
    step("health check")
    if live(app):
        mark_deployed(app, tag)
        log(f"deployed {tag}")
        record(f"DEPLOYED {tag} (previous: {previous or 'none'})")
        prune(app, keep_tag=tag)
        ensure_backup(app)
        return

    if app.kind == "binary":
        show_journal(app)
    append(app.bad_list, tag)
    if previous is None or not (app.releases / previous).is_dir():
        step("undo")
        if app.kind == "binary":
            systemctl("stop", app.name)
        app.current.unlink()
        die(
            "failed its health check and there is no earlier release: nothing is live. "
            "Fix it, then deploy --force"
        )

    step("rollback")
    log(f"rolling back to {previous}")
    switch_to(app, previous)
    if live(app):
        die(f"failed its health check; rolled back to {previous}, which is healthy")

    # The old binary may refuse a DB the new one migrated. Restore the snapshot.
    if have_snapshot and app.snapshot.exists():
        log(f"{previous} is unhealthy too; restoring the pre-deploy database snapshot")
        if restore_snapshot(app) and health_ok(app):
            die(f"failed its health check; rolled back to {previous} + pre-deploy DB snapshot")

    die(
        f"failed its health check, and {previous} is unhealthy too: the site is DOWN. "
        f"Check: journalctl -u {app.name} -n 100"
    )


def rollback(app: App, to: str | None) -> None:
    global _tag
    step("rollback")
    now = current_tag(app)
    if to is not None:
        target_dir = app.releases / to
        inside = target_dir.resolve().parent == app.releases.resolve()
        if not safe_name(to) or not inside or not target_dir.is_dir():
            die(f"no release {to!r} in {app.releases}")
        target = to
    else:
        older = [
            d.name
            for d in release_dirs(app)
            if d.name != now and not is_bad(app, d.name) and (d / DEPLOYED_MARK).exists()
        ]
        if not older:
            die("no earlier release that was ever live; give one with --to")
        target = older[0]
    if target == now:
        log(f"already on {target}")
        return
    _tag = target
    log(f"rolling back {now or 'none'} -> {target}")
    switch_to(app, target)
    step("health check")
    if live(app):
        mark_deployed(app, target)
        if now:
            append(app.bad_list, now)  # so the timer doesn't redeploy it
        record(f"ROLLBACK to {target} (from {now or 'none'}; marked bad)")
        log(f"rolled back to {target}; {now} is marked bad (deploy --force to retry it)")
        return
    if now:
        log(f"{target} is unhealthy; switching back to {now}")
        switch_to(app, now)
        restart(app)
    die(f"rollback target {target} failed its health check; back on {now or 'none'}")


def restart_checked(app: App) -> None:
    step("restart")
    if app.kind != "binary":
        die("static apps have no service to restart")
    step("health check")
    if not live(app):
        show_journal(app)
        die(f"{app.name} is unhealthy after the restart")
    log(f"restarted {app.name}")


def main(argv: list[str] | None = None) -> None:
    global _history
    parser = argparse.ArgumentParser(
        prog="pd-deploy", description=__doc__.splitlines()[0], allow_abbrev=False
    )
    parser.add_argument("app")
    sub = parser.add_subparsers(dest="action")
    d = sub.add_parser("deploy", help="deploy the latest release (default)", allow_abbrev=False)
    d.add_argument("--force", action="store_true", help="retry even a tag marked bad")
    d.add_argument(
        "--allow-empty-db",
        action="store_true",
        help="start with an empty DB if none can be restored",
    )
    r = sub.add_parser(
        "rollback", help="go back to the newest earlier live release", allow_abbrev=False
    )
    r.add_argument("--to", help="a specific release tag")
    sub.add_parser("restart", help="restart the service and check its health", allow_abbrev=False)
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        sys.exit(1 if e.code == 2 else e.code)  # 2 means "needs the user" here, not a usage error

    os.umask(0o022)
    app = load_app(args.app)
    _history = app.history
    # pd-deploy@.service makes this its RuntimeDirectory, kept between runs.
    lock_path = under_prefix(f"/run/pd-deploy-{app.name}/lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            stop("another deploy is running; skipping")
        try:
            if args.action == "rollback":
                rollback(app, args.to)
            elif args.action == "restart":
                restart_checked(app)
            else:
                deploy(
                    app,
                    force=getattr(args, "force", False),
                    allow_empty=getattr(args, "allow_empty_db", False),
                )
        except SystemExit:
            raise
        except Exception as e:
            for line in traceback.format_exc().splitlines():
                log(f"  | {line}")
            die(f"unexpected {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
