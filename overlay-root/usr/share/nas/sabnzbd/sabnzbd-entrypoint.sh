#!/usr/bin/env bash
# ABOUTME: Adapts SABnzbd to libkrun with filtered CA trust stores.

set -euo pipefail

# SABnzbd writes into the fleet-shared media tree. Keep newly created
# directories and files writable by Radarr/Sonarr through group 52000.
umask 002

effective_uid="$(id -u)"
effective_gid="$(id -g)"
readonly effective_uid effective_gid

if [[ -e /proc/net/if_inet6 ]]; then
    readonly family="::"
else
    readonly family="0.0.0.0"
fi

case "${effective_uid}" in
    0)
        exec s6-setuidgid 1000:1000 "$0" "$@"
        ;;
    1000)
        if [[ "${effective_gid}" != 1000 ]]; then
            printf '%s\n' \
                "sabnzbd entrypoint: unsupported identity ${effective_uid}:${effective_gid}; " \
                "UID 1000 requires GID 1000" >&2
            exit 1
        fi
        nas_ca_dir="$(mktemp -d "${TMPDIR:-/tmp}/nas-ca.XXXXXX")"
        filtered_system_ca="${nas_ca_dir}/ca-certificates.crt"
        filtered_certifi_ca="${nas_ca_dir}/certifi-cacert.pem"
        empty_cert_dir="$(mktemp -d "${TMPDIR:-/tmp}/nas-ca-empty.XXXXXX")"
        certifi_source="$(python3 -c 'import certifi; print(certifi.where())')"
        readonly nas_ca_dir filtered_system_ca filtered_certifi_ca empty_cert_dir certifi_source

        /usr/share/nas/sabnzbd/filter-ca-bundle.sh \
            /etc/ssl/certs/ca-certificates.crt "${filtered_system_ca}"
        /usr/share/nas/sabnzbd/filter-ca-bundle.sh \
            "${certifi_source}" "${filtered_certifi_ca}"

        export SSL_CERT_FILE="${filtered_system_ca}"
        export SSL_CERT_DIR="${empty_cert_dir}"
        export REQUESTS_CA_BUNDLE="${filtered_certifi_ca}"
        export CURL_CA_BUNDLE="${filtered_certifi_ca}"
        export NAS_FILTERED_CERTIFI_BUNDLE="${filtered_certifi_ca}"
        export PYTHONPATH="/usr/share/nas/sabnzbd${PYTHONPATH:+:${PYTHONPATH}}"

        python3 /usr/share/nas/sabnzbd/ensure-host-whitelist.py \
            /config/sabnzbd.ini
        exec python3 /app/sabnzbd/SABnzbd.py --config-file /config \
            --server "${family}" --console "$@"
        ;;
    *)
        printf '%s\n' \
            "sabnzbd entrypoint: unsupported identity ${effective_uid}:${effective_gid}; " \
            "expected root or 1000:1000" >&2
        exit 1
        ;;
esac
