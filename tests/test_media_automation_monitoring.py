# ABOUTME: Contracts for media-automation liveness probes, alerts, and dashboard.

from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
OVERLAY = REPO / "overlay-root"
PROMSCRAPE = (
    OVERLAY / "usr/share/nas/victoria-metrics/promscrape.yml"
).read_text()
ALERTS = (OVERLAY / "usr/share/nas/vmalert/alert-rules.yml").read_text()
BLACKBOX = (
    OVERLAY / "usr/share/nas/blackbox-exporter/blackbox.yml"
).read_text()
FILTER = (OVERLAY / "etc/nftables/nas-krun-filter.nft").read_text()
DASHBOARD_PATH = (
    OVERLAY / "usr/share/nas/grafana/dashboards/media-automation.json"
)
DASHBOARD = json.loads(DASHBOARD_PATH.read_text())
BACKLOG = (REPO / "docs/operations/monitoring-backlog.md").read_text()
MEDIA_DOC = (REPO / "docs/operations/media-automation.md").read_text()

SERVICES = {
    "sonarr": {
        "target": "http://sonarr.krun:8989/ping",
        "tap": "krun-51410",
        "uid": "51410",
        "ip": "10.253.14.2",
        "port": "8989",
    },
    "radarr": {
        "target": "http://radarr.krun:7878/ping",
        "tap": "krun-51420",
        "uid": "51420",
        "ip": "10.253.15.2",
        "port": "7878",
    },
    "prowlarr": {
        "target": "http://prowlarr.krun:9696/ping",
        "tap": "krun-51430",
        "uid": "51430",
        "ip": "10.253.16.2",
        "port": "9696",
    },
    "sabnzbd": {
        "target": "http://sabnzbd.krun:8080/api?mode=version",
        "tap": "krun-51440",
        "uid": "51440",
        "ip": "10.253.17.2",
        "port": "8080",
    },
    "bazarr": {
        "target": "http://bazarr.krun:6767/api/system/ping",
        "tap": "krun-51450",
        "uid": "51450",
        "ip": "10.253.20.2",
        "port": "6767",
    },
}


