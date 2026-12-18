# ABOUTME: Verifies the image-controlled *arr and SABnzbd entrypoint contracts.

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from quadletgen.parser import load_service


REPO = Path(__file__).resolve().parents[1]
ENTRYPOINT_ROOT = REPO / "overlay-root/usr/share/nas"
SAB_HELPER = ENTRYPOINT_ROOT / "sabnzbd/ensure-host-whitelist.py"
SAB_HOSTNAMES = "sabnzbd.i.samhclark.com,sabnzbd.krun"
SAB_IMAGE = load_service(REPO / "quadlets/sabnzbd.toml").container.image
CA_FILTER_SERVICES = ("sonarr", "bazarr", "sabnzbd")
CA_FIXTURE = REPO / "tests/fixtures/ca-bundle-with-emudhra.pem"
BLOCKED_FINGERPRINTS = {
    "40f6af0346a99aa1cd1d555a4e9cce62c7f9634603ee406615833dc8c8d00367",
    "125609aa301da0a249b97a8239cb6a34216f44dcac9f3954b14292f2e8c8608f",
    "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b",
    "bc4d809b15189d78db3e1d8cf4f9726a795da1643ca5f1358e1ddb0edc0d7eb3",
}


def _host_helper_available() -> bool:
    if os.geteuid() != 1000 or os.getegid() != 1000:
        return False
    try:
        import configobj  # noqa: F401
    except ImportError:
        return False
    return True


