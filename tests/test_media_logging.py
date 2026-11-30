# ABOUTME: Verifies the configured-not-deployed media automation logging slice.

from __future__ import annotations

import stat
import tomllib
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]


class MediaLoggingTests(unittest.TestCase):
    def test_servarr_services_use_clef_console_json(self):
        for service in ("sonarr", "radarr", "prowlarr"):
            with self.subTest(service=service):
                config = self._load(service)
                container = config["container"]
                self.assertEqual(
                    container["environment"][f"{service.upper()}__LOG__CONSOLEFORMAT"], "Clef"
                )
                # The source declaration remains image-controlled and the
                # adapter still launches the binary directly, which emits its
                # console target while retaining the application's file logs.
                adapter = (
                    REPO
                    / "overlay-root"
                    / "usr/share/nas"
                    / service
                    / f"{service}-entrypoint.sh"
                )
                self.assertTrue(stat.S_IMODE(adapter.stat().st_mode) & 0o100)
                self.assertIn(f"/app/{service}/bin/", adapter.read_text())
                self.assertNotIn("disable-file-log", adapter.read_text())

    def test_sabnzbd_forces_console_without_disabling_its_file_log(self):
        adapter = (
            REPO / "overlay-root/usr/share/nas/sabnzbd/sabnzbd-entrypoint.sh"
        )
        script = adapter.read_text()
        self.assertIn('--server "${family}" --console "$@"', script)
        self.assertNotIn("--disable-file-log", script)

    @staticmethod
    def _load(service: str) -> dict:
        with (REPO / "quadlets" / f"{service}.toml").open("rb") as stream:
            return tomllib.load(stream)


if __name__ == "__main__":
    unittest.main()
