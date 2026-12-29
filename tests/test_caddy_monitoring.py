# ABOUTME: Contracts for Caddy edge health and client TLS negotiation monitoring.

from __future__ import annotations

import json
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
OVERLAY = REPO / "overlay-root"
CADDYFILE = (OVERLAY / "usr/share/nas/caddy/Caddyfile").read_text()
VECTOR = (OVERLAY / "etc/vector/vector.yaml").read_text()
DASHBOARD_PATH = OVERLAY / "usr/share/nas/grafana/dashboards/caddy-edge.json"
DASHBOARD = json.loads(DASHBOARD_PATH.read_text())
DATASOURCES = (
    OVERLAY / "usr/share/nas/grafana/provisioning/datasources/datasources.yml"
).read_text()
MAKEFILE = (REPO / "Makefile").read_text()
PREFLIGHT = (REPO / ".github/workflows/build-preflight.yaml").read_text()


class CaddyMonitoringTests(unittest.TestCase):
    def test_every_caddy_site_emits_structured_access_logs(self):
        self.assertIn("(access-log) {\n\tlog {\n\t\tformat json\n\t}\n}", CADDYFILE)
        imports = [
            line for line in CADDYFILE.splitlines()
            if line.strip() == "import access-log"
        ]
        self.assertEqual(len(imports), 13)
        for hostname in (
            "forgejo.i.samhclark.com",
            "garage.i.samhclark.com",
            "logs.i.samhclark.com",
            "jellyfin.i.samhclark.com",
            "photos.i.samhclark.com",
            "sonarr.i.samhclark.com",
        ):
            with self.subTest(hostname=hostname):
                self.assertIn(f"{hostname} {{", CADDYFILE)

    def test_logs_ui_uses_the_private_ingress_boundary(self):
        self.assertIn(
            "logs.i.samhclark.com {\n"
            "\timport access-log\n"
            "\timport private-ingress victoria-logs.krun:9428\n"
            "}",
            CADDYFILE,
        )
        self.assertNotIn(
            "logs.i.samhclark.com {\n"
            "\timport access-log\n"
            "\treverse_proxy victoria-logs.krun:9428\n"
            "}",
            CADDYFILE,
        )

    def test_vector_extracts_caddy_client_http_and_tls_fields(self):
        caddy_transform = VECTOR.split("  caddy:\n", maxsplit=1)[1].split(
            "\n  garage:\n", maxsplit=1
        )[0]
        for fragment in (
            "parse_json(.message)",
            ".http_proto = parsed.request.proto",
            "tls = parsed.request.tls",
            "tls = parsed.tls",
            ".tls_version = tls.version",
            ".tls_cipher_suite = tls.cipher_suite",
            ".tls_curve_id = tls.curve_id",
            ".tls_alpn = tls.proto",
            ".tls_resumed = tls.resumed",
            ".level = parsed.level",
            ".logger = parsed.logger",
            ".caddy_msg = parsed.msg",
            ".tls_version_name",
            ".tls_cipher_name",
            ".tls_curve_name",
            '"X25519MLKEM768"',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, caddy_transform)
        self.assertNotIn("parse_json(.message)", VECTOR.split("  garage:\n", 1)[1])

    def test_caddyfile_validation_runs_in_the_canonical_check(self):
        self.assertIn(
            "CADDY_IMAGE ?= $(shell sed -n "
            "'s/^image = \"\\(.*\\)\"/\\1/p' quadlets/caddy.toml)",
            MAKEFILE,
        )
        self.assertIn(
            "check: typecheck check-generated check-shell check-caddy "
            "check-ignition check-vm-ignition",
            MAKEFILE,
        )
        self.assertIn("--entrypoint /usr/bin/caddy", MAKEFILE)
        self.assertIn(
            "overlay-root/usr/share/nas/caddy/Caddyfile:/etc/caddy/Caddyfile:ro",
            MAKEFILE,
        )
        self.assertIn(
            "tests/fixtures/caddy-validate-cf-token:"
            "/run/secrets/cf-api-token:ro",
            MAKEFILE,
        )
        token = (
            REPO / "tests/fixtures/caddy-validate-cf-token"
        ).read_text().strip()
        self.assertEqual(len(token), 40)
        self.assertRegex(token, r"^[A-Za-z0-9_-]+$")
        self.assertIn("      packages: read\n", PREFLIGHT)

    def test_provisioned_datasources_keep_their_stable_uids(self):
        self.assertIn(
            "  - name: VictoriaMetrics\n"
            "    type: victoriametrics-metrics-datasource\n"
            "    uid: victoriametrics-metrics\n",
            DATASOURCES,
        )
        self.assertIn(
            "  - name: VictoriaLogs\n"
            "    type: victoriametrics-logs-datasource\n"
            "    uid: victoriametrics-logs\n",
            DATASOURCES,
        )

    def test_dashboard_combines_caddy_metrics_and_access_log_tls(self):
        self.assertEqual(DASHBOARD["uid"], "caddy-edge")
        self.assertEqual(DASHBOARD["title"], "Caddy Edge (TLS / PQC)")
        panels = DASHBOARD["panels"]
        expressions = {
            target["expr"]
            for panel in panels
            for target in panel.get("targets", [])
        }
        for expression in (
            'up{job="caddy"} or on() vector(0)',
            'sum(rate(caddy_http_requests_total{job="caddy"}[$__rate_interval]))'
            ' or on() vector(0)',
            'histogram_quantile(0.95, sum by (le) '
            '(rate(caddy_http_request_duration_seconds_bucket{job="caddy"}'
            '[$__rate_interval])))',
            '_stream:{host="nas",service="caddy"} tls_version_name:* '
            '| stats by (tls_version_name) count() as requests',
            '_stream:{host="nas",service="caddy"} tls_cipher_name:* '
            '| stats by (tls_cipher_name) count() as requests '
            '| sort by (requests desc)',
            '_stream:{host="nas",service="caddy"} tls_curve_name:* '
            '| stats by (tls_curve_name) count() as requests',
            '_stream:{host="nas",service="caddy"} http_proto:* '
            '| stats by (http_proto) count() as requests',
            '_stream:{host="nas",service="caddy"} tls_alpn:* '
            '| stats by (tls_alpn) count() as requests',
            '_stream:{host="nas",service="caddy"} tls_resumed:* '
            '| stats by (tls_resumed) count() as requests',
            '_stream:{host="nas",service="caddy"} level:error '
            '| sort by (_time desc) limit 100',
        ):
            with self.subTest(expression=expression):
                self.assertIn(expression, expressions)

        logs_panels = [
            panel for panel in panels
            if panel.get("datasource", {}).get("uid") == "victoriametrics-logs"
        ]
        self.assertTrue(logs_panels)
        for panel in logs_panels:
            self.assertEqual(
                panel["datasource"]["type"],
                "victoriametrics-logs-datasource",
            )

    def test_dashboard_explains_missing_key_exchange_data(self):
        text = "\n".join(
            panel.get("options", {}).get("content", "")
            for panel in DASHBOARD["panels"]
        )
        self.assertIn("tls.curve_id", text)
        self.assertIn("Caddy 2.11.9 access logs do not include", text)
        self.assertIn("X25519MLKEM768", text)
        self.assertIn("does not label samples", text)


if __name__ == "__main__":
    unittest.main()
