# ABOUTME: Tests the fixed, fleet-level Mullvad egress contract.

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from quadletgen.compiler import compile_fleet
from quadletgen.model import ConfigError, Fleet
from quadletgen.parser import parse_fleet_egress, load_service
from quadletgen.secrets import verify_sops
from tests.quadlet_test_support import REPO, current_fleet, service_toml, parse_fleet_fixture


MULLVAD = """\
[egress.mullvad]
interface = "wg-arr"
address = "10.72.38.9/32"
peer-public-key = "xpZ3ZDEukbqKQvdHwaqKMUhsYhcYD3uLPUh1ACsVr1s="
endpoint = "23.144.160.86:3094"
secret = "mullvad-private-key"
route-table = 51820
"""


class MullvadEgressTests(unittest.TestCase):
    def write_fleet(self, directory: Path, source: str = MULLVAD) -> Path:
        path = directory / "_fleet.toml"
        path.write_text(source)
        return path

    def tap_service(
        self,
        *,
        name: str = "download",
        uid: int = 51999,
        subid_start: int = 519990000,
        ipv4: str = "10.253.99.2/30",
        egress: str = 'egress = "mullvad"',
        consumers: tuple[str, ...] = (),
    ):
        consumer_text = (
            "consumers = ["
            + ", ".join(f'"{consumer}"' for consumer in consumers)
            + "]"
            if consumers
            else ""
        )
        return service_toml(
            name=name,
            uid=uid,
            subid_start=subid_start,
            container=(
                '[[container.endpoints]]\n'
                'name = "http"\n'
                'port = 8080\n'
                f"{consumer_text}"
            ),
            krun=(
                "cpus = 1\nram-mib = 128\n"
                f'ipv4 = "{ipv4}"\n'
                'probe-endpoint = "http"\n'
                f"{egress}"
            ),
        )

    def test_authored_fleet_and_current_fleet_load_the_fixed_config(self):
        fleet = current_fleet()
        egress = fleet.egress

        self.assertIsNotNone(egress)
        assert egress is not None
        self.assertEqual(egress.interface, "wg-arr")
        self.assertEqual(str(egress.address), "10.72.38.9/32")
        self.assertEqual(
            egress.peer_public_key,
            "xpZ3ZDEukbqKQvdHwaqKMUhsYhcYD3uLPUh1ACsVr1s=",
        )
        self.assertEqual(str(egress.endpoint_address), "23.144.160.86")
        self.assertEqual(egress.endpoint_port, 3094)
        self.assertEqual(egress.secret_name, "mullvad-private-key")
        self.assertEqual(egress.route_table, 51820)

        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            path = self.write_fleet(Path(directory_name))
            parsed = parse_fleet_fixture(path, parse_fleet_egress)
        self.assertEqual(parsed, egress)

        verify_sops(
            fleet,
            REPO / "overlay-root/usr/share/nas/secrets/secrets.sops.yaml",
        )

    def test_renders_host_wireguard_ownership_and_credential(self):
        fleet = current_fleet()
        artifacts = {
            artifact.path: artifact.content for artifact in compile_fleet(fleet)
        }
        self.assertNotIn(Path("usr/lib/systemd/network/70-wg-arr.netdev"), artifacts)
        network = artifacts[Path("usr/lib/systemd/network/70-wg-arr.network")]
        script = artifacts[Path("usr/local/bin/nas-egress-mullvad-readiness.sh")]
        unit = artifacts[Path("etc/systemd/system/nas-egress-mullvad.service")]
        dropin = artifacts[
            Path(
                "etc/systemd/system/systemd-networkd.service.d/"
                "10-nas-krun-accounts.conf"
            )
        ]
        manager = artifacts[
            Path("etc/NetworkManager/conf.d/90-nas-krun-taps.conf")
        ]

        self.assertIn("ROUTE_TABLE=51820", script)
        self.assertIn(
            "PEER=xpZ3ZDEukbqKQvdHwaqKMUhsYhcYD3uLPUh1ACsVr1s=",
            script,
        )
        self.assertIn("ENDPOINT=23.144.160.86:3094", script)
        self.assertIn("ADDRESS=10.72.38.9/32", script)
        self.assertIn("Name=wg-arr\n\n[Link]\nUnmanaged=yes", network)
        self.assertNotIn("LoadCredential=", dropin)
        self.assertIn("Wants=nas-egress-mullvad.service", dropin)
        self.assertIn(
            "LoadCredential=mullvad-key:"
            "/run/nas-secrets/mullvad/mullvad-private-key",
            unit,
        )
        self.assertIn(
            "unmanaged-devices=interface-name:krun-*;interface-name:wg-arr",
            manager,
        )

    def test_renders_current_boot_readiness_boundary(self):
        artifacts = {
            artifact.path: artifact.content
            for artifact in compile_fleet(current_fleet())
        }
        unit = artifacts[
            Path("etc/systemd/system/nas-egress-mullvad.service")
        ]
        manifest = artifacts[
            Path("usr/share/nas/fleet/egress-units.list")
        ]

        self.assertIn(
            "ExecStartPre=/usr/local/bin/nas-egress-mullvad-readiness.sh connect",
            unit,
        )
        self.assertIn(
            "ExecStart=/usr/local/bin/nas-egress-mullvad-readiness.sh run",
            unit,
        )
        self.assertIn(
            "ExecStopPost=/usr/local/bin/nas-egress-mullvad-readiness.sh clear",
            unit,
        )
        for dependency in (
            "sops-distribute-secrets.service",
            "systemd-networkd.service",
            "nftables.service",
            "tailscaled.service",
        ):
            self.assertIn(dependency, unit)
        self.assertIn("nas-egress-mullvad.service", manifest)

    def test_connect_routes_only_after_upgraded_tunnel_responds(self):
        artifacts = {a.path: a.content for a in compile_fleet(current_fleet())}
        script = artifacts[Path("usr/local/bin/nas-egress-mullvad-readiness.sh")]
        with tempfile.TemporaryDirectory() as name:
            script = script.replace("/run/nas-egress/mullvad", name)
            script = script.replace("/usr/bin/ip", "echo ip")
            script = script.replace("/usr/bin/wg", "true")
            script = script.replace("/usr/bin/mullvad-upgrade-tunnel", "echo upgrade")
            script = script.replace("/usr/bin/timeout", "probe")
            for status in (0, 1):
                with self.subTest(status=status):
                    stub = f'probe() {{ echo "probe $*"; return {status}; }}'
                    result = subprocess.run(
                        ["bash", "-c", stub + "\n" + script, "_", "connect"],
                        env={**os.environ, "CREDENTIALS_DIRECTORY": name},
                        capture_output=True, text=True, timeout=5,
                    )
                    self.assertEqual(result.returncode, status, result.stderr)
                    output = result.stdout
                    self.assertLess(output.index("upgrade "), output.index("probe "))
                    self.assertIn("/dev/tcp/$1/1337", output)
                    self.assertEqual("route add default" in output, status == 0)
                    if status == 0:
                        self.assertLess(output.index("probe "), output.index("route add default"))

    def test_readiness_requires_every_probe_and_exact_rule(self):
        fleet = current_fleet()
        artifacts = {a.path: a.content for a in compile_fleet(fleet)}
        script = artifacts[Path("usr/local/bin/nas-egress-mullvad-readiness.sh")]
        forward = artifacts[Path("etc/nftables/nas-krun-filter.nft")].splitlines()
        nat = artifacts[Path("etc/nftables/nas-krun-nat.nft")].splitlines()
        selected = [s for s in fleet.services if s.krun.egress == "mullvad"]
        first = selected[0]
        # nft prints rule lines with indentation; keep the generated policy as input.
        api_drop = '    oifname "wg-arr" ip daddr 10.64.0.1 drop'
        self.assertIn(api_drop, forward)
        forward_rules = [api_drop] + [
            line for line in forward
            if f'iifname "{first.tap_name}" ip saddr {first.tap_guest.ip}' in line
            and "ct state" not in line
            and ("100.100.100.100" in line or line.strip().endswith(" drop"))
        ]
        nat_rules = [
            line for line in nat
            if f"ip saddr {first.tap_guest.ip} ip daddr" in line
            and "100.100.100.100" in line
        ]
        self.assertEqual(len(forward_rules), 5)
        self.assertEqual(len(nat_rules), 2)
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            ip = directory / "ip"
            ip.write_text("""#!/bin/bash
case "$*" in
  *address*) key=address; output='1: wg-test.1 inet 10.72.38.9/32 scope global';;
  *'route show'*) key=route; output="default dev ${ROUTE_DEV:-wg-test.1}";;
  *'route get'*) key=magicdns; output='100.100.100.100 dev tailscale0';;
  *) exit 1;;
esac
[[ ${FAIL:-} != "$key" ]] || exit 1
printf '%s\n' "$output"
""")
            nft = directory / "nft"
            nft.write_text("""#!/bin/bash
case "$*" in
  *nas_krun_forward*) key=forward;;
  'list chain ip nas_krun_nat postrouting') key=nat;;
  *) exit 1;;
esac
printf '%s\n' "$key" >> "$CALLS"
[[ ${FAIL:-} != "$key" ]] || exit 1
cat "$DATA/$key"
""")
            ip.chmod(0o755)
            nft.chmod(0o755)
            ready = directory / "ready-dir"
            script = script.replace('/usr/bin/ip', str(ip))
            script = script.replace('/usr/bin/nft', str(nft))
            script = script.replace('READY_DIR=/run/nas-egress/mullvad',
                                    f'READY_DIR={ready}')
            script = script.replace('INTERFACE=wg-arr', 'INTERFACE=wg-test.1')
            script = script.replace(
                'clear_readiness() {',
                'install() { mkdir -p "${@: -1}"; }\n'
                'chown() { :; }\n'
                'sleep() { return 1; }\n'
                'clear_readiness() {',
            )
            probe = directory / "probe"
            probe.write_text(script)
            env = {**os.environ, "DATA": name, "CALLS": str(directory / "calls")}
            forward = [line.replace('"wg-arr"', '"wg-test.1"') for line in forward]
            nat = [line.replace('"wg-arr"', '"wg-test.1"') for line in nat]

            def run(fwd=forward, nat_input=nat, fail="", route_dev="wg-test.1"):
                (directory / "forward").write_text('\n'.join(fwd) + '\n')
                (directory / "nat").write_text('\n'.join(nat_input) + '\n')
                (directory / "calls").write_text('')
                ready.mkdir(exist_ok=True)
                marker = ready / "ready"
                marker.write_text("stale\n")
                result = subprocess.run(
                    ['bash', str(probe), 'publish'],
                    env={**env, "FAIL": fail, "ROUTE_DEV": route_dev},
                    capture_output=True, text=True,
                )
                if result.returncode:
                    self.assertFalse(marker.exists(), result.stderr)
                return result

            self.assertEqual(run().returncode, 0)
            self.assertEqual(
                (ready / "ready").read_text(),
                Path('/proc/sys/kernel/random/boot_id').read_text(),
            )
            self.assertEqual(
                (directory / "calls").read_text().splitlines(), ["forward", "nat"]
            )
            for failure in ("address", "route", "magicdns", "forward", "nat"):
                with self.subTest(failure=failure):
                    self.assertNotEqual(run(fail=failure).returncode, 0)
            self.assertNotEqual(run(route_dev="wg-testX1").returncode, 0)
            for rules, source, argument in (
                (forward_rules, forward, "fwd"), (nat_rules, nat, "nat_input")
            ):
                for original in rules:
                    rule = original.replace('"wg-arr"', '"wg-test.1"')
                    with self.subTest(rule=rule):
                        altered = [line for line in source if line != rule]
                        self.assertNotEqual(run(**{argument: altered}).returncode, 0)
                        # Additional predicates make a rule semantically different.
                        altered.append('    meta mark 42 ' + rule.strip())
                        self.assertNotEqual(run(**{argument: altered}).returncode, 0)

    def test_selected_tap_routing_rules_are_ordered_and_unselected_is_unchanged(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            selected_path = directory / "download.toml"
            peer_path = directory / "peer.toml"
            selected_path.write_text(self.tap_service())
            peer_path.write_text(
                self.tap_service(
                    name="peer",
                    uid=51998,
                    subid_start=519900000,
                    ipv4="10.253.98.2/30",
                    egress="",
                )
            )
            fleet = Fleet.build(
                [load_service(selected_path), load_service(peer_path)],
                egress=parse_fleet_fixture(self.write_fleet(directory), parse_fleet_egress),
            )
            artifacts = {
                artifact.path: artifact.content
                for artifact in compile_fleet(fleet)
            }

        selected_network = artifacts[
            Path("usr/lib/systemd/network/80-krun-51999.network")
        ]
        peer_network = artifacts[
            Path("usr/lib/systemd/network/80-krun-51998.network")
        ]
        expected = (
            ("10.0.0.0/8", 100),
            ("172.16.0.0/12", 101),
            ("192.168.0.0/16", 102),
            ("100.64.0.0/10", 103),
        )
        positions = []
        for destination, priority in expected:
            block = (
                "[RoutingPolicyRule]\n"
                "From=10.253.99.2/32\n"
                f"To={destination}\n"
                "Table=main\n"
                f"Priority={priority}"
            )
            self.assertIn(block, selected_network)
            positions.append(selected_network.index(block))
        vpn_block = (
            "[RoutingPolicyRule]\n"
            "From=10.253.99.2/32\n"
            "Table=51820\n"
            "Priority=200"
        )
        self.assertIn(vpn_block, selected_network)
        positions.append(selected_network.index(vpn_block))
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("[RoutingPolicyRule]", peer_network)

    def test_selected_filter_and_nat_are_fail_closed_after_peer_edges(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            selected_path = directory / "download.toml"
            peer_path = directory / "peer.toml"
            selected_path.write_text(self.tap_service())
            peer_path.write_text(
                self.tap_service(
                    name="peer",
                    uid=51998,
                    subid_start=519900000,
                    ipv4="10.253.98.2/30",
                    egress="",
                    consumers=("download",),
                )
            )
            fleet = Fleet.build(
                [load_service(selected_path), load_service(peer_path)],
                egress=parse_fleet_fixture(self.write_fleet(directory), parse_fleet_egress),
            )
            artifacts = {
                artifact.path: artifact.content
                for artifact in compile_fleet(fleet)
            }

        policy = artifacts[Path("etc/nftables/nas-krun-filter.nft")]
        nat = artifacts[Path("etc/nftables/nas-krun-nat.nft")]
        edge = (
            'iifname "krun-51999" oifname "krun-51998" '
            "ip saddr 10.253.99.2 ip daddr 10.253.98.2 "
            "tcp dport { 8080 } accept"
        )
        dns_tcp = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'ip daddr 100.100.100.100 oifname "tailscale0" '
            "tcp dport 53 accept"
        )
        dns_udp = dns_tcp.replace("tcp dport", "udp dport")
        vpn = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'ip daddr != 100.100.100.100 oifname "wg-arr" accept'
        )
        established_vpn = vpn.replace(
            " accept", " ct state established,related accept"
        )
        established_dns = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'ip daddr 100.100.100.100 oifname "tailscale0" '
            "tcp dport 53 ct state established,related accept"
        )
        established_peer = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'oifname "krun-51998" ct state established,related accept'
        )
        established_drop = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            "ct state established,related drop"
        )
        fleet_established = "ct state established,related accept"
        final_drop = 'iifname "krun-51999" ip saddr 10.253.99.2 drop'
        for rule in (
            established_vpn,
            established_dns,
            established_peer,
            established_drop,
            edge,
            dns_tcp,
            dns_udp,
            vpn,
            final_drop,
        ):
            self.assertIn(rule, policy)
        self.assertLess(policy.index(established_vpn), policy.index(established_drop))
        self.assertLess(policy.index(established_dns), policy.index(established_drop))
        self.assertLess(policy.index(established_peer), policy.index(established_drop))
        fleet_established_position = policy.index(
            f"    {fleet_established}\n",
            policy.index(established_drop) + len(established_drop),
        )
        self.assertLess(policy.index(established_drop), fleet_established_position)
        self.assertLess(fleet_established_position, policy.index(edge))
        self.assertLess(policy.index(edge), policy.index(dns_tcp))
        self.assertLess(policy.index(dns_udp), policy.index(vpn))
        self.assertLess(policy.index(vpn), policy.index(final_drop))
        self.assertNotIn(
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'oifname != "krun-51998"',
            policy,
        )
        self.assertIn(
            'iifname "krun-51998" ip saddr 10.253.98.2 '
            'oifname != "krun-51998" oifname != "krun-51999" accept',
            policy,
        )
        self.assertIn(
            'ip saddr 10.253.99.2 ip daddr 100.100.100.100 '
            'oifname "tailscale0" masquerade',
            nat,
        )
        self.assertIn(
            'ip saddr 10.253.99.2 ip daddr != 100.100.100.100 '
            'oifname "wg-arr" masquerade',
            nat,
        )
        self.assertNotIn(
            'ip saddr 10.253.99.2 oifname != "krun-51998" masquerade',
            nat,
        )
        self.assertIn(
            'ip saddr 10.253.98.2 oifname != "krun-51998" '
            'oifname != "krun-51999" masquerade',
            nat,
        )

    def test_synthetic_selected_and_ordinary_policy_is_nft_valid_and_fail_closed(self):
        if shutil.which("nft") is None or shutil.which("unshare") is None:
            self.skipTest("nft and unshare are required for isolated policy validation")

        preflight = subprocess.run(
            ["unshare", "--user", "--map-root-user", "--net", "true"],
            capture_output=True,
            text=True,
        )
        if preflight.returncode:
            self.skipTest(
                "unprivileged network namespaces unavailable: "
                + preflight.stderr.strip()
            )

        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            selected_path = directory / "selected.toml"
            ordinary_path = directory / "ordinary.toml"
            selected_path.write_text(
                self.tap_service(
                    name="selected",
                    uid=51999,
                    subid_start=519990000,
                    ipv4="10.253.99.2/30",
                )
            )
            ordinary_path.write_text(
                self.tap_service(
                    name="ordinary",
                    uid=51998,
                    subid_start=519900000,
                    ipv4="10.253.98.2/30",
                    egress="",
                )
            )
            fleet = Fleet.build(
                [load_service(selected_path), load_service(ordinary_path)],
                egress=parse_fleet_fixture(self.write_fleet(directory), parse_fleet_egress),
            )
            artifacts = {
                artifact.path: artifact.content
                for artifact in compile_fleet(fleet)
            }

        selected_network = artifacts[
            Path("usr/lib/systemd/network/80-krun-51999.network")
        ]
        ordinary_network = artifacts[
            Path("usr/lib/systemd/network/80-krun-51998.network")
        ]
        policy = artifacts[Path("etc/nftables/nas-krun-filter.nft")]
        nat = artifacts[Path("etc/nftables/nas-krun-nat.nft")]

        self.assertIn(
            "From=10.253.99.2/32\nTo=10.0.0.0/8\nTable=main\nPriority=100",
            selected_network,
        )
        self.assertIn(
            "From=10.253.99.2/32\nTable=51820\nPriority=200",
            selected_network,
        )
        self.assertNotIn("[RoutingPolicyRule]", ordinary_network)

        selected_vpn = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'ip daddr != 100.100.100.100 oifname "wg-arr" accept'
        )
        selected_drop = 'iifname "krun-51999" ip saddr 10.253.99.2 drop'
        established_drop = (
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            "ct state established,related drop"
        )
        ordinary_accept = (
            'iifname "krun-51998" ip saddr 10.253.98.2 '
            'oifname != "krun-51998" oifname != "krun-51999" accept'
        )
        self.assertIn(selected_vpn, policy)
        self.assertIn(selected_drop, policy)
        self.assertIn(established_drop, policy)
        self.assertIn(ordinary_accept, policy)
        fleet_established_position = policy.index(
            "    ct state established,related accept\n",
            policy.index(established_drop) + len(established_drop),
        )
        self.assertLess(policy.index(established_drop), fleet_established_position)
        self.assertLess(policy.index(selected_vpn), policy.index(selected_drop))
        self.assertNotIn(
            'iifname "krun-51999" ip saddr 10.253.99.2 '
            'oifname != "krun-51998"',
            policy,
        )

        self.assertIn(
            'ip saddr 10.253.99.2 ip daddr != 100.100.100.100 '
            'oifname "wg-arr" masquerade',
            nat,
        )
        self.assertIn(
            'ip saddr 10.253.98.2 oifname != "krun-51998" '
            'oifname != "krun-51999" masquerade',
            nat,
        )
        self.assertNotIn(
            'ip saddr 10.253.99.2 oifname != "krun-51998" '
            'oifname != "krun-51999" masquerade',
            nat,
        )

        nft_input = "table inet test_filter {\n" + policy + "}\n" + nat
        result = subprocess.run(
            [
                "unshare",
                "--user",
                "--map-root-user",
                "--net",
                "nft",
                "-c",
                "-f",
                "-",
            ],
            input=nft_input,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_policy_uses_the_declared_interface_and_route_table(self):
        alternate = MULLVAD.replace('interface = "wg-arr"', 'interface = "wg-test"')
        alternate = alternate.replace("route-table = 51820", "route-table = 54321")
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            selected_path = directory / "download.toml"
            selected_path.write_text(self.tap_service())
            fleet = Fleet.build(
                [load_service(selected_path)],
                egress=parse_fleet_fixture(self.write_fleet(directory, alternate), parse_fleet_egress),
            )
            artifacts = {
                artifact.path: artifact.content
                for artifact in compile_fleet(fleet)
            }

        policy = artifacts[Path("etc/nftables/nas-krun-filter.nft")]
        nat = artifacts[Path("etc/nftables/nas-krun-nat.nft")]
        readiness = artifacts[
            Path("usr/local/bin/nas-egress-mullvad-readiness.sh")
        ]
        self.assertIn('oifname "wg-test" accept', policy)
        self.assertNotIn('oifname "wg-arr" accept', policy)
        self.assertIn('oifname "wg-test" masquerade', nat)
        self.assertNotIn('oifname "wg-arr" masquerade', nat)
        self.assertIn('INTERFACE=wg-test', readiness)
        self.assertIn('ROUTE_TABLE=54321\n', readiness)

    def test_only_mullvad_tap_services_get_the_egress_wait(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            path = directory / "download.toml"
            path.write_text(self.tap_service())
            service = load_service(path)
            fleet = Fleet.build(
                [service],
                egress=parse_fleet_fixture(self.write_fleet(directory), parse_fleet_egress),
            )
            selected = compile_fleet(fleet)[0].content
            self.assertIn("/run/nas-egress/mullvad/ready 60 1", selected)

        current = current_fleet()
        current_artifacts = {
            artifact.path: artifact.content
            for artifact in compile_fleet(current)
        }
        for service in current.services:
            artifact = current_artifacts[
                Path(
                    "etc/containers/systemd/users/"
                    f"{service.host.uid}/{service.info.name}.container"
                )
            ]
            selected = getattr(service.krun, "egress", None) == "mullvad"
            assertion = self.assertIn if selected else self.assertNotIn
            assertion("/run/nas-egress/mullvad/ready", artifact)

    def test_egress_manifest_is_empty_without_fleet_egress(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            path = directory / "download.toml"
            path.write_text(self.tap_service(egress=""))
            service = load_service(path)
            artifacts = {
                artifact.path: artifact.content
                for artifact in compile_fleet(Fleet.build([service]))
            }
            manifest = artifacts[
                Path("usr/share/nas/fleet/egress-units.list")
            ]
        self.assertNotIn("nas-egress-mullvad.service", manifest)

    def test_manifest_and_distributor_preserve_root_secret_ownership_contract(self):
        fleet = current_fleet()
        artifacts = {
            artifact.path: artifact.content for artifact in compile_fleet(fleet)
        }
        manifest = artifacts[Path("usr/share/nas/fleet/secrets.tsv")]
        rows = [
            line.split("\t")
            for line in manifest.splitlines()
            if line and not line.startswith("#")
        ]
        self.assertIn(["mullvad", "root", "mullvad-private-key"], rows)

        distributor = (
            REPO / "overlay-root/usr/local/bin/sops-distribute-secrets.sh"
        ).read_text()
        self.assertIn('chown "${user}:${user}" "${tmp}"', distributor)
        self.assertIn('chmod 0400 "${tmp}"', distributor)
        self.assertIn("Root-owned consumers therefore receive root:root", distributor)
        self.assertNotIn("PrivateKey =", distributor)

        for artifact in artifacts.values():
            self.assertNotIn("PrivateKey =", artifact)

    def test_service_egress_requires_fleet_config(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            path = directory / "download.toml"
            path.write_text(self.tap_service())
            service = load_service(path)

        with self.assertRaisesRegex(ConfigError, "requires .*fleet config"):
            Fleet.build([service])

    def test_verify_sops_requires_the_fleet_egress_secret(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            service_path = directory / "download.toml"
            service_path.write_text(self.tap_service())
            service = load_service(service_path)
            fleet = Fleet.build(
                [service],
                egress=parse_fleet_fixture(self.write_fleet(directory), parse_fleet_egress),
            )
            sops_path = directory / "secrets.sops.yaml"
            sops_path.write_text("other-secret: ENC[test]\n")

            with self.assertRaisesRegex(
                ConfigError,
                "_fleet.toml: secret 'mullvad-private-key'",
            ):
                verify_sops(fleet, sops_path)

    def test_rejects_unknown_egress_value(self):
        with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
            directory = Path(directory_name)
            path = directory / "download.toml"
            path.write_text(self.tap_service(egress='egress = "other"'))
            with self.assertRaisesRegex(ConfigError, 'must be "mullvad"'):
                load_service(path)

    def test_rejects_invalid_mullvad_fields(self):
        cases = {
            "interface": 'interface = "interface-name-is-too-long"',
            "address": 'address = "10.72.38.9/31"',
            "peer key": 'peer-public-key = "not-base64"',
            "endpoint": 'endpoint = "[::1]:3094"',
            "secret": 'secret = "bad secret"',
            "route table": "route-table = 0",
            "reserved route table": "route-table = 255",
            "non-WireGuard interface": 'interface = "tailscale0"',
        }
        for label, replacement in cases.items():
            with self.subTest(label=label):
                source = MULLVAD
                key = replacement.split(" = ", 1)[0]
                source = "\n".join(
                    replacement if line.startswith(key + " = ") else line
                    for line in source.splitlines()
                )
                with tempfile.TemporaryDirectory(dir=REPO) as directory_name:
                    path = self.write_fleet(Path(directory_name), source)
                    with self.assertRaises(ConfigError):
                        parse_fleet_fixture(path, parse_fleet_egress)


if __name__ == "__main__":
    unittest.main()
