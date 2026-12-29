# ABOUTME: Contracts for the single-user Forgejo service and its operational edges.

from __future__ import annotations

import configparser
import json
import re
import unittest
from pathlib import Path

from quadletgen.compiler import compile_fleet
from quadletgen.parser import load_service
from quadletgen.storage_model import StorageAccess
from tests.quadlet_test_support import OVERLAY, REPO, current_fleet


SERVICE_PATH = REPO / "quadlets/forgejo.toml"
APP_INI_PATH = OVERLAY / "usr/share/nas/forgejo/app.ini"
CADDYFILE = (OVERLAY / "usr/share/nas/caddy/Caddyfile").read_text()
PROMSCRAPE = (
    OVERLAY / "usr/share/nas/victoria-metrics/promscrape.yml"
).read_text()
ALERTS = (OVERLAY / "usr/share/nas/vmalert/alert-rules.yml").read_text()
RENOVATE = json.loads((REPO / "renovate.json").read_text())
CONTAINERFILE = (REPO / "Containerfile").read_text()
VM_SMOKE = (REPO / "tests/vm-smoke.bu").read_text()
SECRETS = (
    OVERLAY / "usr/share/nas/secrets/secrets.sops.yaml"
).read_text()
MAKEFILE = (REPO / "Makefile").read_text()
ROADMAP = (REPO / "docs/roadmap.md").read_text()
DOCS_INDEX = (REPO / "docs/README.md").read_text()
RUNBOOK = (REPO / "docs/operations/forgejo.md").read_text()


def app_ini() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_string("[DEFAULT]\n" + APP_INI_PATH.read_text())
    return parser


class ForgejoServiceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = load_service(SERVICE_PATH)
        cls.fleet = current_fleet()
        cls.artifacts = {
            artifact.path: artifact.content
            for artifact in compile_fleet(cls.fleet)
        }

    def test_service_identity_tap_resources_and_read_only_asset(self):
        service = self.service
        self.assertEqual(service.info.name, "forgejo")
        self.assertEqual(service.info.application, "forgejo")
        self.assertEqual(service.info.role, "server")
        self.assertEqual(service.host.username, "_nas_forgejo")
        self.assertEqual(service.host.uid, 51170)
        self.assertEqual(service.host.subid_start, 511700000)
        self.assertEqual(service.host.display_name, "Forgejo")
        self.assertRegex(
            service.container.image,
            r"^codeberg\.org/forgejo/forgejo:"
            r"[0-9]+\.[0-9]+\.[0-9]+-rootless@sha256:[0-9a-f]{64}$",
        )
        self.assertEqual(service.container.log_driver, "journald")
        self.assertEqual(service.container.container_user, 1000)
        self.assertIsNone(service.container.entrypoint)
        self.assertIsNone(service.container.exec)
        self.assertEqual(
            [str(address) for address in service.container.dns],
            ["100.100.100.100"],
        )
        self.assertEqual(
            service.container.environment,
            (("GITEA_APP_INI", "/etc/forgejo/app.ini"),),
        )
        self.assertEqual(len(service.container.volumes), 1)
        volume = service.container.volumes[0]
        self.assertEqual(volume.source, "/usr/share/nas/forgejo/app.ini")
        self.assertEqual(volume.target, "/etc/forgejo/app.ini")
        self.assertEqual(volume.options, "ro")
        self.assertEqual(
            tuple(secret.name for secret in service.container.secrets),
            (
                "forgejo-secret-key",
                "forgejo-internal-token",
                "forgejo-jwt-secret",
            ),
        )
        self.assertTrue(
            all(secret.target is None for secret in service.container.secrets)
        )
        self.assertEqual(service.krun.cpus, 2)
        self.assertEqual(service.krun.ram_mib, 1024)
        self.assertEqual(str(service.krun.ipv4), "10.253.21.2/30")
        self.assertEqual(service.krun.probe_endpoint, "http")

    def test_http_endpoint_is_tap_only_for_caddy_and_blackbox(self):
        endpoint = self.service.endpoints_by_name["http"]
        self.assertEqual(endpoint.port, 3000)
        self.assertIsNone(endpoint.publication)
        self.assertEqual(endpoint.consumers, ("caddy", "blackbox-exporter"))
        self.assertEqual(self.service.shared_storage, ())
        self.assertEqual(self.service.startup.dependencies, ())

    def test_managed_zfs_storage_keeps_all_mutable_state_in_one_dataset(self):
        self.assertEqual(len(self.service.storage), 1)
        storage = self.service.storage[0]
        self.assertEqual(storage.kind, "managed-zfs")
        assert hasattr(storage, "dataset")
        self.assertEqual(storage.name, "data")
        self.assertEqual(storage.dataset, "tank/forgejo/data")
        self.assertEqual(storage.host_path, "/var/lib/gitea")
        self.assertEqual(storage.mode, "0750")
        self.assertEqual(storage.record_size.value, "16K")
        self.assertEqual(storage.compression.value, "lz4")
        self.assertFalse(storage.atime)
        self.assertEqual(storage.primary_cache.value, "all")
        self.assertEqual(len(storage.exports), 1)
        export = storage.exports[0]
        self.assertEqual(export.subpath, ".")
        self.assertEqual(export.container_path, "/var/lib/gitea")
        self.assertIs(export.access, StorageAccess.READ_WRITE)

    def test_read_only_config_prespecifies_secrets_and_private_policy(self):
        ini = app_ini()
        self.assertEqual(ini["DEFAULT"]["WORK_PATH"], "/var/lib/gitea")
        self.assertEqual(ini["DEFAULT"]["RUN_USER"], "git")
        self.assertEqual(ini["server"]["PROTOCOL"], "http")
        self.assertEqual(ini["server"]["DOMAIN"], "forgejo.i.samhclark.com")
        self.assertEqual(
            ini["server"]["ROOT_URL"], "https://forgejo.i.samhclark.com/"
        )
        self.assertEqual(ini["server"]["HTTP_ADDR"], "0.0.0.0")
        self.assertEqual(ini["server"]["HTTP_PORT"], "3000")
        self.assertEqual(ini["server"]["DISABLE_SSH"], "true")
        self.assertEqual(ini["server"]["START_SSH_SERVER"], "false")
        self.assertEqual(ini["server"]["LFS_START_SERVER"], "false")
        self.assertEqual(ini["database"]["DB_TYPE"], "sqlite3")
        self.assertEqual(
            ini["database"]["PATH"], "/var/lib/gitea/data/forgejo.db"
        )
        self.assertEqual(ini["repository"]["ROOT"], "/var/lib/gitea/git/repositories")
        self.assertEqual(ini["security"]["INSTALL_LOCK"], "true")
        self.assertEqual(
            ini["security"]["SECRET_KEY_URI"],
            "file:/run/secrets/forgejo-secret-key",
        )
        self.assertEqual(
            ini["security"]["INTERNAL_TOKEN_URI"],
            "file:/run/secrets/forgejo-internal-token",
        )
        self.assertEqual(ini["security"]["REVERSE_PROXY_LIMIT"], "1")
        self.assertEqual(
            ini["security"]["REVERSE_PROXY_TRUSTED_PROXIES"], "10.253.9.2"
        )
        self.assertEqual(
            ini["oauth2"]["JWT_SECRET_URI"],
            "file:/run/secrets/forgejo-jwt-secret",
        )
        self.assertEqual(ini["oauth2"]["JWT_SIGNING_ALGORITHM"], "HS256")
        self.assertEqual(ini["service"]["DISABLE_REGISTRATION"], "true")
        self.assertEqual(ini["service"]["REQUIRE_SIGNIN_VIEW"], "true")
        self.assertEqual(ini["actions"]["ENABLED"], "false")
        self.assertEqual(ini["metrics"]["ENABLED"], "false")
        self.assertNotIn("SECRET_KEY =", APP_INI_PATH.read_text())
        self.assertNotIn("INTERNAL_TOKEN =", APP_INI_PATH.read_text())
        self.assertNotIn("JWT_SECRET =", APP_INI_PATH.read_text())
        for secret in (
            "forgejo-secret-key",
            "forgejo-internal-token",
            "forgejo-jwt-secret",
        ):
            with self.subTest(secret=secret):
                self.assertIn(f"{secret}: ENC[AES256_GCM,", SECRETS)

    def test_compiled_runtime_enforces_identity_storage_secrets_and_tap_edges(self):
        container = self.artifacts[
            Path("etc/containers/systemd/users/51170/forgejo.container")
        ]
        manifest = self.artifacts[
            Path("usr/share/nas/storage/forgejo.storage-manifest")
        ]
        filter_rules = self.artifacts[
            Path("etc/nftables/nas-krun-filter.nft")
        ]
        nat_rules = self.artifacts[
            Path("etc/nftables/nas-krun-nat.nft")
        ]
        prepare_unit = self.artifacts[
            Path("etc/systemd/system/nas-prepare-forgejo-storage.service")
        ]
        subuid = self.artifacts[Path("etc/subuid")]

        self.assertIn("LogDriver=journald\n", container)
        self.assertIn("User=1000:1000\n", container)
        self.assertIn("UserNS=keep-id:uid=1000,gid=1000\n", container)
        self.assertIn("DNS=100.100.100.100\n", container)
        self.assertIn("Environment=GITEA_APP_INI=/etc/forgejo/app.ini\n", container)
        self.assertIn(
            "Volume=/usr/share/nas/forgejo/app.ini:/etc/forgejo/app.ini:ro\n",
            container,
        )
        self.assertIn("Volume=/var/lib/gitea:/var/lib/gitea\n", container)
        self.assertIn(
            "Volume=/run/nas-secrets/forgejo/forgejo-secret-key:"
            "/run/secrets/forgejo-secret-key:ro,Z\n",
            container,
        )
        self.assertIn("/run/nas-storage/forgejo/ready", container)
        self.assertIn("--owner 51170:51170 --access rwx", container)
        self.assertIn("Annotation=krun.tap_name=krun-51170\n", container)
        self.assertNotIn("PublishPort=", container)
        self.assertIn(
            "managed-zfs|tank/forgejo/data|/var/lib/gitea|0750|"
            "recordsize=16K,compression=lz4,atime=off,primarycache=all",
            manifest,
        )
        self.assertIn(
            "Requires=zfs.target ensure-nas-forgejo-account.service",
            prepare_unit,
        )
        self.assertIn("_nas_forgejo:511700000:65536", subuid)
        self.assertIn(
            'iifname "krun-51310" oifname "krun-51170" '
            "ip saddr 10.253.9.2 ip daddr 10.253.21.2 "
            "tcp dport { 3000 } accept",
            filter_rules,
        )
        self.assertIn(
            'iifname "krun-51230" oifname "krun-51170" '
            "ip saddr 10.253.5.2 ip daddr 10.253.21.2 "
            "tcp dport { 3000 } accept",
            filter_rules,
        )
        self.assertNotIn("10.253.21.2:3000", nat_rules)

    def test_caddy_private_ingress_monitoring_snapshot_and_renovate_policy(self):
        self.assertIn(
            "forgejo.i.samhclark.com {\n"
            "\timport access-log\n"
            "\timport private-ingress forgejo.krun:3000\n"
            "}",
            CADDYFILE,
        )
        self.assertIn("  - job_name: 'forgejo-health'\n", PROMSCRAPE)
        self.assertIn(
            "      - targets: ['http://forgejo.krun:3000/api/healthz']\n",
            PROMSCRAPE,
        )
        self.assertIn("      module: ['http_2xx_no_redirect']\n", PROMSCRAPE)
        self.assertIn(
            "      - target_label: service\n        replacement: forgejo\n",
            PROMSCRAPE,
        )
        self.assertIn(
            'up{job!~"forgejo-health|garage|garage-health|jellyfin-health|'
            'immich-health|media-automation-health"} == 0',
            ALERTS,
        )
        self.assertIn("alert: ForgejoHealthDown", ALERTS)
        self.assertIn("alert: ForgejoHealthProbeBroken", ALERTS)
        self.assertIn(
            'expr: probe_success{job="forgejo-health",service="forgejo"} == 0',
            ALERTS,
        )
        self.assertIn("zfs-snapshots-daily@forgejo-data.timer \\", CONTAINERFILE)
        self.assertIn(
            "    - name: zfs-snapshots-daily@forgejo-data.timer\n"
            "      mask: true\n",
            VM_SMOKE,
        )
        for cadence in ("frequently", "hourly", "weekly"):
            self.assertNotIn(
                f"zfs-snapshots-{cadence}@forgejo-data.timer",
                CONTAINERFILE,
            )

        rules = RENOVATE["packageRules"]
        version_rule = next(
            rule
            for rule in rules
            if "codeberg.org/forgejo/forgejo" in rule.get("matchPackageNames", [])
            and rule.get("versioning", "").startswith("regex:")
        )
        pattern = version_rule["versioning"].removeprefix("regex:")
        python_pattern = re.sub(
            r"\(\?<([A-Za-z_][A-Za-z0-9_]*)>",
            r"(?P<\1>",
            pattern,
        )
        self.assertRegex("17.0.5-rootless", re.compile(python_pattern))
        self.assertRegex("17.0.6-rootless", re.compile(python_pattern))
        self.assertNotRegex("17.0.5", re.compile(python_pattern))
        automerge_rule = next(
            rule
            for rule in reversed(rules)
            if "codeberg.org/forgejo/forgejo" in rule.get("matchPackageNames", [])
            and "automerge" in rule
        )
        self.assertIs(automerge_rule["automerge"], False)
        self.assertIs(automerge_rule["platformAutomerge"], False)
        general_automerge = next(
            index
            for index, rule in enumerate(rules)
            if rule.get("automerge") is True
        )
        self.assertGreater(rules.index(automerge_rule), general_automerge)

    def test_operator_runbook_keeps_backup_and_upgrade_boundaries_explicit(self):
        self.assertIn(
            "[`operations/forgejo.md`](operations/forgejo.md)",
            DOCS_INDEX,
        )
        self.assertIn("Forgejo", ROADMAP)
        for fragment in (
            "_nas_forgejo",
            "51170",
            "forgejo.i.samhclark.com",
            "tank/forgejo/data",
            "zfs-snapshots-daily@forgejo-data.timer",
            "DISABLE_SSH = true",
            "forgejo admin user create",
            "no off-site backup",
            "one-way",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, RUNBOOK)
        self.assertIn("smoke-forgejo-image:", MAKEFILE)
        smoke = REPO / "scripts/smoke-forgejo-image.py"
        self.assertTrue(smoke.is_file())
        self.assertTrue(smoke.stat().st_mode & 0o111)


if __name__ == "__main__":
    unittest.main()
