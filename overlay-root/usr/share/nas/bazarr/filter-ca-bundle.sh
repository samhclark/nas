#!/usr/bin/env bash
# ABOUTME: Removes eMudhra/emSign trust anchors from a PEM CA bundle.

set -euo pipefail

if [[ "$#" -ne 2 ]]; then
    printf 'usage: %s INPUT OUTPUT\n' "$0" >&2
    exit 2
fi

readonly input="$1"
readonly output="$2"
readonly validator="${BASH_SOURCE[0]%/*}/validate-ca-certificate"

if [[ ! -r "${input}" ]]; then
    printf 'CA filter: cannot read input bundle %s\n' "${input}" >&2
    exit 1
fi

# These are the four public eMudhra/emSign roots present in the pinned media
# automation images. The DER string check below also catches any intermediate
# or cross-signed variant that carries the eMudhra/emSign names.
blocked_hash() {
    case "$1" in
        40f6af0346a99aa1cd1d555a4e9cce62c7f9634603ee406615833dc8c8d00367|\
        125609aa301da0a249b97a8239cb6a34216f44dcac9f3954b14292f2e8c8608f|\
        86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b|\
        bc4d809b15189d78db3e1d8cf4f9726a795da1643ca5f1358e1ddb0edc0d7eb3)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

der_file=""
cleanup() {
    if [[ -n "${der_file}" ]]; then
        rm -f -- "${der_file}"
    fi
}
trap cleanup EXIT

der_file="$(mktemp "${output}.der.XXXXXX")"
umask 077
: >"${output}"

in_certificate=false
block=""
payload=""
pending=""
while IFS= read -r line || [[ -n "${line}" ]]; do
    line="${line%$'\r'}"
    if [[ "${in_certificate}" == false && "${line}" == "-----BEGIN CERTIFICATE-----" ]]; then
        in_certificate=true
        block="${line}"$'\n'
        payload=""
        continue
    fi
    if [[ "${in_certificate}" == true ]]; then
        block+="${line}"$'\n'
        if [[ "${line}" == "-----END CERTIFICATE-----" ]]; then
            if [[ -z "${payload}" ]]; then
                printf 'CA filter: empty certificate in %s\n' "${input}" >&2
                exit 1
            fi
            if ! printf '%s' "${payload}" | base64 -d >"${der_file}"; then
                printf 'CA filter: invalid PEM certificate in %s\n' "${input}" >&2
                exit 1
            fi
            if ! "${validator}" "${der_file}"; then
                printf 'CA filter: invalid X.509 certificate in %s\n' "${input}" >&2
                exit 1
            fi
            der_hash="$(sha256sum "${der_file}" | cut -d' ' -f1)"
            if ! blocked_hash "${der_hash}" && ! grep -aiE 'emSign|eMudhra' "${der_file}" >/dev/null; then
                printf '%s%s' "${pending}" "${block}" >>"${output}"
            fi
            in_certificate=false
            block=""
            payload=""
            pending=""
        else
            payload+="${line}"$'\n'
        fi
    else
        pending+="${line}"$'\n'
    fi
done <"${input}"

if [[ "${in_certificate}" == true ]]; then
    printf 'CA filter: truncated certificate in %s\n' "${input}" >&2
    exit 1
fi
printf '%s' "${pending}" >>"${output}"

if ! grep -E '^-----BEGIN CERTIFICATE-----$' "${output}" >/dev/null; then
    printf 'CA filter: output %s contains no certificates\n' "${output}" >&2
    exit 1
fi
