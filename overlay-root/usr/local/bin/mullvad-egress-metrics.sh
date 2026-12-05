#!/bin/bash
# ABOUTME: Exports Mullvad post-quantum egress readiness and WireGuard handshake
# state as Prometheus textfile metrics. Runs as root so handshake state is
# readable; the node_exporter textfile collector serves the result.

set -euo pipefail

INTERFACE="wg-arr"
READY_DIR="/run/nas-egress/mullvad"
READY_FILE="${READY_DIR}/ready"
BOOT_ID_FILE="/proc/sys/kernel/random/boot_id"
TEXTFILE_DIR="/var/lib/prometheus/node-exporter"
PROM_FILE="${TEXTFILE_DIR}/mullvad_egress.prom"
TMP_FILE="${PROM_FILE}.$$"

cleanup() {
    rm -f "${TMP_FILE}"
}
trap cleanup EXIT

# The readiness marker contains the boot ID that passed the post-quantum
# handshake and policy checks. A marker from an earlier boot must never count.
ready=0
if [[ -r "${READY_FILE}" ]]; then
    ready_boot=""
    current_boot=""
    read -r ready_boot < "${READY_FILE}" || true
    read -r current_boot < "${BOOT_ID_FILE}" || true
    if [[ -n "${ready_boot}" && "${ready_boot}" == "${current_boot}" ]]; then
        ready=1
    fi
fi

interface_up=0
handshake_timestamp=""
if /usr/bin/ip link show dev "${INTERFACE}" >/dev/null 2>&1; then
    interface_up=1
    # The egress declaration has one peer. Keep the newest numeric timestamp so
    # a malformed or "never" entry cannot mask a real handshake.
    while read -r _peer timestamp; do
        [[ "${timestamp}" =~ ^[0-9]+$ ]] || continue
        if [[ -z "${handshake_timestamp}" ]] || (( timestamp > handshake_timestamp )); then
            handshake_timestamp="${timestamp}"
        fi
    done < <(/usr/bin/wg show "${INTERFACE}" latest-handshakes 2>/dev/null || true)
fi

mkdir -p "${TEXTFILE_DIR}"

{
    echo "# HELP nas_egress_mullvad_ready Mullvad post-quantum egress readiness for the current boot (1=ready, 0=not ready)"
    echo "# TYPE nas_egress_mullvad_ready gauge"
    printf 'nas_egress_mullvad_ready %s\n' "${ready}"

    echo "# HELP nas_egress_mullvad_interface_up WireGuard egress interface presence (1=present, 0=absent)"
    echo "# TYPE nas_egress_mullvad_interface_up gauge"
    printf 'nas_egress_mullvad_interface_up %s\n' "${interface_up}"

    if [[ -n "${handshake_timestamp}" ]]; then
        now="$(/usr/bin/date +%s)"
        age=$(( now - handshake_timestamp ))
        # A never-handshaked peer reports timestamp 0; clamp clock drift only.
        if (( age < 0 )); then
            age=0
        fi
        echo "# HELP nas_egress_mullvad_handshake_timestamp_seconds Unix timestamp of the most recent WireGuard handshake"
        echo "# TYPE nas_egress_mullvad_handshake_timestamp_seconds gauge"
        printf 'nas_egress_mullvad_handshake_timestamp_seconds %s\n' "${handshake_timestamp}"
        echo "# HELP nas_egress_mullvad_handshake_age_seconds Seconds since the most recent WireGuard handshake"
        echo "# TYPE nas_egress_mullvad_handshake_age_seconds gauge"
        printf 'nas_egress_mullvad_handshake_age_seconds %s\n' "${age}"
    fi
} > "${TMP_FILE}"

# Atomic replace so node_exporter never reads a partial file.
mv "${TMP_FILE}" "${PROM_FILE}"
chmod 644 "${PROM_FILE}"
