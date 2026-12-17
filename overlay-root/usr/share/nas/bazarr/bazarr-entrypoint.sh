#!/usr/bin/env bash
# ABOUTME: Starts Bazarr under the NAS libkrun identity with filtered CA trust.

set -euo pipefail

# Sidecar subtitles must stay writable by the shared media group.
umask 002

effective_uid="$(id -u)"
effective_gid="$(id -g)"
if [[ "${effective_uid}" == 0 ]]; then
    exec s6-setuidgid 1000:1000 "$0" "$@"
fi
if [[ "${effective_uid}:${effective_gid}" != 1000:1000 ]]; then
    printf 'bazarr entrypoint: unsupported effective identity %s:%s; expected 1000:1000\n' \
        "${effective_uid}" "${effective_gid}" >&2
    exit 1
fi

nas_ca_dir="$(mktemp -d "${TMPDIR:-/tmp}/nas-ca.XXXXXX")"
filtered_system_ca="${nas_ca_dir}/ca-certificates.crt"
filtered_certifi_ca="${nas_ca_dir}/certifi-cacert.pem"
empty_cert_dir="$(mktemp -d "${TMPDIR:-/tmp}/nas-ca-empty.XXXXXX")"
certifi_source="$(PYTHONPATH=/app/bazarr/bin/libs /lsiopy/bin/python3 -c 'import certifi; print(certifi.where())')"
readonly nas_ca_dir filtered_system_ca filtered_certifi_ca empty_cert_dir certifi_source

/usr/share/nas/bazarr/filter-ca-bundle.sh \
    /etc/ssl/certs/ca-certificates.crt "${filtered_system_ca}"
/usr/share/nas/bazarr/filter-ca-bundle.sh \
    "${certifi_source}" "${filtered_certifi_ca}"

export SSL_CERT_FILE="${filtered_system_ca}"
export SSL_CERT_DIR="${empty_cert_dir}"
export REQUESTS_CA_BUNDLE="${filtered_certifi_ca}"
export CURL_CA_BUNDLE="${filtered_certifi_ca}"
export NAS_FILTERED_CERTIFI_BUNDLE="${filtered_certifi_ca}"
export PYTHONPATH="/usr/share/nas/bazarr${PYTHONPATH:+:${PYTHONPATH}}"

# Use the image's virtualenv directly because this bypasses its s6 init.
cd /app/bazarr/bin
exec /lsiopy/bin/python3 /app/bazarr/bin/bazarr.py --no-update --config /config "$@"
