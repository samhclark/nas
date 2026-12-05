"""Render host-side egress readiness artifacts."""

from __future__ import annotations

from .headers import generated_header
from .model import Fleet, MullvadEgress


MULLVAD_API_ADDRESS = "10.64.0.1"


def mullvad_readiness_script(fleet: Fleet) -> str:
    """Render the current-boot readiness boundary for the Mullvad link."""
    if fleet.egress is None:
        raise ValueError("Mullvad readiness requires fleet egress")
    egress = fleet.egress
    selected = tuple(
        service for service in fleet.services
        if service.krun.egress == "mullvad"
    )
    selected_taps = " ".join(f'"{service.tap_name}"' for service in selected)
    selected_guests = " ".join(
        f'"{service.tap_guest.ip}"' for service in selected
    )
    return f'''#!/bin/bash
{generated_header("_fleet.toml")}

set -euo pipefail

READY_DIR=/run/nas-egress/mullvad
READY_FILE="${{READY_DIR}}/ready"
READY_TEMP="${{READY_FILE}}.tmp"
INTERFACE={egress.interface}
ADDRESS={egress.address}
ROUTE_TABLE={egress.route_table}
PEER={egress.peer_public_key}
ENDPOINT={egress.endpoint_address}:{egress.endpoint_port}
API_ADDRESS={MULLVAD_API_ADDRESS}
MAGICDNS=100.100.100.100
SELECTED_TAPS=({selected_taps})
SELECTED_GUESTS=({selected_guests})
MAX_WAIT_SECONDS=60

clear_readiness() {{
    rm -f "${{READY_FILE}}" "${{READY_TEMP}}"
}}

trap 'clear_readiness' ERR
trap 'clear_readiness; exit 1' HUP INT TERM

latest_handshake() {{
    local peer timestamp
    read -r peer timestamp <<<"$(/usr/bin/wg show "$INTERFACE" latest-handshakes)"
    [[ "$peer" == "$PEER" && "$timestamp" =~ ^[0-9]+$ ]] || return 1
    printf '%s\\n' "$timestamp"
}}

connect_tunnel() {{
    clear_readiness
    /usr/bin/ip link add dev "$INTERFACE" type wireguard
    /usr/bin/wg set "$INTERFACE" private-key "$CREDENTIALS_DIRECTORY/mullvad-key" \\
        fwmark "$ROUTE_TABLE" peer "$PEER" endpoint "$ENDPOINT" allowed-ips "$API_ADDRESS/32"
    /usr/bin/ip -4 address add "$ADDRESS" dev "$INTERFACE"
    /usr/bin/ip link set dev "$INTERFACE" addrgenmode none up

    # The registered key can reach only the relay's in-tunnel upgrade API.
    /usr/bin/ip -4 route add "$API_ADDRESS/32" dev "$INTERFACE"
    /usr/bin/mullvad-upgrade-tunnel -wg-interface "$INTERFACE" -kem cme-mlkem \\
        -api-address "$API_ADDRESS:1337"
    # A fresh connection verifies the upgraded tunnel even if it already handshook.
    /usr/bin/timeout 30 /bin/bash -c 'exec 3<>"/dev/tcp/$1/1337"' _ "$API_ADDRESS"
    /usr/bin/ip -4 route del "$API_ADDRESS/32" dev "$INTERFACE"
    /usr/bin/wg set "$INTERFACE" peer "$PEER" allowed-ips 0.0.0.0/0 persistent-keepalive 25
    /usr/bin/ip -4 route add default dev "$INTERFACE" table "$ROUTE_TABLE"
    echo "nas-egress-mullvad: post-quantum WireGuard tunnel verified"
}}

monitor_tunnel() {{
    local handshake
    /usr/bin/systemd-notify --ready
    while sleep 30; do
        handshake=$(latest_handshake)
        if (( $(date +%s) - handshake > 240 )); then
            echo "nas-egress-mullvad: WireGuard handshake is stale, reconnecting" >&2
            return 1
        fi
    done
}}

interface_policy_ready() {{
    /usr/bin/ip -4 -o address show dev "${{INTERFACE}}" \\
        | /usr/bin/awk -v address="${{ADDRESS}}" '$4 == address {{ found=1 }} END {{ exit !found }}' || return 1

    /usr/bin/ip -4 route show table "${{ROUTE_TABLE}}" default \\
        | /usr/bin/awk -v interface="${{INTERFACE}}" \\
            '$1 == "default" {{ for (i = 2; i < NF; i++) if ($i == "dev" && $(i+1) == interface) found=1 }} END {{ exit !found }}' || return 1

    /usr/bin/ip -4 route get "${{MAGICDNS}}" \\
        | /usr/bin/awk '$0 ~ /(^|[[:space:]])dev tailscale0([[:space:]]|$)/ {{ found=1 }} END {{ exit !found }}' || return 1

    forward_rules=$(/usr/bin/nft list chain inet filter nas_krun_forward) || return 1
    nat_rules=$(/usr/bin/nft list chain ip nas_krun_nat postrouting) || return 1
    forward_rules=$(sed 's/^[[:space:]]*//; s/[[:space:]]*$//' <<<"${{forward_rules}}") || return 1
    nat_rules=$(sed 's/^[[:space:]]*//; s/[[:space:]]*$//' <<<"${{nat_rules}}") || return 1
    grep -Fxq "oifname \\\"${{INTERFACE}}\\\" ip daddr ${{API_ADDRESS}} drop" <<<"${{forward_rules}}" || return 1
    for index in "${{!SELECTED_TAPS[@]}}"; do
        tap="${{SELECTED_TAPS[$index]}}"
        guest="${{SELECTED_GUESTS[$index]}}"
        grep -Fxq "iifname \\\"${{tap}}\\\" ip saddr ${{guest}} ip daddr ${{MAGICDNS}} oifname \\\"tailscale0\\\" tcp dport 53 accept" <<<"${{forward_rules}}" || return 1
        grep -Fxq "iifname \\\"${{tap}}\\\" ip saddr ${{guest}} ip daddr ${{MAGICDNS}} oifname \\\"tailscale0\\\" udp dport 53 accept" <<<"${{forward_rules}}" || return 1
        grep -Fxq "iifname \\\"${{tap}}\\\" ip saddr ${{guest}} ip daddr != ${{MAGICDNS}} oifname \\\"${{INTERFACE}}\\\" accept" <<<"${{forward_rules}}" || return 1
        grep -Fxq "iifname \\\"${{tap}}\\\" ip saddr ${{guest}} drop" <<<"${{forward_rules}}" || return 1
        grep -Fxq "ip saddr ${{guest}} ip daddr ${{MAGICDNS}} oifname \\\"tailscale0\\\" masquerade" <<<"${{nat_rules}}" || return 1
        grep -Fxq "ip saddr ${{guest}} ip daddr != ${{MAGICDNS}} oifname \\\"${{INTERFACE}}\\\" masquerade" <<<"${{nat_rules}}" || return 1
    done
}}

publish_readiness() {{
    install -d -o root -g root -m 0755 "${{READY_DIR}}"
    # A marker from an earlier boot must never authorize a selected guest.
    clear_readiness
    echo "nas-egress-mullvad: waiting up to ${{MAX_WAIT_SECONDS}} seconds for interface and policy readiness"

    deadline=$((SECONDS + MAX_WAIT_SECONDS))
    while (( SECONDS < deadline )); do
        if interface_policy_ready; then
            read -r boot_id < /proc/sys/kernel/random/boot_id
            printf '%s\\n' "${{boot_id}}" > "${{READY_TEMP}}"
            chown root:root "${{READY_TEMP}}"
            chmod 0644 "${{READY_TEMP}}"
            mv -f "${{READY_TEMP}}" "${{READY_FILE}}"
            echo "nas-egress-mullvad: interface and policy readiness published for this boot"
            return 0
        fi
        sleep 1
    done

    echo "nas-egress-mullvad: interface and policy readiness timed out" >&2
    return 1
}}

case "${{1:-}}" in
    connect)
        connect_tunnel
        ;;
    publish)
        publish_readiness
        ;;
    run)
        publish_readiness
        monitor_tunnel
        ;;
    clear)
        clear_readiness
        if /usr/bin/ip link show dev "$INTERFACE" >/dev/null 2>&1; then
            /usr/bin/ip link delete dev "$INTERFACE"
        fi
        ;;
    *)
        echo "usage: $0 connect|publish|run|clear" >&2
        exit 2
        ;;
esac
'''


def mullvad_readiness_unit(egress: MullvadEgress) -> str:
    """Render the system-level current-boot egress readiness unit."""
    dependencies = (
        "sops-distribute-secrets.service systemd-networkd.service "
        "nftables.service tailscaled.service"
    )
    return "\n".join(
        [
            generated_header("_fleet.toml"),
            "[Unit]",
            "Description=Establish post-quantum Mullvad egress",
            f"Requires={dependencies}",
            f"BindsTo={dependencies}",
            f"After={dependencies}",
            f"PartOf={dependencies}",
            "",
            "[Service]",
            "Type=notify",
            "NotifyAccess=all",
            f"LoadCredential=mullvad-key:/run/nas-secrets/mullvad/{egress.secret_name}",
            "Environment=NO_PROXY=*",
            "ExecStartPre=/usr/local/bin/nas-egress-mullvad-readiness.sh connect",
            "ExecStart=/usr/local/bin/nas-egress-mullvad-readiness.sh run",
            "ExecStopPost=/usr/local/bin/nas-egress-mullvad-readiness.sh clear",
            "Restart=on-failure",
            "RestartSec=15",
            "TimeoutStartSec=120",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )
