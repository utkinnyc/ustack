"""pd_setup.py: config parsing, generated files, env merging, env-set, and dry runs."""

from __future__ import annotations

import os
import pwd
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import SERVER

sys.path.insert(0, str(SERVER))
import pd_setup

BINARY_CONF = """\
APP=demo
KIND=binary
DOMAIN=demo.example.com
REPO=me/demo
PORT=8787
BINARY_ASSET=demo-x86_64-linux
WEB_ASSET=demo-web.tar.gz
API_PATHS=/v1/* /health
DB=demo.db
BACKUP=litestream
JIT=yes
MEMORY_MAX=2560M
KILL_SIGNAL=SIGINT
"""
STATIC_CONF = """\
APP=site
KIND=static
DOMAIN=example.com
REPO=me/site
WEB_ASSET=site.tar.gz
REDIRECT_FROM=www.example.com
"""


class ConfTest(unittest.TestCase):
    def parse(self, text: str) -> pd_setup.AppConf:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.conf"
            path.write_text(text)
            return pd_setup.parse_conf(path)

    def test_binary(self) -> None:
        a = self.parse(BINARY_CONF)
        self.assertEqual(
            (a.name, a.kind, a.port, a.backup, a.jit), ("demo", "binary", 8787, "litestream", True)
        )
        self.assertTrue(a.spa)

    def test_static_defaults(self) -> None:
        a = self.parse(STATIC_CONF)
        self.assertEqual(
            (a.kind, a.port, a.spa, a.redirect_from), ("static", 0, False, ["www.example.com"])
        )

    def test_rejects(self) -> None:
        bad = {
            "APP=Demo": "APP=",
            "KIND=docker": "KIND=",
            "DOMAIN=localhost": "DOMAIN=",
            "PORT=x": "PORT=",
            "BACKUP=s3": "BACKUP must be",
            "DB=../x.db": "DB=",
            "DB=..": "DB=",
            "BINARY_ASSET=..": "BINARY_ASSET=",
            "WEB_ASSET=.": "WEB_ASSET=",
            "APP=caddy": "system account",
            "APP=www-data": "system account",
            "APP=systemd-x": "system account",
            "API_PATHS=/v1/*; rm": "API_PATHS=",
        }
        for line, message in bad.items():
            key = line.split("=")[0]
            text = (
                "\n".join(ln for ln in BINARY_CONF.splitlines() if not ln.startswith(f"{key}="))
                + f"\n{line}\n"
            )
            with self.subTest(line=line), self.assertRaises(ValueError) as cm:
                self.parse(text)
            self.assertIn(message, str(cm.exception))

    def test_litestream_needs_db(self) -> None:
        text = BINARY_CONF.replace("DB=demo.db\n", "")
        with self.assertRaises(ValueError):
            self.parse(text)


