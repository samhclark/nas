# ABOUTME: Contracts for Mullvad post-quantum egress readiness and traffic monitoring.

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
OVERLAY = REPO / "overlay-root"
CONTAINERFILE = (REPO / "Containerfile").read_text()
COLLECTOR_PATH = OVERLAY / "usr/local/bin/mullvad-egress-metrics.sh"
COLLECTOR = COLLECTOR_PATH.read_text()
SERVICE = (
    OVERLAY / "etc/systemd/system/mullvad-egress-metrics.service"
).read_text()
TIMER = (
    OVERLAY / "etc/systemd/system/mullvad-egress-metrics.timer"
).read_text()
ALERTS = (OVERLAY / "usr/share/nas/vmalert/alert-rules.yml").read_text()
DASHBOARD_PATH = (
    OVERLAY / "usr/share/nas/grafana/dashboards/mullvad-egress.json"
)
DASHBOARD_TEXT = DASHBOARD_PATH.read_text()


class MullvadMonitoringTests(unittest.TestCase):
    def test_collector_uses_the_node_exporter_textfile_path(self):
        self.assertIn('PROM_FILE="${TEXTFILE_DIR}/mullvad_egress.prom"', COLLECTOR)
        self.assertIn(
            'TEXTFILE_DIR="/var/lib/prometheus/node-exporter"', COLLECTOR
        )
        self.assertIn("nas_egress_mullvad_ready", COLLECTOR)
        self.assertIn("nas_egress_mullvad_interface_up", COLLECTOR)
        self.assertIn("nas_egress_mullvad_handshake_age_seconds", COLLECTOR)
        self.assertIn("latest-handshakes", COLLECTOR)

    def test_units_are_enabled_and_run_as_root(self):
        self.assertIn("mullvad-egress-metrics.timer", CONTAINERFILE)
        self.assertIn(
            "ExecStart=/usr/local/bin/mullvad-egress-metrics.sh", SERVICE
        )
        self.assertIn("User=root", SERVICE)
        self.assertIn("OnUnitActiveSec=30s", TIMER)
        self.assertIn("WantedBy=timers.target", TIMER)

    def test_alerts_cover_readiness_and_stale_handshakes(self):
        self.assertIn("alert: MullvadEgressNotReady", ALERTS)
        self.assertIn(
            "absent(nas_egress_mullvad_ready) or nas_egress_mullvad_ready == 0",
            ALERTS,
        )
        self.assertIn("alert: MullvadHandshakeStale", ALERTS)
        self.assertIn(
            "nas_egress_mullvad_handshake_age_seconds > 300", ALERTS
        )

    def test_dashboard_targets_readiness_and_wg_arr_traffic(self):
        dashboard = json.loads(DASHBOARD_TEXT)
        self.assertEqual(dashboard["uid"], "mullvad-egress")
        expressions = {
            target["expr"]
            for panel in dashboard["panels"]
            for target in panel.get("targets", [])
        }
        self.assertIn(
            "nas_egress_mullvad_ready or on() vector(0)", expressions
        )
        self.assertIn(
            "nas_egress_mullvad_interface_up or on() vector(0)", expressions
        )
        self.assertIn(
            "nas_egress_mullvad_handshake_age_seconds", expressions
        )
        self.assertIn(
            "rate(node_network_receive_bytes_total{job=\"node\",device=\"wg-arr\"}"
            "[$__rate_interval]) * 8",
            expressions,
        )
        self.assertIn(
            "rate(node_network_transmit_bytes_total{job=\"node\",device=\"wg-arr\"}"
            "[$__rate_interval]) * 8",
            expressions,
        )

    def test_collector_reports_current_boot_readiness_and_handshake(self):
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            ready_dir = directory / "ready-dir"
            ready_dir.mkdir()
            (ready_dir / "ready").write_text("boot-current\n")
            boot_file = directory / "boot_id"
            boot_file.write_text("boot-current\n")
            textfile_dir = directory / "textfile"
            ip = directory / "ip"
            ip.write_text("#!/bin/bash\nexit \"${IP_STATUS:-0}\"\n")
            ip.chmod(0o755)
            wg = directory / "wg"
            wg.write_text(
                "#!/bin/bash\nprintf 'PEERKEY\\t%s\\n' \"${WG_TIMESTAMP:-0}\"\n"
            )
            wg.chmod(0o755)
            handshake = int(time.time()) - 42

            script = COLLECTOR
            script = script.replace(
                'READY_DIR="/run/nas-egress/mullvad"',
                f'READY_DIR="{ready_dir}"',
            )
            script = script.replace(
                'BOOT_ID_FILE="/proc/sys/kernel/random/boot_id"',
                f'BOOT_ID_FILE="{boot_file}"',
            )
            script = script.replace(
                'TEXTFILE_DIR="/var/lib/prometheus/node-exporter"',
                f'TEXTFILE_DIR="{textfile_dir}"',
            )
            script = script.replace("/usr/bin/ip", str(ip))
            script = script.replace("/usr/bin/wg", str(wg))
            probe = directory / "collector"
            probe.write_text(script)

            def run(env: dict[str, str]) -> str:
                result = subprocess.run(
                    ["bash", str(probe)],
                    env={**os.environ, "WG_TIMESTAMP": str(handshake), **env},
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return (textfile_dir / "mullvad_egress.prom").read_text()

            metrics = run({})
            self.assertIn("nas_egress_mullvad_ready 1\n", metrics)
            self.assertIn("nas_egress_mullvad_interface_up 1\n", metrics)
            age_line = next(
                line for line in metrics.splitlines()
                if line.startswith("nas_egress_mullvad_handshake_age_seconds ")
            )
            self.assertGreaterEqual(int(age_line.split()[1]), 40)
            self.assertLessEqual(int(age_line.split()[1]), 90)

            (ready_dir / "ready").write_text("boot-previous\n")
            metrics = run({})
            self.assertIn("nas_egress_mullvad_ready 0\n", metrics)

            metrics = run({"IP_STATUS": "1"})
            self.assertIn("nas_egress_mullvad_interface_up 0\n", metrics)
            self.assertNotIn(
                "nas_egress_mullvad_handshake_age_seconds", metrics
            )


if __name__ == "__main__":
    unittest.main()
