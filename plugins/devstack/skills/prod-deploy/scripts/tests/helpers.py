"""Shared test fixtures: stub commands on PATH, a fake GitHub, a fake app server."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

SCRIPTS = Path(__file__).resolve().parents[1]
SERVER = SCRIPTS / "server"


def write_stub(bin_dir: Path, name: str, body: str) -> None:
    """A bash stub that logs its argv to $STUB_LOG, then runs body."""
    path = bin_dir / name
    path.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "$STUB_LOG"\n{body}\n')
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def standard_stubs(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    # Remembers stopped units in $STUB_STATE; FAIL_RESTART / FAIL_STOP=1 make those verbs fail.
    write_stub(
        bin_dir,
        "systemctl",
        'state="${STUB_STATE:-/tmp}"; verb="$1"; shift\n'
        'case "$verb" in\n'
        '  is-active) for u in "$@"; do [[ "$u" == --* ]] && continue;'
        ' [[ -e "$state/stopped-$u" ]] && exit 3; done; exit 0;;\n'
        '  stop) [[ "${FAIL_STOP:-0}" == 1 ]] && exit 1;'
        ' for u in "$@"; do touch "$state/stopped-$u"; done;;\n'
        '  start|restart) [[ "$verb" == restart && "${FAIL_RESTART:-0}" == 1 ]] && exit 1;'
        ' for u in "$@"; do rm -f "$state/stopped-$u"; done;;\n'
        "esac\n"
        "exit 0",
    )
    write_stub(bin_dir, "journalctl", 'echo "app log line"')
    write_stub(bin_dir, "chown", "exit 0")
    # setpriv --reuid=x --regid=x --init-groups -- cmd...
    write_stub(bin_dir, "setpriv", 'while [[ "$1" != "--" ]]; do shift; done; shift; exec "$@"')
    # sqlite3 DB ".backup 'PATH'" copies; sqlite3 DB "PRAGMA integrity_check" says ok
    # unless the file contains "corrupt".
    write_stub(
        bin_dir,
        "sqlite3",
        'if [[ "$2" == "PRAGMA integrity_check" ]]; then\n'
        '  grep -q corrupt "$1" && { echo "row 1 missing"; exit 0; }; echo ok; exit 0\n'
        "fi\n"
        'dest="${2#.backup \\\'}"; dest="${dest%\\\'}"; cp "$1" "$dest"',
    )
    # litestream restore ... -if-replica-exists DB: creates DB when $FAKE_REPLICA=1
    write_stub(
        bin_dir,
        "litestream",
        '[[ "${FAKE_RESTORE_FAILS:-0}" == 1 ]] && exit 1\n'
        'db="${@: -1}"; [[ "${FAKE_REPLICA:-0}" == 1 ]] && echo restored > "$db"; exit 0',
    )


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def web_tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeGitHub:
    """Serves /repos/<repo>/releases/latest and /releases/assets/<id>."""

    def __init__(self) -> None:
        self.latest: dict[str, object] | None = None
        self.blobs: dict[int, bytes] = {}
        self.ids: dict[str, int] = {}  # asset name -> id, for the latest release
        self.requests: list[str] = []
        self._next = 1
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                outer.requests.append(self.path)
                if self.path.endswith("/releases/latest") and outer.latest is not None:
                    body = json.dumps(outer.latest).encode()
                elif "/releases/assets/" in self.path:
                    blob = outer.blobs.get(int(self.path.rsplit("/", 1)[1]))
                    if blob is None:
                        self.send_error(404)
                        return
                    body = blob
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def publish(self, tag: str, assets: dict[str, bytes], with_sums: bool = True) -> None:
        listed: list[dict[str, object]] = []
        for name, data in assets.items():
            items = [(name, data)]
            if with_sums:
                items.append((f"{name}.sha256", f"{sha(data)}  {name}\n".encode()))
            for n, d in items:
                self.blobs[self._next] = d
                listed.append({"name": n, "id": self._next})
                self._next += 1
        self.latest = {"tag_name": tag, "assets": listed}
        self.ids = {str(a["name"]): int(str(a["id"])) for a in listed}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class FakeApp:
    """Answers /health with 200, unless unhealthy(current tag) says otherwise."""

    def __init__(self, current: Path, unhealthy: Callable[[str], bool]) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                tag = Path(os.readlink(current)).name if current.is_symlink() else ""
                code = 500 if unhealthy(tag) else 200
                self.send_response(code)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_port

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
