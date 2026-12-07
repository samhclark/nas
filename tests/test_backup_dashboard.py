# ABOUTME: Contracts for the provisioned Immich backup health dashboard.

from __future__ import annotations

import json
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
OVERLAY = REPO / "overlay-root"
DASHBOARD_PATH = (
    OVERLAY / "usr/share/nas/grafana/dashboards/backup-health.json"
)
DASHBOARD = json.loads(DASHBOARD_PATH.read_text())
BACKLOG = (REPO / "docs/operations/monitoring-backlog.md").read_text()
BACKUP_ARCHITECTURE = (
    REPO / "docs/architecture/immich-backups.md"
).read_text()


class BackupDashboardTests(unittest.TestCase):
    def test_dashboard_has_a_stable_identity_and_metrics_datasource(self):
        self.assertEqual(DASHBOARD["uid"], "backup-health")
        self.assertEqual(DASHBOARD["title"], "Backup Health")
        for panel in DASHBOARD["panels"]:
            datasource = panel.get("datasource")
            if datasource is None:
                continue
            self.assertEqual(
                datasource,
                {
                    "type": "victoriametrics-metrics-datasource",
                    "uid": "victoriametrics-metrics",
                },
            )

    def test_dashboard_covers_every_backup_textfile_metric(self):
        expressions = "\n".join(
            target["expr"]
            for panel in DASHBOARD["panels"]
            for target in panel.get("targets", [])
        )
        for metric in (
            "nas_backup_last_success_timestamp_seconds",
            "nas_backup_last_run_success",
            "nas_backup_last_run_duration_seconds",
            "nas_backup_last_transferred_bytes",
            "nas_backup_repository_size_bytes",
            "nas_backup_source_size_bytes",
            "nas_backup_integrity_last_success_timestamp_seconds",
            "nas_backup_integrity_last_run_success",
            "nas_backup_filesystem_available_bytes",
            "nas_backup_filesystem_size_bytes",
        ):
            with self.subTest(metric=metric):
                self.assertIn(metric, expressions)

    def test_dashboard_exposes_missing_and_stale_states(self):
        expressions = {
            target["expr"]
            for panel in DASHBOARD["panels"]
            for target in panel.get("targets", [])
        }
        for expression in (
            'absent(nas_backup_last_run_success{application="immich"}) '
            "or on() vector(0)",
            'time() - nas_backup_last_success_timestamp_seconds'
            '{application="immich",destination="local"} or on() vector(-1)',
            'time() - nas_backup_last_success_timestamp_seconds'
            '{application="immich",destination="b2"} or on() vector(-1)',
            'nas_backup_last_run_success{application="immich"} '
            "or on() vector(-1)",
            'nas_backup_integrity_last_run_success{application="immich"} '
            "or on() vector(-1)",
            'time() - nas_backup_integrity_last_success_timestamp_seconds'
            '{application="immich"} or on() vector(-1)',
            'nas_backup_filesystem_available_bytes'
            '{application="immich",mount="/var"} or on() vector(-1)',
        ):
            with self.subTest(expression=expression):
                self.assertIn(expression, expressions)

        text = DASHBOARD_PATH.read_text()
        self.assertIn('"MISSING"', text)
        self.assertIn('"NO DATA"', text)

    def test_dashboard_reuses_alert_thresholds_and_documents_logs(self):
        text = DASHBOARD_PATH.read_text()
        for threshold in ("129600", "864000", "107374182400", "0.2"):
            with self.subTest(threshold=threshold):
                self.assertIn(threshold, text)

        content = "\n".join(
            panel.get("options", {}).get("content", "")
            for panel in DASHBOARD["panels"]
        )
        for fragment in (
            "36 hours (129600 seconds)",
            "10 days (864000 seconds)",
            "100 GiB",
            "20%",
            "journalctl -u nas-backup-immich.service",
            "Missing data is not healthy",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, content)

    def test_backlog_and_backup_docs_link_the_dashboard(self):
        self.assertIn(
            "Host/storage | Immich backups | yes | no | yes |",
            BACKLOG,
        )
        self.assertIn("`backup-health`", BACKLOG)
        self.assertIn("`backup-health`", BACKUP_ARCHITECTURE)


if __name__ == "__main__":
    unittest.main()
