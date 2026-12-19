"""pd_deploy.py end to end against stubs: run as a script, check files, exit codes, history."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SERVER, FakeApp, FakeGitHub, standard_stubs, web_tar

BIN = b"\x7fELF fake binary "
WEB = {"index.html": b"<h1>hi</h1>", "app.js": b"console.log(1)"}


class DeployTest(unittest.TestCase):
    unhealthy: set[str]

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.prefix = Path(self.tmp.name)
        self.bin = self.prefix / "stubbin"
        standard_stubs(self.bin)
        self.stub_log = self.prefix / "stub.log"
        self.state = self.prefix / "unit-state"
        self.state.mkdir()
        self.gh = FakeGitHub()
        self.root = self.prefix / "srv/demo"
        (self.root / "data").mkdir(parents=True)
        (self.root / "backups").mkdir()
        self.unhealthy = set()
        self.fake_app = FakeApp(self.root / "current", lambda tag: tag in self.unhealthy)
        self.extra_env: dict[str, str] = {}
        self.conf(
            KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", WEB_ASSET="demo-web.tgz"
        )
        (self.root / "deploy.env").write_text("GITHUB_TOKEN=tok\n")
        (self.root / "demo.env").write_text("API_KEY=x\n")

    def tearDown(self) -> None:
        self.gh.close()
        self.fake_app.close()
        self.tmp.cleanup()

    def conf(self, **values: str) -> None:
        base = {"PORT": str(self.fake_app.port), "HEALTH_TIMEOUT": "2"}
        base.update(values)
        path = self.prefix / "etc/prod-deploy/demo.conf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"{k}={v}\n" for k, v in base.items()))

    def publish(self, tag: str, binary: bytes = BIN) -> None:
        self.gh.publish(tag, {"demo-linux": binary + tag.encode(), "demo-web.tgz": web_tar(WEB)})

    def run_deploy(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "PD_PREFIX": str(self.prefix),
            "PD_GITHUB_API": self.gh.url,
            "STUB_LOG": str(self.stub_log),
            "STUB_STATE": str(self.state),
            **self.extra_env,
        }
        cmd = [sys.executable, str(SERVER / "pd_deploy.py"), "demo", *args]
        return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)

    def stub_calls(self) -> str:
        return self.stub_log.read_text() if self.stub_log.exists() else ""

    def current(self) -> str:
        return os.readlink(self.root / "current")

    def history(self) -> str:
        path = self.root / "deploy-history.log"
        return path.read_text() if path.exists() else ""

    def bad(self) -> list[str]:
        path = self.root / "bad-releases"
        return path.read_text().split() if path.exists() else []

    # --- deploy

    def test_first_deploy_installs_binary_and_web(self) -> None:
        self.publish("t1")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), "releases/t1")
        self.assertEqual((self.root / "releases/t1/demo").read_bytes(), BIN + b"t1")
        self.assertTrue(os.access(self.root / "releases/t1/demo", os.X_OK))
        self.assertEqual((self.root / "releases/t1/web/index.html").read_bytes(), WEB["index.html"])
        self.assertIn("DEPLOYED t1 (previous: none)", self.history())
        self.assertIn("systemctl restart demo", self.stub_calls())

    def test_up_to_date_does_nothing(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.stub_log.write_text("")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 0)
        self.assertIn("up to date (t1)", r.stdout)
        self.assertNotIn("restart", self.stub_calls())

    def test_missing_settings_exit_2_and_no_download(self) -> None:
        self.conf(
            KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", REQUIRED_KEYS="API_KEY SECRET"
        )
        self.publish("t1")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 2)
        self.assertIn("not deploying: fill in SECRET", r.stdout)
        self.assertEqual(self.gh.requests, [])

    def test_missing_github_token_exit_2(self) -> None:
        (self.root / "deploy.env").write_text("GITHUB_TOKEN=\n")
        self.publish("t1")
        self.assertEqual(self.run_deploy().returncode, 2)

    def test_bad_checksum_marks_bad_and_keeps_current(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.publish("t2")
        # Corrupt the binary but not its checksum.
        latest = self.gh.latest
        assert latest is not None
        first_id = latest["assets"][0]["id"]  # type: ignore[index]
        self.gh.blobs[first_id] = b"tampered"
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("sha256 mismatch", r.stdout)
        self.assertEqual(self.current(), "releases/t1")
        self.assertIn("t2", self.bad())
        self.assertIn("ERROR t2 during 'download'", self.history())
        # The timer doesn't retry a bad tag...
        r = self.run_deploy()
        self.assertEqual(r.returncode, 0)
        self.assertIn("marked bad", r.stdout)

    def test_release_without_checksums_waits(self) -> None:
        self.gh.publish("t1", {"demo-linux": BIN}, with_sums=False)
        r = self.run_deploy()
        self.assertEqual(r.returncode, 0)
        self.assertIn("will retry", r.stdout)
        self.assertFalse((self.root / "current").exists())

    def test_unhealthy_release_rolls_back(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.unhealthy.add("t2")
        self.publish("t2")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("rolled back to t1, which is healthy", r.stdout)
        self.assertEqual(self.current(), "releases/t1")
        self.assertIn("t2", self.bad())
        self.assertIn("app log line", r.stdout)  # journal shown

    def test_force_retries_bad_tag(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.unhealthy.add("t2")
        self.publish("t2")
        self.run_deploy()
        self.unhealthy.clear()
        r = self.run_deploy("deploy", "--force")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.current(), "releases/t2")

    def test_first_release_unhealthy_leaves_nothing_live_and_force_retries(self) -> None:
        self.unhealthy.add("t1")
        self.publish("t1")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("nothing is live", r.stdout)
        self.assertFalse((self.root / "current").is_symlink())
        self.assertIn("systemctl stop demo", self.stub_calls())
        # The timer doesn't call it "up to date"; --force really retries.
        self.assertIn("marked bad", self.run_deploy().stdout)
        self.unhealthy.clear()
        r = self.run_deploy("deploy", "--force")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.current(), "releases/t1")

    def test_both_unhealthy_restores_db_snapshot(self) -> None:
        self.conf(KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", DB="demo.db")
        self.publish("t1")
        db = self.root / "data/demo.db"
        db.write_text("v1 schema")
        self.run_deploy()
        self.unhealthy.update({"t1", "t2"})
        self.publish("t2")
        db.write_text("v1 schema")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("restoring the pre-deploy database snapshot", r.stdout)
        self.assertIn("site is DOWN", r.stdout)
        kept = list((self.root / "backups").glob("failed-*/demo.db"))
        self.assertEqual(len(kept), 1, "the failed database is kept, not overwritten")

    def test_snapshot_restore_needs_the_app_stopped(self) -> None:
        self.conf(KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", DB="demo.db")
        self.publish("t1")
        db = self.root / "data/demo.db"
        db.write_text("live data")
        self.run_deploy()
        self.unhealthy.update({"t1", "t2"})
        self.publish("t2")
        self.extra_env["FAIL_STOP"] = "1"
        r = self.run_deploy()
        self.assertIn("not touching the database", r.stdout)
        self.assertEqual(db.read_text(), "live data")
        self.assertEqual(list((self.root / "backups").glob("failed-*")), [])

    def test_corrupt_snapshot_is_not_used(self) -> None:
        self.conf(KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", DB="demo.db")
        self.publish("t1")
        db = self.root / "data/demo.db"
        db.write_text("corrupt")  # the snapshot copies this
        self.run_deploy()
        self.unhealthy.update({"t1", "t2"})
        self.publish("t2")
        r = self.run_deploy()
        self.assertIn("fails its integrity check", r.stdout)
        self.assertEqual(db.read_text(), "corrupt")

    def test_failed_restart_counts_as_unhealthy(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.publish("t2")
        self.extra_env["FAIL_RESTART"] = "1"
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("systemctl restart demo failed", r.stdout)
        self.assertIn("t2", self.bad())
        self.assertNotIn("DEPLOYED t2", self.history())

    def test_restart_clears_start_limit(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.assertIn("systemctl reset-failed demo", self.stub_calls())

    def test_half_downloaded_release_is_never_a_rollback_target(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.publish("t2")
        self.run_deploy()
        # t3's web bundle is missing from GitHub: the download dies after the binary.
        self.publish("t3")
        del self.gh.blobs[self.gh.ids["demo-web.tgz"]]
        self.assertEqual(self.run_deploy().returncode, 1)
        self.assertFalse((self.root / "releases/t3").exists(), "nothing half-built in releases/")
        r = self.run_deploy("rollback")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.current(), "releases/t1")

    def test_prunes_old_releases(self) -> None:
        self.conf(KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", KEEP_RELEASES="2")
        for i in range(1, 5):
            self.publish(f"t{i}")
            self.assertEqual(self.run_deploy().returncode, 0)
            os.utime(self.root / f"releases/t{i}", (i * 1000, i * 1000))
        left = sorted(
            p.name for p in (self.root / "releases").iterdir() if not p.name.startswith(".")
        )
        self.assertEqual(left, ["t3", "t4"])

    def test_bad_tag_name_refused(self) -> None:
        self.gh.publish("../evil", {"demo-linux": BIN})
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("unexpected release tag", r.stdout)

    def test_unsafe_tar_refused(self) -> None:
        import io
        import tarfile

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("../escape.txt")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        self.gh.publish("t1", {"demo-linux": BIN, "demo-web.tgz": buf.getvalue()})
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.root / "releases/escape.txt").exists())
        self.assertFalse((self.prefix / "srv/escape.txt").exists())

    # --- database restore

    def backup_settings(self) -> None:
        (self.root / "demo.env").write_text(
            "LITESTREAM_BUCKET=b\nLITESTREAM_ENDPOINT=https://e\n"
            "LITESTREAM_ACCESS_KEY_ID=id\nLITESTREAM_SECRET_ACCESS_KEY=SECRET\n"
        )

    def test_backup_needs_litestream_settings(self) -> None:
        self.conf(
            KIND="binary",
            REPO="me/demo",
            BINARY_ASSET="demo-linux",
            DB="demo.db",
            BACKUP="litestream",
        )
        self.publish("t1")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 2)
        self.assertIn("LITESTREAM_SECRET_ACCESS_KEY", r.stdout)

    def test_restores_db_from_backup_when_missing(self) -> None:
        self.conf(
            KIND="binary",
            REPO="me/demo",
            BINARY_ASSET="demo-linux",
            DB="demo.db",
            BACKUP="litestream",
        )
        self.extra_env["FAKE_REPLICA"] = "1"
        self.backup_settings()
        self.publish("t1")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual((self.root / "data/demo.db").read_text(), "restored\n")
        self.assertIn("RESTORED demo.db", self.history())
        log = self.stub_calls()
        self.assertIn("systemctl stop litestream@demo", log)
        self.assertNotIn("SECRET", log)  # secrets never in argv

    def test_failed_restore_stops_before_switching(self) -> None:
        self.conf(
            KIND="binary",
            REPO="me/demo",
            BINARY_ASSET="demo-linux",
            DB="demo.db",
            BACKUP="litestream",
        )
        self.extra_env["FAKE_RESTORE_FAILS"] = "1"
        self.backup_settings()
        self.publish("t1")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("litestream restore failed", r.stdout)
        self.assertFalse((self.root / "current").exists())

    def test_missing_db_on_a_live_app_stops_instead_of_starting_empty(self) -> None:
        self.conf(KIND="binary", REPO="me/demo", BINARY_ASSET="demo-linux", DB="demo.db")
        db = self.root / "data/demo.db"
        db.write_text("data")
        self.publish("t1")
        self.run_deploy()
        db.unlink()
        self.publish("t2")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("has been live before", r.stdout)
        self.assertEqual(self.current(), "releases/t1")
        r = self.run_deploy("deploy", "--allow-empty-db")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_empty_replica_on_a_live_app_stops(self) -> None:
        self.conf(
            KIND="binary",
            REPO="me/demo",
            BINARY_ASSET="demo-linux",
            DB="demo.db",
            BACKUP="litestream",
        )
        self.backup_settings()
        db = self.root / "data/demo.db"
        db.write_text("data")
        self.publish("t1")
        self.run_deploy()
        db.unlink()  # and FAKE_REPLICA isn't set: the bucket is empty
        self.publish("t2")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("has been live before", r.stdout)

    def test_backups_started_when_settings_complete(self) -> None:
        self.conf(
            KIND="binary",
            REPO="me/demo",
            BINARY_ASSET="demo-linux",
            DB="demo.db",
            BACKUP="litestream",
        )
        self.backup_settings()
        (self.root / "data/demo.db").write_text("existing data")  # e.g. a migrated app
        (self.state / "stopped-litestream@demo").touch()
        self.publish("t1")
        self.run_deploy()
        self.stub_log.write_text("")
        self.run_deploy()  # up to date, but backups are checked every run
        (self.state / "stopped-litestream@demo").touch()
        r = self.run_deploy()
        self.assertIn("litestream@demo is not running; starting it", r.stdout)
        self.assertFalse((self.state / "stopped-litestream@demo").exists())

    # --- rollback and restart

    def test_rollback_to_previous_marks_current_bad(self) -> None:
        for tag in ("t1", "t2"):
            self.publish(tag)
            self.run_deploy()
        os.utime(self.root / "releases/t1", (1000, 1000))
        r = self.run_deploy("rollback")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.current(), "releases/t1")
        self.assertIn("t2", self.bad())
        self.assertIn("ROLLBACK to t1", self.history())

    def test_rollback_to_dot_dot_refused(self) -> None:
        self.publish("t1")
        self.run_deploy()
        for tag in ("..", "."):
            r = self.run_deploy("rollback", "--to", tag)
            self.assertEqual(r.returncode, 1)
        self.assertEqual(self.current(), "releases/t1")

    def test_rollback_skips_releases_never_live(self) -> None:
        self.publish("t1")
        self.run_deploy()
        (self.root / "releases/t0").mkdir()  # e.g. copied in by hand, never deployed
        r = self.run_deploy("rollback")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ever live", r.stdout)

    def test_rollback_to_unknown_tag_fails(self) -> None:
        self.publish("t1")
        self.run_deploy()
        r = self.run_deploy("rollback", "--to", "nope")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.current(), "releases/t1")

    def test_rollback_to_unhealthy_switches_back(self) -> None:
        for tag in ("t1", "t2"):
            self.publish(tag)
            self.run_deploy()
        self.unhealthy.add("t1")
        r = self.run_deploy("rollback", "--to", "t1")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.current(), "releases/t2")

    def test_restart_checks_health(self) -> None:
        self.publish("t1")
        self.run_deploy()
        self.assertEqual(self.run_deploy("restart").returncode, 0)
        self.unhealthy.add("t1")
        self.assertEqual(self.run_deploy("restart").returncode, 1)

    # --- static sites and config

    def test_static_site(self) -> None:
        self.conf(KIND="static", REPO="me/site", WEB_ASSET="site.tgz")
        self.gh.publish("s1", {"site.tgz": web_tar(WEB)})
        r = self.run_deploy()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual((self.root / "current/web/index.html").read_bytes(), WEB["index.html"])
        self.assertNotIn("restart", self.stub_calls())

    def test_bad_config_fails_clearly(self) -> None:
        self.conf(KIND="docker", REPO="me/demo")
        r = self.run_deploy()
        self.assertEqual(r.returncode, 1)
        self.assertIn("KIND must be binary or static", r.stdout)

    def test_abbreviated_flags_refused(self) -> None:
        self.publish("t1")
        r = self.run_deploy("deploy", "--f")
        self.assertEqual(r.returncode, 1)  # a usage error, not exit 2 ("needs the user")
        self.assertIn("unrecognized arguments", r.stderr)

    def test_bad_app_name_refused(self) -> None:
        env = {**os.environ, "PD_PREFIX": str(self.prefix)}
        cmd = [sys.executable, str(SERVER / "pd_deploy.py"), "../etc"]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("bad app name", r.stdout)


if __name__ == "__main__":
    unittest.main()
