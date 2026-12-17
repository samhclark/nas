#!/usr/bin/env bash
# ABOUTME: Adapts Sonarr to libkrun and filters untrusted CA trust anchors.

set -euo pipefail

umask 002

effective_uid="$(id -u)"
effective_gid="$(id -g)"
readonly effective_uid effective_gid

case "${effective_uid}" in
    0)
        exec s6-setuidgid 1000:1000 "$0" "$@"
        ;;
    1000)
        if [[ "${effective_gid}" != 1000 ]]; then
            printf '%s\n' \
                "sonarr entrypoint: unsupported identity ${effective_uid}:${effective_gid}; " \
                "UID 1000 requires GID 1000" >&2
            exit 1
        fi
        nas_ca_dir="$(mktemp -d "${TMPDIR:-/tmp}/nas-ca.XXXXXX")"
        filtered_system_ca="${nas_ca_dir}/ca-certificates.crt"
        empty_cert_dir="$(mktemp -d "${TMPDIR:-/tmp}/nas-ca-empty.XXXXXX")"
        /usr/share/nas/sonarr/filter-ca-bundle.sh \
            /etc/ssl/certs/ca-certificates.crt "${filtered_system_ca}"
        export SSL_CERT_FILE="${filtered_system_ca}"
        export SSL_CERT_DIR="${empty_cert_dir}"
        exec /app/sonarr/bin/Sonarr -nobrowser -data=/config "$@"
        ;;
    *)
        printf '%s\n' \
            "sonarr entrypoint: unsupported effective identity ${effective_uid}:${effective_gid}; " \
            "expected root or 1000:1000" >&2
        exit 1
        ;;
esac
