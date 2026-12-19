"""pd_doctor.py: the report, problems, and that values never appear."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SERVER, write_stub


class DoctorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.prefix = Path(self.tmp.name)
        self.bin = self.prefix / "stubbin"
        self.bin.mkdir()
        # systemctl is-active UNIT -> $STATE_<unit with non-alnum as _>, default active
        write_stub(
            self.bin,
            "systemctl",
            'v="STATE_${2//[^a-zA-Z0-9]/_}"; echo "${!v:-active}"',
        )
        conf = self.prefix / "etc/prod-deploy/demo.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text(
            "APP=demo\nKIND=binary\nDOMAIN=demo.example.com\nREQUIRED_KEYS=API_KEY\n"
            "DB=demo.db\nBACKUP=litestream\n"
        )
        self.root = self.prefix / "srv/demo"
        (self.root / "releases/t1").mkdir(parents=True)
        (self.root / "current").symlink_to("releases/t1")
        (self.root / "demo.env").write_text(
            "API_KEY=super-secret-value\nOPTIONAL=\nLITESTREAM_BUCKET=b\nLITESTREAM_ENDPOINT=e\n"
            "LITESTREAM_ACCESS_KEY_ID=i\nLITESTREAM_SECRET_ACCESS_KEY=s\n"
        )
        (self.root / "deploy.env").write_text("GITHUB_TOKEN=ghp_secret\n")
        (self.root / "deploy-history.log").write_text(
            "2026-01-01T00:00:00Z DEPLOYED t1 (previous: none)\n"
        )
        self.states: dict[str, str] = {}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_doctor(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "PD_PREFIX": str(self.prefix),
            "STUB_LOG": str(self.prefix / "stub.log"),
            **{f"STATE_{k}": v for k, v in self.states.items()},
        }
        cmd = [sys.executable, str(SERVER / "pd_doctor.py"), *args]
        return subprocess.run(cmd, env=env, capture_output=True, text=True)

    def test_healthy_box(self) -> None:
        r = self.run_doctor("--json")
        report = json.loads(r.stdout)
        app = report["apps"][0]
        self.assertEqual(
            (app["name"], app["current"], app["service"], app["backup"]),
            ("demo", "t1", "active", "active"),
        )
        self.assertEqual(app["problems"], [])
        self.assertEqual(r.returncode, 1 if report["problems"] else 0)  # disk depends on the Mac
        self.assertNotIn("super-secret-value", r.stdout)
        self.assertNotIn("ghp_secret", r.stdout)

    def test_problems(self) -> None:
        self.states = {
            "demo": "failed",
            "pd_deploy_demo_timer": "inactive",
            "litestream_demo": "inactive",
        }
        (self.root / "demo.env").write_text("API_KEY=\n")
        (self.root / "deploy-history.log").write_text("2026 ERROR t2 during 'download': boom\n")
        r = self.run_doctor("--json", "demo")
        self.assertEqual(r.returncode, 1)
        problems = "\n".join(json.loads(r.stdout)["apps"][0]["problems"])
        for expected in (
            "service is failed",
            "deploy timer is inactive",
            "backups",
            "last deploy failed",
            "API_KEY",
        ):
            self.assertIn(expected, problems)
        self.assertNotIn("OPTIONAL", problems)

    def test_keys(self) -> None:
        r = self.run_doctor("keys", "demo", "--json")
        states = json.loads(r.stdout)
        self.assertEqual(states["API_KEY"], "set")
        self.assertEqual(states["OPTIONAL"], "empty")
        self.assertEqual(states["GITHUB_TOKEN"], "set")
        self.assertEqual(r.returncode, 0)  # OPTIONAL isn't required
        self.assertNotIn("super-secret-value", r.stdout)

    def test_unreadable_deploy_env_is_unknown(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        (self.root / "deploy.env").chmod(0o000)
        r = self.run_doctor("keys", "demo", "--json")
        self.assertEqual(json.loads(r.stdout)["GITHUB_TOKEN"], "unknown")

    def test_bad_app_name(self) -> None:
        self.assertEqual(self.run_doctor("../x").returncode, 1)


if __name__ == "__main__":
    unittest.main()
