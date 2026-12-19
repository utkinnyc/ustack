"""prod_deploy.py (the Mac CLI): refusals, exit codes, fixed remote commands, config, checks."""

from __future__ import annotations

import getpass
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import SCRIPTS, write_stub

sys.path.insert(0, str(SCRIPTS))
import prod_deploy as pd

DOCTOR_JSON = {
    "host": "box",
    "disk_used_pct": 40,
    "services": {"caddy": "active"},
    "problems": [],
    "apps": [
        {
            "name": "demo",
            "kind": "binary",
            "domain": "demo.example.com",
            "current": "t1",
            "service": "active",
            "timer": "active",
            "history": [],
            "problems": [],
        }
    ],
    "all_problems": [],
}


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.stub_log = self.dir / "stub.log"
        # Fake ssh: prints $FAKE_OUT, saves stdin, exits $FAKE_EXIT; stderr from $FAKE_ERR.
        # It knows two commands: mktemp (a preview folder) and the rsync check ($NO_RSYNC=1).
        write_stub(
            self.bin,
            "ssh",
            'case "$*" in\n'
            "  *mktemp*) echo prod-deploy-preview.Ab12; exit 0;;\n"
            '  *"command -v rsync"*) [ -n "${NO_RSYNC:-}" ] && exit 1; exit 0;;\n'
            "esac\n"
            'cat > "$STUB_STDIN"; printf "%s" "${FAKE_OUT:-}"; '
            'printf "%s" "${FAKE_ERR:-}" >&2; exit "${FAKE_EXIT:-0}"',
        )
        write_stub(self.bin, "rsync", "exit 0")
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "XDG_CONFIG_HOME": str(self.dir / "config"),
            "XDG_STATE_HOME": str(self.dir / "state"),
            "STUB_LOG": str(self.stub_log),
            "STUB_STDIN": str(self.dir / "stdin"),
            "PD_SSH": "myvps",
        }
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()
        for k in ("PD_SERVER_IP", "FAKE_OUT", "FAKE_EXIT", "FAKE_ERR", "NO_RSYNC"):
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pd.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def ssh_calls(self) -> list[str]:
        if not self.stub_log.exists():
            return []
        return [ln for ln in self.stub_log.read_text().splitlines() if ln.startswith("ssh ")]

    # --- safety

    def test_changing_verbs_refuse_without_yes_and_touch_nothing(self) -> None:
        for argv in (
            ["deploy", "demo"],
            ["rollback", "demo"],
            ["restart", "demo"],
            ["env", "set", "demo", "API_KEY"],
            ["setup", "server"],
        ):
            with self.subTest(argv=argv):
                code, out, _ = self.run_cli(*argv)
                self.assertEqual(code, pd.REFUSED)
                self.assertIn("Pass --yes", out)
        self.assertEqual(self.ssh_calls(), [])
        self.assertFalse(self.stub_log.exists() and "rsync" in self.stub_log.read_text())

    def test_abbreviated_flags_are_refused(self) -> None:
        for argv in (
            ["deploy", "demo", "--y"],
            ["rollback", "demo", "--ye"],
            ["restart", "demo", "--y"],
            ["env", "set", "demo", "API_KEY", "--y"],
            ["setup", "server", "--y"],
            ["setup", "app", "--dry"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, pd.FAILED)  # a usage error, never 2 ("needs you")
                self.assertIn("unrecognized arguments", err)
        self.assertEqual(self.ssh_calls(), [])

    def test_deploy_runs_one_fixed_command(self) -> None:
        code, _, _ = self.run_cli("deploy", "demo", "--yes", "--force")
        self.assertEqual(code, pd.OK)
        call = self.ssh_calls()[-1]
        self.assertIn("-o BatchMode=yes", call)
        self.assertTrue(
            call.endswith("myvps sudo -n /usr/local/sbin/pd-deploy demo deploy --force"), call
        )

    def test_bad_names_never_reach_ssh(self) -> None:
        for argv in (
            ["deploy", "demo;rm", "--yes"],
            ["logs", "../x"],
            ["rollback", "demo", "--to", "a b", "--yes"],
            ["env", "set", "demo", "bad-key", "--yes"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, pd.FAILED)
                self.assertIn("bad", err)
        self.assertEqual(self.ssh_calls(), [])

    def test_env_set_refuses_without_a_terminal(self) -> None:
        with mock.patch.object(sys, "stdin", io.StringIO("s3cret\n")):
            code, _, err = self.run_cli("env", "set", "demo", "API_KEY", "--yes")
        self.assertEqual(code, pd.NEEDS_YOU)
        self.assertIn("your own terminal", err)
        self.assertEqual(self.ssh_calls(), [])

    def test_env_set_refuses_when_echo_cant_be_turned_off(self) -> None:
        tty = mock.Mock()
        tty.isatty.return_value = True

        def echoing_getpass(prompt: str) -> str:
            warnings.warn("Can not control echo", getpass.GetPassWarning, stacklevel=2)
            return "s3cret"

        with (
            mock.patch.object(sys, "stdin", tty),
            mock.patch.object(getpass, "getpass", side_effect=echoing_getpass),
        ):
            code, _, err = self.run_cli("env", "set", "demo", "API_KEY", "--yes")
        self.assertEqual(code, pd.NEEDS_YOU)
        self.assertIn("echo off", err)
        self.assertEqual(self.ssh_calls(), [])

    def test_env_set_sends_value_on_stdin_not_argv(self) -> None:
        tty = mock.Mock()
        tty.isatty.return_value = True
        with (
            mock.patch.object(sys, "stdin", tty),
            mock.patch("getpass.getpass", return_value="s3cret"),
        ):
            code, _, _ = self.run_cli("env", "set", "demo", "API_KEY", "--yes")
        self.assertEqual(code, pd.OK)
        self.assertNotIn("s3cret", self.stub_log.read_text())
        self.assertEqual((self.dir / "stdin").read_text(), "s3cret\n")

    # --- exit codes and errors

    def test_deploy_needs_you_maps_to_2(self) -> None:
        os.environ["FAKE_EXIT"] = "2"
        code, _, _ = self.run_cli("deploy", "demo", "--yes")
        self.assertEqual(code, pd.NEEDS_YOU)

    def test_sudo_password_needed(self) -> None:
        os.environ.update(FAKE_EXIT="1", FAKE_ERR="sudo: a password is required\n")
        code, _, err = self.run_cli("restart", "demo", "--yes")
        self.assertEqual(code, pd.NEEDS_YOU)
        self.assertIn("ssh -t myvps sudo /usr/local/sbin/pd-deploy demo restart", err)

    def test_unreachable_server(self) -> None:
        os.environ.update(FAKE_EXIT="255", FAKE_ERR="ssh: connect to host: timed out\n")
        code, _, err = self.run_cli("status")
        self.assertEqual(code, pd.FAILED)
        self.assertIn("can't reach myvps", err)

    def test_tools_missing(self) -> None:
        os.environ["FAKE_EXIT"] = "127"
        code, _, err = self.run_cli("status")
        self.assertEqual(code, pd.NEEDS_YOU)
        self.assertIn("setup server", err)

    def test_no_ssh_alias(self) -> None:
        os.environ.pop("PD_SSH")
        code, _, err = self.run_cli("status")
        self.assertEqual(code, pd.NEEDS_YOU)
        self.assertIn("PD_SSH is not set", err)

    # --- read-only verbs

    def test_status_json(self) -> None:
        os.environ["FAKE_OUT"] = json.dumps(DOCTOR_JSON)
        code, out, _ = self.run_cli("status", "--json")
        self.assertEqual(code, pd.OK)
        self.assertEqual(json.loads(out)["apps"][0]["current"], "t1")

    def test_doctor_problems_exit_1(self) -> None:
        report = {**DOCTOR_JSON, "all_problems": ["demo: service is failed"]}
        os.environ["FAKE_OUT"] = json.dumps(report)
        code, out, _ = self.run_cli("doctor")
        self.assertEqual(code, pd.FAILED)
        self.assertIn("service is failed", out)

    def test_logs_command(self) -> None:
        self.run_cli("logs", "demo", "--unit", "deploy", "-n", "20", "--since", "1 hour ago")
        call = self.ssh_calls()[-1]
        self.assertIn(
            "journalctl -u pd-deploy@demo -n 20 --no-pager -o short-iso --since '1 hour ago'", call
        )

    # --- config and logging

    def test_config_precedence(self) -> None:
        cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "prod-deploy/config"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("PD_SSH=fromfile\nPD_SERVER_IP=203.0.113.7\n")
        self.assertEqual(pd.setting("PD_SSH"), ("myvps", "environment"))
        self.assertEqual(pd.setting("PD_SERVER_IP"), ("203.0.113.7", str(cfg)))
        os.environ.pop("PD_SSH")
        self.assertEqual(pd.setting("PD_SSH")[0], "fromfile")

    def test_every_run_is_logged(self) -> None:
        self.run_cli("deploy", "demo")
        entry = json.loads(
            (Path(os.environ["XDG_STATE_HOME"]) / "prod-deploy/log").read_text().splitlines()[-1]
        )
        self.assertEqual((entry["argv"], entry["exit"]), (["deploy", "demo"], pd.REFUSED))

    def test_log_is_private_and_skips_arguments_that_did_not_parse(self) -> None:
        self.run_cli("env", "set", "demo", "API_KEY", "s3cret-pasted-here")
        log = Path(os.environ["XDG_STATE_HOME"]) / "prod-deploy/log"
        self.assertNotIn("s3cret", log.read_text())
        entry = json.loads(log.read_text().splitlines()[-1])
        self.assertEqual((entry["argv"], entry["exit"]), (["env", "<unparsed>"], pd.FAILED))
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(log.parent.stat().st_mode & 0o777, 0o700)

    # --- check and dns (network functions stubbed)

    def check(
        self,
        conf: dict[str, str],
        resolved: list[str],
        responses: dict[str, tuple[int, dict[str, str]]],
        days: int | None,
    ) -> list[pd.Result]:
        def fake_get(url: str) -> tuple[int, dict[str, str]]:
            return responses.get(url, (0, {}))

        os.environ["PD_SERVER_IP"] = "203.0.113.7"
        with (
            mock.patch.object(pd, "resolve", return_value=resolved),
            mock.patch.object(pd, "https_get", side_effect=fake_get),
            mock.patch.object(pd, "cert_days_left", return_value=days),
        ):
            return pd.run_checks("demo", conf, 0, ["other.example.com"])

    def test_check_all_good(self) -> None:
        conf = {"DOMAIN": "demo.example.com", "CHECK_401": "/v1/me"}
        results = self.check(
            conf,
            ["203.0.113.7"],
            {
                "https://demo.example.com/health": (200, {}),
                "https://demo.example.com/v1/me": (401, {}),
                "https://other.example.com/": (200, {}),
            },
            80,
        )
        self.assertTrue(all(r.ok for r in results), results)
        self.assertEqual(
            [r.check for r in results],
            ["dns", "https", "health", "auth", "other:other.example.com"],
        )

    def test_check_failures(self) -> None:
        results = self.check({"DOMAIN": "demo.example.com"}, [], {}, None)
        failed = {r.check for r in results if not r.ok}
        self.assertEqual(failed, {"dns", "https", "health", "other:other.example.com"})

    def test_check_cloudflare_proxy_counts_as_ok(self) -> None:
        results = self.check(
            {"DOMAIN": "demo.example.com"},
            ["104.16.0.1"],
            {"https://demo.example.com/health": (200, {"cf-ray": "x"})},
            80,
        )
        self.assertTrue(results[0].ok)
        self.assertIn("proxied", results[0].detail)

    def test_check_cert_expiring(self) -> None:
        results = self.check(
            {"DOMAIN": "demo.example.com"},
            ["203.0.113.7"],
            {"https://demo.example.com/health": (200, {})},
            3,
        )
        self.assertFalse(next(r for r in results if r.check == "https").ok)

    def test_dns_records(self) -> None:
        os.environ["PD_SERVER_IP"] = "203.0.113.7"
        cwd = os.getcwd()
        os.chdir(self.dir)
        try:
            Path("deploy").mkdir()
            Path("deploy/app.conf").write_text(
                "APP=demo\nDOMAIN=example.com\nREDIRECT_FROM=www.example.com\n"
            )
            code, out, _ = self.run_cli("dns", "demo", "--json")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, pd.OK)
        names = [r["name"] for r in json.loads(out)]
        self.assertEqual(names, ["example.com", "www.example.com"])
        self.assertEqual(self.ssh_calls(), [])  # local app.conf, no server needed

    # --- new-app and setup

    def test_new_app_writes_valid_config(self) -> None:
        cwd = os.getcwd()
        os.chdir(self.dir)
        try:
            code, out, _ = self.run_cli(
                "new-app", "shop", "--domain", "shop.example.com", "--repo", "me/shop"
            )
            self.assertEqual(code, pd.OK, out)
            conf = Path("deploy/app.conf").read_text()
            self.assertIn("APP=shop", conf)
            self.assertIn("prod-deploy dns shop", out)
            self.assertIn(
                "ASSET: shop-x86_64-linux", Path(".github/workflows/release.yml").read_text()
            )
            # pd_setup accepts what new-app writes.
            sys.path.insert(0, str(SCRIPTS / "server"))
            import pd_setup

            self.assertEqual(pd_setup.parse_conf(Path("deploy/app.conf")).name, "shop")
            code, _, err = self.run_cli(
                "new-app", "shop", "--domain", "shop.example.com", "--repo", "me/shop"
            )
            self.assertEqual(code, pd.FAILED)
            self.assertIn("already there", err)
        finally:
            os.chdir(cwd)

    def test_new_static_app_parses(self) -> None:
        cwd = os.getcwd()
        os.chdir(self.dir)
        try:
            self.run_cli(
                "new-app",
                "site",
                "--domain",
                "example.com",
                "--repo",
                "me/site",
                "--kind",
                "static",
            )
            sys.path.insert(0, str(SCRIPTS / "server"))
            import pd_setup

            self.assertEqual(pd_setup.parse_conf(Path("deploy/app.conf")).kind, "static")
        finally:
            os.chdir(cwd)

    def test_setup_app_copies_kit_then_runs_setup(self) -> None:
        kit = self.dir / "deploy"
        kit.mkdir()
        (kit / "app.conf").write_text("APP=demo\n")
        code, _, _ = self.run_cli("setup", "app", str(kit), "--yes")
        self.assertEqual(code, pd.OK)
        log = self.stub_log.read_text()
        self.assertIn("prod-deploy-kit/server/", log)
        self.assertIn("prod-deploy-kit/apps/demo/", log)
        self.assertTrue(
            self.ssh_calls()[-1].endswith(
                "sudo -n python3 prod-deploy-kit/server/pd_setup.py app prod-deploy-kit/apps/demo"
            )
        )

    def test_setup_makes_the_folder_before_copying(self) -> None:
        self.run_cli("setup", "server", "--yes")
        lines = self.stub_log.read_text().splitlines()
        mkdir = next(i for i, ln in enumerate(lines) if "mkdir -p prod-deploy-kit/server" in ln)
        copy = next(i for i, ln in enumerate(lines) if ln.startswith("rsync "))
        self.assertLess(mkdir, copy)

    def test_setup_without_rsync_on_the_server_needs_you(self) -> None:
        os.environ["NO_RSYNC"] = "1"
        code, _, err = self.run_cli("setup", "server", "--yes")
        self.assertEqual(code, pd.NEEDS_YOU)
        self.assertIn("apt-get install -y rsync", err)
        self.assertNotIn("rsync -a", self.stub_log.read_text())

    def test_dry_run_leaves_the_real_kit_alone(self) -> None:
        kit = self.dir / "deploy"
        kit.mkdir()
        (kit / "app.conf").write_text("APP=demo\n")
        code, _, _ = self.run_cli("setup", "app", str(kit), "--dry-run")
        self.assertEqual(code, pd.OK)
        log = self.stub_log.read_text()
        self.assertNotIn("prod-deploy-kit", log)
        self.assertIn("myvps:prod-deploy-preview.Ab12/apps/demo/", log)
        calls = self.ssh_calls()
        self.assertTrue(
            calls[-2].endswith("pd_setup.py app prod-deploy-preview.Ab12/apps/demo --dry-run"),
            calls[-2],
        )
        self.assertTrue(calls[-1].endswith("rm -rf prod-deploy-preview.Ab12"), calls[-1])

    def test_dry_run_preview_is_removed_after_a_failure(self) -> None:
        os.environ["FAKE_EXIT"] = "1"
        code, _, _ = self.run_cli("setup", "server", "--dry-run")
        self.assertEqual(code, pd.FAILED)
        self.assertTrue(self.ssh_calls()[-1].endswith("rm -rf prod-deploy-preview.Ab12"))


class ScriptTest(unittest.TestCase):
    def test_runs_as_a_script_with_help(self) -> None:
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "prod_deploy.py"), "--help"],
            capture_output=True,
            text=True,
            env={**os.environ, "XDG_STATE_HOME": tempfile.gettempdir()},
        )
        self.assertEqual(r.returncode, 0)
        self.assertIn("Exit codes", r.stdout)


if __name__ == "__main__":
    unittest.main()