def _image_helper_available() -> bool:
    podman = shutil.which("podman")
    if podman is None:
        return False
    result = subprocess.run(
        [podman, "image", "exists", SAB_IMAGE],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


HELPER_RUNNER = (
    "host" if _host_helper_available() else "image" if _image_helper_available() else None
)


SERVICES = {
    "sonarr": {
        "script": ENTRYPOINT_ROOT / "sonarr/sonarr-entrypoint.sh",
        "command": "/app/sonarr/bin/Sonarr -nobrowser -data=/config",
    },
    "radarr": {
        "script": ENTRYPOINT_ROOT / "radarr/radarr-entrypoint.sh",
        "command": "/app/radarr/bin/Radarr -nobrowser -data=/config",
    },
    "prowlarr": {
        "script": ENTRYPOINT_ROOT / "prowlarr/prowlarr-entrypoint.sh",
        "command": "/app/prowlarr/bin/Prowlarr -nobrowser -data=/config",
    },
}

class ArrEntrypointContractTests(unittest.TestCase):
    def setUp(self):
        if self._testMethodName.startswith("test_sabnzbd_helper") and HELPER_RUNNER is None:
            self.skipTest(
                "ConfigObj is unavailable and the pinned SAB image is not local; "
                "run the opt-in image smoke with the image available"
            )

    def test_dotnet_adapters_have_the_required_identity_and_command_contract(self):
        for service, contract in SERVICES.items():
            with self.subTest(service=service):
                script = contract["script"].read_text()
                mode = contract["script"].stat().st_mode

                self.assertTrue(mode & stat.S_IXUSR)
                self.assertIn("set -euo pipefail", script)
                self.assertIn("umask 002", script)
                self.assertNotIn("groupmod", script)
                self.assertNotIn("usermod", script)
                self.assertIn("exec s6-setuidgid 1000:1000", script)
                self.assertIn("expected root or 1000:1000", script)
                self.assertIn(contract["command"], script)
                self.assertIn('"$@"', script)
                self.assertNotIn("temp_dir", script)
                self.assertNotIn("/run/", script)
                self.assertNotIn("mkdir", script)
                self.assertNotIn("chown", script)
                self.assertNotIn("chown -R", script)

    def test_sabnzbd_has_the_family_selection_and_no_temp_directory(self):
        script = (
            ENTRYPOINT_ROOT / "sabnzbd/sabnzbd-entrypoint.sh"
        ).read_text()

        self.assertIn("if [[ -e /proc/net/if_inet6 ]]; then", script)
        self.assertIn('readonly family="::"', script)
        self.assertIn('readonly family="0.0.0.0"', script)
        self.assertIn(
            "python3 /app/sabnzbd/SABnzbd.py --config-file /config",
            script,
        )
        self.assertIn('--server "${family}" --console "$@"', script)
        self.assertIn("umask 002", script)
        self.assertNotIn("umask 022", script)
        self.assertIn("ensure-host-whitelist.py", script)
        self.assertNotIn("mkdir", script)
        self.assertNotIn("chown", script)

    def test_root_mode_handoffs_numerically_without_mutating_run(self):
        for service, contract in SERVICES.items():
            with self.subTest(service=service):
                log, result = self._run_with_fake_root_commands(
                    contract["script"],
                    uid="0",
                    gid="0",
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("groupmod", log)
                self.assertNotIn("usermod", log)
                expected_command = (
                    str(contract["script"])
                    if service == "sonarr"
                    else contract["command"]
                )
                self.assertIn(
                    f"s6-setuidgid 1000:1000 {expected_command} --test-flag value",
                    log,
                )
                self.assertNotIn("mkdir", log)
                self.assertNotIn("chown", log)
                self.assertNotIn("chown -R", log)

    def test_sabnzbd_root_mode_uses_the_host_ipv6_family_signal(self):
        script = ENTRYPOINT_ROOT / "sabnzbd/sabnzbd-entrypoint.sh"
        log, result = self._run_with_fake_root_commands(
            script,
            uid="0",
            gid="0",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            f"s6-setuidgid 1000:1000 {script} --test-flag value",
            log,
        )

    def test_sabnzbd_helper_creates_config_with_required_hostnames(self):
        result, content, mode = self._run_sab_helper(None)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            content,
            "[misc]\n"
            "host_whitelist = sabnzbd.i.samhclark.com, sabnzbd.krun\n"
            "permissions = 2770\n",
        )
        self.assertEqual(mode, 0o600)

    def test_sabnzbd_helper_preserves_existing_entries(self):
        result, content, _ = self._run_sab_helper(
            "# keep this comment\n__version__ = 16\n[misc]\n"
            "host_whitelist = nas,\n"
            "description = \"\"\"line one\nline two\n\"\"\"\n"
            "note = value # keep this comment\n"
            "[servers]\n[[provider]]\nname = retained\n"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# keep this comment", content)
        self.assertIn("__version__ = 16", content)
        self.assertIn(
            "host_whitelist = nas, sabnzbd.i.samhclark.com, sabnzbd.krun", content
        )
        self.assertIn("permissions = 2770", content)
        self.assertIn("description = '''line one", content)
        self.assertIn("line two", content)
        self.assertIn("# keep this comment", content)
        self.assertIn("[servers]", content)
        self.assertIn("[[provider]]", content)
        self.assertIn("name = retained", content)

    def test_sabnzbd_helper_is_idempotent_and_preserves_metadata(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "sabnzbd.ini"
            config.write_text(
                "__version__ = 16\n"
                "[misc]\nhost_whitelist = nas,sabnzbd.krun\n"
                "[servers]\n[[provider]]\nname = provider\n"
            )
            config.chmod(0o640)
            first = self._invoke_sab_helper(config)
            first_mtime = config.stat().st_mtime_ns
            second = self._invoke_sab_helper(config)

            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn(
                "host_whitelist = nas, sabnzbd.krun, sabnzbd.i.samhclark.com",
                config.read_text(),
            )
            self.assertIn("permissions = 2770", config.read_text())
            self.assertIn("__version__ = 16", config.read_text())
            self.assertIn("[[provider]]", config.read_text())
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o640)
            self.assertEqual(config.stat().st_mtime_ns, first_mtime)

    def test_sabnzbd_helper_replaces_restrictive_completed_permissions(self):
        result, content, _ = self._run_sab_helper(
            "[misc]\nhost_whitelist = nas\npermissions = 0700\n"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("host_whitelist = nas, sabnzbd.i.samhclark.com, sabnzbd.krun", content)
        self.assertIn("permissions = 2770", content)
        self.assertNotIn("permissions = 0700", content)

    def test_sabnzbd_helper_rejects_malformed_config_without_replacing_it(self):
        result, content, _ = self._run_sab_helper(
            "[misc]\nthis is not an assignment\n"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot parse", result.stderr)
        self.assertEqual(content, "[misc]\nthis is not an assignment\n")

    def test_sabnzbd_helper_updates_backup_without_creating_main(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            config = directory / "sabnzbd.ini"
            backup = directory / "sabnzbd.ini.bak"
            backup.write_text(
                "__version__ = 16\n[misc]\nhost_whitelist = nas,\n"
                "[servers]\n[[provider]]\nname = retained\n"
            )
            backup.chmod(0o640)
            result = self._invoke_sab_helper(config)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(config.exists())
            self.assertIn(
                "host_whitelist = nas, sabnzbd.i.samhclark.com, sabnzbd.krun",
                backup.read_text(),
            )
            self.assertIn("[[provider]]", backup.read_text())
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o640)

    def test_sabnzbd_helper_rejects_symlink_without_replacing_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            target = directory / "real.ini"
            target.write_text("[misc]\nhost_whitelist = nas\n")
            config = directory / "sabnzbd.ini"
            config.symlink_to(target)
            result = self._invoke_sab_helper(config)

            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(target.read_text(), "[misc]\nhost_whitelist = nas\n")

    def test_sabnzbd_helper_rejects_malformed_backup_without_replacing_it(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            config = directory / "sabnzbd.ini"
            backup = directory / "sabnzbd.ini.bak"
            original = "[misc]\nthis is not an assignment\n"
            backup.write_text(original)
            result = self._invoke_sab_helper(config)

            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(config.exists())
            self.assertEqual(backup.read_text(), original)

    def test_unexpected_identity_is_rejected_before_launch(self):
        script = ENTRYPOINT_ROOT / "sonarr/sonarr-entrypoint.sh"
        log, result = self._run_with_fake_root_commands(
            script,
            uid="1234",
            gid="1234",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported effective identity 1234:1234", result.stderr)
        self.assertEqual(log, "")

    def test_uid_1000_with_the_wrong_gid_is_rejected(self):
        script = ENTRYPOINT_ROOT / "radarr/radarr-entrypoint.sh"
        log, result = self._run_with_fake_root_commands(
            script,
            uid="1000",
            gid="1001",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UID 1000 requires GID 1000", result.stderr)
        self.assertEqual(log, "")

    @staticmethod
    def _run_with_fake_root_commands(
        script: Path,
        *,
        uid: str,
        gid: str,
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            fake_bin = temp / "bin"
            fake_bin.mkdir()
            log_path = temp / "commands.log"

            (fake_bin / "id").write_text(
                "#!/usr/bin/env bash\n"
                'case "$1" in\n'
                f'    -u) printf "%s\\n" "{uid}" ;;\n'
                f'    -g) printf "%s\\n" "{gid}" ;;\n'
                "esac\n"
            )
            (fake_bin / "mkdir").write_text(
                "#!/usr/bin/env bash\n"
                f'printf "mkdir %s\\n" "$*" >> "{log_path}"\n'
            )
            (fake_bin / "chown").write_text(
                "#!/usr/bin/env bash\n"
                f'printf "chown %s\\n" "$*" >> "{log_path}"\n'
            )
            (fake_bin / "s6-setuidgid").write_text(
                "#!/usr/bin/env bash\n"
                f'printf "s6-setuidgid %s\\n" "$*" >> "{log_path}"\n'
            )
            for command in fake_bin.iterdir():
                command.chmod(0o755)

            environment = os.environ.copy()
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"

            result = subprocess.run(
                [str(script), "--test-flag", "value"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            log = log_path.read_text() if log_path.exists() else ""
            return log, result

    @staticmethod
    def _invoke_sab_helper(config: Path) -> subprocess.CompletedProcess[str]:
        environment = os.environ.copy()
        environment["NAS_SABNZBD_ALLOWED_HOSTNAMES"] = SAB_HOSTNAMES
        if HELPER_RUNNER == "host":
            command = ["python3", str(SAB_HELPER), str(config)]
        else:
            helper_copy = config.parent / ".ensure-host-whitelist.py"
            shutil.copy2(SAB_HELPER, helper_copy)
            podman = shutil.which("podman")
            assert podman is not None
            command = [
                podman,
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--user=1000:1000",
                "--userns=keep-id:uid=1000,gid=1000",
                "--env",
                f"NAS_SABNZBD_ALLOWED_HOSTNAMES={SAB_HOSTNAMES}",
                "--volume",
                f"{config.parent}:/test:rw,Z",
                "--entrypoint",
                "python3",
                SAB_IMAGE,
                "/test/.ensure-host-whitelist.py",
                f"/test/{config.name}",
            ]
        return subprocess.run(
            command,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def _run_sab_helper(
        self,
        initial: str | None,
    ) -> tuple[subprocess.CompletedProcess[str], str, int]:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "sabnzbd.ini"
            if initial is not None:
                config.write_text(initial)
            result = self._invoke_sab_helper(config)
            content = config.read_text()
            mode = stat.S_IMODE(config.stat().st_mode)
            return result, content, mode


class CaTrustFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which("go") is None:
            raise unittest.SkipTest("Go is required to build the CA validator")
        assets = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.helper = assets / "filter-ca-bundle.sh"
        shutil.copy2(ENTRYPOINT_ROOT / "sonarr/filter-ca-bundle.sh", cls.helper)
        subprocess.run(
            [
                "go", "build", "-o", str(assets / "validate-ca-certificate"),
                str(REPO / "containers/validate-ca-certificate/main.go"),
            ],
            env={**os.environ, "CGO_ENABLED": "0", "GOTOOLCHAIN": "local", "GOPROXY": "off"},
            check=True,
        )

    def test_filter_helpers_are_identical_executable_and_cover_emudhra_names(self):
        helpers = [
            ENTRYPOINT_ROOT / service / "filter-ca-bundle.sh"
            for service in CA_FILTER_SERVICES
        ]
        contents = {helper.read_text() for helper in helpers}
        self.assertEqual(len(contents), 1)
        for helper in helpers:
            with self.subTest(helper=helper):
                self.assertTrue(stat.S_IMODE(helper.stat().st_mode) & 0o100)
        script = helpers[0].read_text()
        for fingerprint in BLOCKED_FINGERPRINTS:
            self.assertIn(fingerprint, script)
        self.assertIn("emSign|eMudhra", script)
        self.assertNotIn("grep -q", script)

    def test_entrypoints_wire_filtered_system_and_certifi_bundles(self):
        sonarr = (ENTRYPOINT_ROOT / "sonarr/sonarr-entrypoint.sh").read_text()
        for token in (
            "/usr/share/nas/sonarr/filter-ca-bundle.sh",
            "/etc/ssl/certs/ca-certificates.crt",
            "SSL_CERT_FILE=",
            "SSL_CERT_DIR=",
        ):
            self.assertIn(token, sonarr)

        overrides = []
        for service in ("bazarr", "sabnzbd"):
            with self.subTest(service=service):
                entrypoint = (
                    ENTRYPOINT_ROOT / service / f"{service}-entrypoint.sh"
                ).read_text()
                sitecustomize = (
                    ENTRYPOINT_ROOT / service / "sitecustomize.py"
                ).read_text()
                overrides.append(sitecustomize)
                for token in (
                    f"/usr/share/nas/{service}/filter-ca-bundle.sh",
                    "/etc/ssl/certs/ca-certificates.crt",
                    "certifi_source=",
                    "SSL_CERT_FILE=",
                    "SSL_CERT_DIR=",
                    "REQUESTS_CA_BUNDLE=",
                    "CURL_CA_BUNDLE=",
                    "NAS_FILTERED_CERTIFI_BUNDLE=",
                    f'PYTHONPATH="/usr/share/nas/{service}',
                ):
                    self.assertIn(token, entrypoint)
        self.assertEqual(len(set(overrides)), 1)
        self.assertIn("certifi.core", overrides[0])
        self.assertIn("pip._vendor.certifi.core", overrides[0])

    def test_filter_helper_removes_all_emudhra_certificates_and_is_idempotent(self):
        helper = self.helper
        with tempfile.TemporaryDirectory() as tmp:
            filtered = Path(tmp) / "filtered.pem"
            second = Path(tmp) / "second.pem"
            result = subprocess.run(
                [str(helper), str(CA_FIXTURE), str(filtered)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            hashes = self._certificate_hashes(filtered)
            self.assertEqual(len(hashes), 1)
            self.assertTrue(hashes.isdisjoint(BLOCKED_FINGERPRINTS))
            self.assertIn("Unaffected test root", filtered.read_text())
            self.assertNotIn("emSign", filtered.read_text())
            self.assertNotIn("eMudhra", filtered.read_text())

            repeat = subprocess.run(
                [str(helper), str(filtered), str(second)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(repeat.returncode, 0, repeat.stderr)
            self.assertEqual(filtered.read_bytes(), second.read_bytes())

    def test_filter_helper_fails_closed_on_invalid_bundles(self):
        helper = self.helper
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = CA_FIXTURE.read_text()
            cases = {
                "missing": None,
                "truncated": "-----BEGIN CERTIFICATE-----\nZm9v\n",
                "empty": "",
                "empty_certificate": (
                    "-----BEGIN CERTIFICATE-----\n"
                    "-----END CERTIFICATE-----\n"
                    f"{valid}"
                ),
                "invalid_der": (
                    f"{valid}\n"
                    "-----BEGIN CERTIFICATE-----\n"
                    "Zm9v\n"
                    "-----END CERTIFICATE-----\n"
                ),
            }
            for name, content in cases.items():
                with self.subTest(case=name):
                    source = root / f"{name}.pem"
                    output = root / f"{name}.out"
                    if content is not None:
                        source.write_text(content)
                    result = subprocess.run(
                        [str(helper), str(source), str(output)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("CA filter:", result.stderr)

    def test_sitecustomize_redirects_certifi_for_installed_packages(self):
        script = ENTRYPOINT_ROOT / "bazarr/sitecustomize.py"
        helper = self.helper
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "filtered.pem"
            filtered = subprocess.run(
                [str(helper), str(CA_FIXTURE), str(bundle)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(filtered.returncode, 0, filtered.stderr)
            fake = root / "site"
            certifi = fake / "certifi"
            certifi.mkdir(parents=True)
            (certifi / "__init__.py").write_text(
                "from .core import contents, where\n"
                "__version__ = 'test'\n"
            )
            (certifi / "core.py").write_text(
                "def where():\n    return '/original/certifi.pem'\n"
                "def contents():\n    return 'original'\n"
            )
            vendor = fake / "pip/_vendor/certifi"
            vendor.mkdir(parents=True)
            (fake / "pip/__init__.py").write_text("")
            (fake / "pip/_vendor/__init__.py").write_text("")
            (vendor / "__init__.py").write_text(
                "from .core import contents, where\n"
                "__version__ = 'test'\n"
            )
            (vendor / "core.py").write_text(
                "def where():\n    return '/original/vendor.pem'\n"
                "def contents():\n    return 'original vendor'\n"
            )
            environment = os.environ.copy()
            environment["NAS_FILTERED_CERTIFI_BUNDLE"] = str(bundle)
            environment["PYTHONPATH"] = f"{fake}:{script.parent}"
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            code = (
                "import os\n"
                "from pathlib import Path\n"
                "import certifi, certifi.core\n"
                "import pip._vendor.certifi, pip._vendor.certifi.core\n"
                "bundle = Path(os.environ['NAS_FILTERED_CERTIFI_BUNDLE'])\n"
                "contents = bundle.read_text(encoding='ascii')\n"
                "for module in (certifi, certifi.core, "
                "pip._vendor.certifi, pip._vendor.certifi.core):\n"
                "    assert module.where() == str(bundle), module.__name__\n"
                "    assert module.contents() == contents, module.__name__\n"
            )
            result = subprocess.run(
                [sys.executable, "-c", code],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    @staticmethod
    def _certificate_hashes(path: Path) -> set[str]:
        hashes = set()
        for match in re.finditer(
            rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
            path.read_bytes(),
            re.DOTALL,
        ):
            der = base64.b64decode(b"".join(match.group(0).splitlines()[1:-1]))
            hashes.add(hashlib.sha256(der).hexdigest())
        return hashes
