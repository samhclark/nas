"""Exercise account repair without modifying host accounts or subordinate IDs."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "overlay-root/usr/local/bin/nas-ensure-service-account.sh"


class ServiceAccountHelperTests(unittest.TestCase):
    def test_repairs_subids_and_retries_failed_manager_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = root / "bin"
            commands.mkdir()
            log = root / "commands"
            script = root / "helper.sh"
            script.write_text(
                HELPER.read_text().replace('/etc/subuid', str(root / 'subuid'))
                .replace('/etc/subgid', str(root / 'subgid'))
            )
            (root / "subuid").write_text("_nas_test:42:65536\n")
            (root / "subgid").write_text("")
            stubs = {
                "getent": '''case "$1" in
  passwd) echo '_nas_test:x:51999:51999::/var/home/_nas_test:/sbin/nologin' ;;
  shadow) echo '_nas_test:*:1:0:99999:7:::' ;;
esac''',
                "chage": 'echo "chage $*" >> "$ACCOUNT_TEST_LOG"',
                "usermod": 'echo "usermod $*" >> "$ACCOUNT_TEST_LOG"',
                "systemctl": 'echo "systemctl $*" >> "$ACCOUNT_TEST_LOG"',
            }
            for name, body in stubs.items():
                path = commands / name
                path.write_text(f"#!/bin/bash\n{body}\n")
                path.chmod(0o755)
            env = dict(os.environ, PATH=f"{commands}:{os.environ['PATH']}", ACCOUNT_TEST_LOG=str(log))
            args = ["bash", str(script), "_nas_test", "51999", "519990000", "65536", "52000"]
            for _ in range(2):
                subprocess.run(args, env=env, check=True, capture_output=True, text=True)
            self.assertEqual((root / "subuid").read_text(), "_nas_test:42:65536\n")
            self.assertEqual(
                (root / "subgid").read_text(),
                "_nas_test:519990000:65536\n_nas_test:52000:1\n",
            )
            calls = log.read_text()
            self.assertEqual(calls.count("systemctl reset-failed user@51999.service"), 2)
            self.assertEqual(calls.count("systemctl start user@51999.service"), 2)
            self.assertNotIn("usermod", calls)

    def test_rejects_invalid_arguments_before_account_lookup(self):
        result = subprocess.run(
            [str(HELPER), "_nas_test", "51999", "519990000", "65536", "bad"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("Invalid supplemental GID", result.stderr)


if __name__ == "__main__":
    unittest.main()