class GeneratedFilesTest(unittest.TestCase):
    def setUp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "b.conf").write_text(BINARY_CONF)
            (Path(tmp) / "s.conf").write_text(STATIC_CONF)
            self.binary = pd_setup.parse_conf(Path(tmp) / "b.conf")
            self.static = pd_setup.parse_conf(Path(tmp) / "s.conf")

    def test_service_hardening_and_jit(self) -> None:
        unit = pd_setup.app_service(self.binary)
        self.assertIn("User=demo", unit)
        self.assertIn("ExecStart=/srv/demo/current/demo", unit)
        self.assertIn("ConditionPathExists=/srv/demo/current/demo", unit)
        self.assertIn("ReadWritePaths=/srv/demo/data /srv/demo/home", unit)
        self.assertIn("MemoryMax=2560M", unit)
        self.assertIn("KillSignal=SIGINT", unit)
        self.assertNotIn("MemoryDenyWriteExecute=yes", unit)
        no_jit = pd_setup.app_service(
            self.binary.__class__(**{**self.binary.__dict__, "jit": False})
        )
        self.assertIn("MemoryDenyWriteExecute=yes", no_jit)

    def test_caddy_binary_with_web(self) -> None:
        site = pd_setup.caddy_site(self.binary)
        self.assertIn("demo.example.com {", site)
        self.assertIn("@api path /v1/* /health", site)
        self.assertIn("reverse_proxy 127.0.0.1:8787", site)
        self.assertIn("root * /srv/demo/current/web", site)
        self.assertIn("try_files {path} /index.html", site)
        self.assertIn("max_size 10MB", site)
        self.assertEqual(site.count("{"), site.count("}"))

    def test_caddy_static_with_extra_and_redirect(self) -> None:
        site = pd_setup.caddy_site(self.static, "handle /c {\n\trespond 204\n}\n")
        self.assertIn("\thandle /c {\n\t\trespond 204\n\t}", site)
        self.assertIn("file_server", site)
        self.assertNotIn("reverse_proxy", site)
        self.assertNotIn("try_files", site)
        self.assertIn("www.example.com {\n\tredir https://example.com{uri} permanent\n}", site)
        self.assertEqual(site.count("{"), site.count("}"))

    def test_litestream_yml(self) -> None:
        yml = pd_setup.litestream_yml(self.binary)
        self.assertIn("path: /srv/demo/data/demo.db", yml)
        self.assertIn("bucket: ${LITESTREAM_BUCKET}", yml)
        self.assertNotIn("SECRET", yml.replace("LITESTREAM_SECRET_ACCESS_KEY", ""))

    def test_env_template_adds_backup_keys_once(self) -> None:
        text = pd_setup.app_env_template(self.binary, "HOST=__DOMAIN__\nLITESTREAM_BUCKET=b\n")
        self.assertIn("HOST=demo.example.com", text)
        self.assertEqual(text.count("LITESTREAM_BUCKET="), 1)
        self.assertIn("LITESTREAM_SECRET_ACCESS_KEY=\n", text)


class EnvTest(unittest.TestCase):
    def test_merge_keeps_values_and_adds_new_keys(self) -> None:
        text, added = pd_setup.merge_env("A=filled\n", "A=\nB=__RANDOM__\n# comment\n", "r4nd")
        self.assertEqual(added, ["B"])
        self.assertIn("A=filled", text)
        self.assertIn("B=r4nd", text)
        self.assertNotIn("A=\n", text)

    def test_merge_new_file(self) -> None:
        text, added = pd_setup.merge_env(None, "A=\n", "r")
        self.assertEqual((text, added), ("A=\n", []))

    def test_set_key(self) -> None:
        self.assertEqual(pd_setup.set_key("A=1\nB=2\n", "B", "x\\1"), "A=1\nB=x\\1\n")
        self.assertEqual(pd_setup.set_key("A=1\n", "C", "3"), "A=1\nC=3\n")
        self.assertEqual(pd_setup.set_key("A=1\n\n", "C", "3"), "A=1\nC=3\n")

    def test_set_key_replaces_every_copy(self) -> None:
        # read_kv keeps the last copy, so a stale duplicate would win over the new value.
        text = "# c\nB=old\nA=1\n  B=older\n"
        self.assertEqual(pd_setup.set_key(text, "B", "new"), "# c\nB=new\nA=1\n")
        self.assertEqual(pd_setup.read_kv_text(pd_setup.set_key(text, "B", "new"))["B"], "new")

    def test_ssh_key_lines(self) -> None:
        good = (
            "ssh-ed25519 AAAAC3Nza me@mac\n",
            '# old\nfrom="1.2.3.4" ecdsa-sha2-nistp256 AAAAE2V x\n',
            "sk-ssh-ed25519@openssh.com AAAAGnNr x\n",
        )
        bad = ("\n", "# ssh-ed25519 AAAAC3Nza commented out\n", "hello\n", "ssh-ed25519\n")
        for text in good:
            self.assertTrue(pd_setup.has_ssh_key(text), text)
        for text in bad:
            self.assertFalse(pd_setup.has_ssh_key(text), text)

    def test_sshd_ports(self) -> None:
        self.assertEqual(
            pd_setup.sshd_ports("port 2222\nport 22\naddressfamily any\n"), ["22", "2222"]
        )
        self.assertEqual(pd_setup.sshd_ports("passwordauthentication no\n"), [])

    def test_replace_file_is_private_until_renamed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "x.env"
            dest.write_text("old")
            seen: list[int] = []
            real_fchmod = os.fchmod

            def spy(fd: int, mode: int) -> None:
                seen.append(os.fstat(fd).st_mode & 0o777)
                real_fchmod(fd, mode)

            with mock.patch.object(os, "fchmod", side_effect=spy):
                pd_setup.replace_file(dest, "new", os.getuid(), os.getgid(), 0o640)
            self.assertEqual(seen, [0o600])  # created private, before any content
            self.assertEqual((dest.read_text(), dest.stat().st_mode & 0o777), ("new", 0o640))
            self.assertEqual([x.name for x in Path(tmp).iterdir()], ["x.env"])

    def run_env_set(self, prefix: Path, *args: str, value: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PD_PREFIX": str(prefix)}
        cmd = [sys.executable, str(SERVER / "pd_setup.py"), "env-set", *args]
        return subprocess.run(cmd, input=value, env=env, capture_output=True, text=True)

    @unittest.skipIf(os.geteuid() == 0, "checks the non-root refusal")
    def test_env_set_needs_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_env_set(Path(tmp), "demo", "API_KEY", value="v\n")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("sudo", r.stderr)

    def test_env_set_writes_value_not_echoed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            root = prefix / "srv/demo"
            root.mkdir(parents=True)
            (root / "demo.env").write_text("API_KEY=\nOTHER=keep\n")
            (root / "demo.env").chmod(0o640)
            (root / "deploy.env").write_text("GITHUB_TOKEN=\n")
            old_dry, old_prefix = pd_setup._dry, pd_setup.PREFIX
            pd_setup.PREFIX = prefix
            try:
                import io
                from contextlib import redirect_stdout

                for key, value, file in (
                    ("API_KEY", "s3cret", "demo.env"),
                    ("GITHUB_TOKEN", "tok", "deploy.env"),
                ):
                    sys.stdin = io.StringIO(value + "\n")
                    out = io.StringIO()
                    pd_setup._dry = True  # no log file under the real /var/log
                    with redirect_stdout(out):
                        pd_setup.env_set("demo", key)
                    self.assertNotIn(value, out.getvalue())
                    self.assertIn(f"{key}={value}", (root / file).read_text())
                self.assertIn("OTHER=keep", (root / "demo.env").read_text())
                self.assertEqual((root / "demo.env").stat().st_mode & 0o777, 0o640)
            finally:
                sys.stdin = sys.__stdin__
                pd_setup._dry, pd_setup.PREFIX = old_dry, old_prefix

    def test_env_set_rejects_bad_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_env_set(Path(tmp), "demo", "bad-key", value="v\n")
            self.assertNotEqual(r.returncode, 0)


class DryRunTest(unittest.TestCase):
    def run_setup(self, *args: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "PD_PREFIX": tmp}
            cmd = [sys.executable, str(SERVER / "pd_setup.py"), *args, "--dry-run"]
            r = subprocess.run(cmd, env=env, capture_output=True, text=True)
            self.assertEqual(list(Path(tmp).iterdir()), [], "a dry run must not write files")
            return r

    def test_server(self) -> None:
        r = self.run_setup("server", "--alloy")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout
        order = [
            "apt-get update",
            "sshd -t",
            "ufw --force enable",
            "swapon /swapfile",
            "caddy",
            "/usr/local/sbin/pd-deploy",
            "pd-deploy@.timer",
            "apt-get install -y alloy",
        ]
        positions = [out.index(x) for x in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("dry run: nothing changes", out)

    def test_app(self) -> None:
        with tempfile.TemporaryDirectory() as kit:
            (Path(kit) / "app.conf").write_text(BINARY_CONF)
            (Path(kit) / "demo.env.template").write_text("API_KEY=\n")
            r = self.run_setup("app", kit)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for expected in (
            "write /etc/prod-deploy/demo.conf",
            "useradd --system --home-dir /srv/demo/home",
            "write /srv/demo/demo.env (640 root:demo)",
            "write /srv/demo/deploy.env (600 root:root)",
            "write /etc/prod-deploy/demo.litestream.yml",
            "write /etc/systemd/system/demo.service",
            "systemctl enable --now pd-deploy@demo.timer",
            "write /etc/caddy/prod-deploy/demo.caddy",
            "caddy validate",
        ):
            self.assertIn(expected, r.stdout)

    def test_server_messages(self) -> None:
        out = self.run_setup("server").stdout
        self.assertLess(out.index("second SSH session"), out.index("apt-get update"))
        self.assertIn("fresh login works", out)
        self.assertIn("ufw allow 22/tcp", out)

    def test_app_starts_backups_only_when_ready(self) -> None:
        with tempfile.TemporaryDirectory() as kit:
            (Path(kit) / "app.conf").write_text(BINARY_CONF)
            out = self.run_setup("app", kit).stdout
        self.assertIn("backups start with the next deploy", out)

    def test_bad_flags_are_usage_errors_not_needs_you(self) -> None:
        r = subprocess.run(
            [sys.executable, str(SERVER / "pd_setup.py"), "server", "--dry"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 1)

    def test_app_bad_conf(self) -> None:
        with tempfile.TemporaryDirectory() as kit:
            (Path(kit) / "app.conf").write_text(BINARY_CONF.replace("KIND=binary", "KIND=vm"))
            r = self.run_setup("app", kit)
        self.assertEqual(r.returncode, 1)
        self.assertIn("KIND=", r.stdout)


class OldSetupTest(unittest.TestCase):
    """An app moved over from an older per-app kit: its old pieces must go first."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.prefix = Path(self.tmp.name)
        self.kit = self.prefix / "kit"
        self.kit.mkdir()
        (self.kit / "app.conf").write_text(BINARY_CONF)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def put(self, path: str, text: str) -> None:
        dest = self.prefix / path.lstrip("/")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)

    def found(self) -> list[str]:
        a = pd_setup.parse_conf(self.kit / "app.conf")
        with (
            mock.patch.object(pd_setup, "PREFIX", self.prefix),
            mock.patch.object(pd_setup, "CADDYFILE", self.prefix / "etc/caddy/Caddyfile"),
        ):
            return pd_setup.old_setup(a)

    def test_clean_box(self) -> None:
        self.put("/etc/caddy/Caddyfile", f"{{\n\temail x@y.z\n}}\n\n{pd_setup.CADDY_IMPORT}\n")
        self.assertEqual(self.found(), [])

    def test_each_old_piece(self) -> None:
        self.put("/etc/systemd/system/demo-deploy.timer", "")
        self.put(
            "/etc/caddy/Caddyfile",
            "import /home/me/demo/deploy/demo.caddy\ndemo.example.com {\n\trespond 200\n}\n",
        )
        self.put("/srv/demo/demo.env", "R2_BUCKET=b\nLITESTREAM_BUCKET=\n")
        found = "\n".join(self.found())
        for expected in (
            "systemctl disable --now demo-deploy.timer",
            "delete `import /home/me/demo/deploy/demo.caddy`",
            "site block for demo.example.com",
            "LITESTREAM_ACCESS_KEY_ID",
        ):
            self.assertIn(expected, found)

    def test_dry_run_reports_and_real_run_stops(self) -> None:
        self.put("/etc/systemd/system/demo-deploy.timer", "")
        env = {**os.environ, "PD_PREFIX": str(self.prefix)}
        cmd = [sys.executable, str(SERVER / "pd_setup.py"), "app", str(self.kit), "--dry-run"]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the real run stops until", r.stdout)
        self.assertIn("demo-deploy.timer", r.stdout)

    def test_name_taken_by_a_package_unit(self) -> None:
        self.put("/usr/lib/systemd/system/demo.service", "")
        a = pd_setup.parse_conf(self.kit / "app.conf")
        with (
            mock.patch.object(pd_setup, "PREFIX", self.prefix),
            mock.patch.object(pd_setup, "_dry", True),
            self.assertRaises(SystemExit),
        ):
            pd_setup.check_name_free(a)

    def test_name_taken_by_another_user(self) -> None:
        a = pd_setup.parse_conf(self.kit / "app.conf")
        other = mock.Mock(pw_dir="/home/demo")
        mine = mock.Mock(pw_dir="/srv/demo/home")
        with (
            mock.patch.object(pd_setup, "PREFIX", self.prefix),
            mock.patch.object(pd_setup, "_dry", True),
        ):
            with mock.patch.object(pwd, "getpwnam", return_value=mine):
                pd_setup.check_name_free(a)  # our own user from an earlier run: fine
            with (
                mock.patch.object(pwd, "getpwnam", return_value=other),
                self.assertRaises(SystemExit),
            ):
                pd_setup.check_name_free(a)


if __name__ == "__main__":
    unittest.main()
