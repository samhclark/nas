#!/bin/bash
# ABOUTME: Ensures a rootless service account has the state
# required for a lingering user manager.

set -euo pipefail

if (( $# < 4 )); then
    echo "Usage: $0 username uid subid-start subid-count [supplemental-gid ...]" >&2
    exit 2
fi
USER_NAME="$1"
USER_UID="$2"
USER_SUBID_START="$3"
USER_SUBID_COUNT="$4"
shift 4
if [[ ! "${USER_NAME}" =~ ^_nas_[a-z0-9]{1,26}$ ]] ||
   [[ ! "${USER_UID}" =~ ^[0-9]+$ || ! "${USER_SUBID_START}" =~ ^[0-9]+$ || ! "${USER_SUBID_COUNT}" =~ ^[0-9]+$ ]]; then
    echo "Invalid account arguments" >&2
    exit 2
fi
for gid in "$@"; do
    if [[ ! "${gid}" =~ ^[0-9]+$ ]]; then
        echo "Invalid supplemental GID: ${gid}" >&2
        exit 2
    fi
done
USER_HOME="/var/home/${USER_NAME}"
USER_SHELL="/sbin/nologin"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

ensure_primary_subid_entry() {
    local file="$1"
    local expected="${USER_NAME}:${USER_SUBID_START}:${USER_SUBID_COUNT}"
    local current

    if [[ ! -e "${file}" ]]; then
        install -o root -g root -m 0644 /dev/null "${file}"
    fi

    current="$(grep -E "^${USER_NAME}:" "${file}" || true)"

    if [[ -z "${current}" ]]; then
        log "Adding ${expected} to ${file}"
        printf '%s\n' "${expected}" >> "${file}"
        return
    fi

    if ! grep -Fqx "${expected}" "${file}"; then
        log "Leaving existing ${file} entry for ${USER_NAME}: ${current}"
    fi
}

ensure_exact_subid_entry() {
    local file="$1"
    local start="$2"
    local count="$3"
    local expected="${USER_NAME}:${start}:${count}"

    if ! grep -Fqx "${expected}" "${file}"; then
        log "Adding ${expected} to ${file}"
        printf '%s\n' "${expected}" >> "${file}"
    fi
}

if ! getent passwd "${USER_NAME}" >/dev/null; then
    log "User ${USER_NAME} does not exist yet, skipping"
    exit 0
fi

shadow_entry="$(getent shadow "${USER_NAME}" || true)"
shadow_password_field="${shadow_entry#*:}"
shadow_password_field="${shadow_password_field%%:*}"

if [[ -z "${shadow_password_field}" || "${shadow_password_field}" == "!"* ]]; then
    log "Resetting ${USER_NAME} to an invalid but not fully locked password marker"
    usermod --password '*' "${USER_NAME}"
fi

log "Clearing account expiry for ${USER_NAME}"
chage --expiredate -1 "${USER_NAME}"

current_home="$(getent passwd "${USER_NAME}" | cut -d: -f6)"
if [[ "${current_home}" != "${USER_HOME}" ]]; then
    log "Resetting home for ${USER_NAME} to ${USER_HOME}"
    usermod --home "${USER_HOME}" "${USER_NAME}"
fi

current_shell="$(getent passwd "${USER_NAME}" | cut -d: -f7)"
if [[ "${current_shell}" != "${USER_SHELL}" ]]; then
    log "Resetting shell for ${USER_NAME} to ${USER_SHELL}"
    usermod --shell "${USER_SHELL}" "${USER_NAME}"
fi

ensure_primary_subid_entry /etc/subuid
ensure_primary_subid_entry /etc/subgid
for gid in "$@"; do
    ensure_exact_subid_entry /etc/subgid "${gid}" "1"
done


if systemctl is-failed --quiet "user@${USER_UID}.service"; then
    log "Retrying user@${USER_UID}.service after account setup"
    systemctl reset-failed "user@${USER_UID}.service"
    systemctl start "user@${USER_UID}.service"
fi