class MediaAutomationMonitoringTests(unittest.TestCase):
    def test_each_media_endpoint_allows_the_blackbox_exporter(self):
        for service in SERVICES:
            with self.subTest(service=service):
                config = tomllib.loads(
                    (REPO / f"quadlets/{service}.toml").read_text()
                )
                endpoint = config["container"]["endpoints"][0]
                self.assertIn("blackbox-exporter", endpoint["consumers"])

    def test_generated_policy_allows_only_the_expected_probe_edges(self):
        for name, service in SERVICES.items():
            with self.subTest(service=name):
                self.assertIn(
                    'iifname "krun-51230" '
                    f'oifname "{service["tap"]}" '
                    "ip saddr 10.253.5.2 "
                    f'ip daddr {service["ip"]} '
                    f'tcp dport {{ {service["port"]} }} accept',
                    FILTER,
                )

    def test_probe_job_uses_unauthenticated_liveness_routes(self):
        self.assertIn("  - job_name: 'media-automation-health'\n", PROMSCRAPE)
        self.assertIn("      module: ['http_2xx_no_redirect']\n", PROMSCRAPE)
        for name, service in SERVICES.items():
            with self.subTest(service=name):
                self.assertIn(
                    f"      - targets: ['{service['target']}']\n"
                    "        labels:\n"
                    f"          service: {name}\n",
                    PROMSCRAPE,
                )
        self.assertIn(
            "      - target_label: __address__\n"
            "        replacement: blackbox-exporter.krun:9115\n",
            PROMSCRAPE,
        )

    def test_probe_module_rejects_login_redirects(self):
        module = BLACKBOX.split("http_2xx_no_redirect:", maxsplit=1)[1]
        self.assertIn("follow_redirects: false", module)
        self.assertIn("valid_status_codes:\n        - 200", module)

    def test_alerts_cover_probe_failures_and_are_not_service_down(self):
        self.assertIn(
            'up{job!~"forgejo-health|garage|garage-health|jellyfin-health|'
            'immich-health|media-automation-health"} == 0',
            ALERTS,
        )
        self.assertIn("alert: MediaAutomationServiceDown", ALERTS)
        self.assertIn(
            'expr: probe_success{job="media-automation-health"} == 0',
            ALERTS,
        )
        self.assertIn("for: 30m", ALERTS)
        self.assertIn("alert: MediaAutomationHealthProbeBroken", ALERTS)
        self.assertIn(
            'expr: absent(up{job="media-automation-health"}) or '
            'min(up{job="media-automation-health"}) == 0',
            ALERTS,
        )
        self.assertIn("for: 15m", ALERTS)

    def test_dashboard_has_a_stable_identity_and_datasource_boundary(self):
        self.assertEqual(DASHBOARD["uid"], "media-automation")
        self.assertEqual(DASHBOARD["title"], "Media Automation")
        for panel in DASHBOARD["panels"]:
            datasource = panel.get("datasource")
            if datasource is None:
                continue
            if panel["type"] == "logs":
                self.assertEqual(
                    datasource,
                    {
                        "type": "victoriametrics-logs-datasource",
                        "uid": "victoriametrics-logs",
                    },
                )
            else:
                self.assertEqual(
                    datasource,
                    {
                        "type": "victoriametrics-metrics-datasource",
                        "uid": "victoriametrics-metrics",
                    },
                )

    def test_dashboard_covers_every_service_and_probe_freshness(self):
        expressions = {
            target["expr"]
            for panel in DASHBOARD["panels"]
            for target in panel.get("targets", [])
        }
        for name in SERVICES:
            with self.subTest(service=name):
                self.assertIn(
                    f'probe_success{{job="media-automation-health",'
                    f'service="{name}"}} or on() vector(-1)',
                    expressions,
                )
        for expression in (
            'count(probe_success{job="media-automation-health"}) '
            "or on() vector(0)",
            'probe_duration_seconds{job="media-automation-health"}',
            'probe_http_status_code{job="media-automation-health"}',
        ):
            with self.subTest(expression=expression):
                self.assertIn(expression, expressions)

        text = DASHBOARD_PATH.read_text()
        self.assertIn('"MISSING"', text)
        self.assertIn('"NO DATA"', text)

    def test_dashboard_covers_capacity_egress_and_logs(self):
        expressions = {
            target["expr"]
            for panel in DASHBOARD["panels"]
            for target in panel.get("targets", [])
        }
        for expression in (
            'node_filesystem_avail_bytes'
            '{mountpoint="/var/zfs/tank/videos"} or on() vector(-1)',
            '(node_filesystem_avail_bytes'
            '{mountpoint="/var/zfs/tank/videos"} / '
            'node_filesystem_size_bytes'
            '{mountpoint="/var/zfs/tank/videos"}) or on() vector(-1)',
            '100 * (1 - avg(rate(node_cpu_seconds_total'
            '{job="node",mode="idle"}[2m])))',
            '100 * (1 - node_memory_MemAvailable_bytes{job="node"} / '
            'node_memory_MemTotal_bytes{job="node"})',
            'nas_egress_mullvad_ready or on() vector(-1)',
            'nas_egress_mullvad_handshake_age_seconds or on() vector(-1)',
            'rate(node_network_receive_bytes_total'
            '{job="node",device="wg-arr"}[$__rate_interval]) * 8',
            'rate(node_network_transmit_bytes_total'
            '{job="node",device="wg-arr"}[$__rate_interval]) * 8',
            '_stream:{host="nas",service=~"$service"} '
            '| sort by (_time desc) limit 200',
        ):
            with self.subTest(expression=expression):
                self.assertIn(expression, expressions)

    def test_dashboard_documents_the_api_key_and_logs_boundaries(self):
        content = "\n".join(
            panel.get("options", {}).get("content", "")
            for panel in DASHBOARD["panels"]
        )
        for fragment in (
            "Missing data is not healthy",
            "30 minutes",
            "15 minutes",
            "Queue depth and API keys",
            "not repo-managed secrets",
            "journalctl _UID=51410",
            "VictoriaLogs",
            "Mullvad",
            "tank/videos",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, content)

        variables = DASHBOARD["templating"]["list"]
        self.assertEqual(variables[0]["name"], "service")
        self.assertEqual(variables[0]["allValue"], ".*")

        links = {link["title"]: link["url"] for link in DASHBOARD["links"]}
        self.assertEqual(links["Mullvad egress dashboard"], "/d/mullvad-egress")
        self.assertEqual(links["VictoriaLogs UI"], "https://logs.i.samhclark.com/")

    def test_backlog_and_media_docs_link_the_dashboard(self):
        self.assertIn("`media-automation`", BACKLOG)
        self.assertIn(
            "| Media automation | sonarr | no | yes | yes | probe alerts |",
            BACKLOG,
        )
        self.assertIn(
            "| Media automation | bazarr | no | yes | yes | probe alerts |",
            BACKLOG,
        )
        self.assertIn("`media-automation`", MEDIA_DOC)
        self.assertIn("`/api/system/ping`", MEDIA_DOC)
        self.assertIn("Queue depth", MEDIA_DOC)


if __name__ == "__main__":
    unittest.main()
