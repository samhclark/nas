#!/usr/bin/env bash
# ABOUTME: Adds generated fleet storage masks to the isolated VM fixture.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cat "${repo}/tests/vm-smoke.bu"
while IFS= read -r unit || [[ -n "${unit}" ]]; do
    [[ -z "${unit}" || "${unit}" == \#* ]] && continue
    [[ "${unit}" =~ ^[a-zA-Z0-9_.@-]+\.service$ ]] || {
        printf 'Invalid fleet storage unit: %s\n' "${unit}" >&2
        exit 1
    }
    printf '    - name: %s\n      mask: true\n' "${unit}"
done < "${repo}/overlay-root/usr/share/nas/fleet/storage-units.list"
