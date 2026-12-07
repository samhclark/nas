#!/usr/bin/env bash
# ABOUTME: Starts a persistent smolvm development guest and opens a shell in its NAS clone.
set -euo pipefail
umask 077

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

action=${1:-shell}
if (( $# )); then
    shift
fi
case $action in
    shell|stop|install-brew) (( $# == 0 )) || fail "Unexpected arguments for $action." ;;
    exec) (( $# > 0 )) || fail 'Supply a guest command.' ;;
    *) fail 'Usage: nas-dev.sh shell|exec COMMAND...|install-brew|stop' ;;
esac

smolvm=${SMOLVM:-smolvm}
command -v "$smolvm" >/dev/null || fail 'Install smolvm 1.39.6 or newer.'
repo=$(git -C "$(dirname -- "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
state=$(realpath -m -- "${NAS_DEV_STATE:-${XDG_DATA_HOME:-$HOME/.local/share}/nas-dev}")
case "$state/" in "$repo/"*) fail 'Set NAS_DEV_STATE outside this checkout.' ;; esac
[[ $state != *:* ]] || fail 'NAS_DEV_STATE cannot contain a colon.'

machine() {
    local operation=$1
    shift
    "$smolvm" machine "$operation" --state-dir "$state/smolvm" --name nas-dev "$@"
}

if [[ $action == stop ]]; then
    [[ -d $state ]] || exit 0
    (
        flock -x 9
        machine stop
    ) 9>"$state/launch.lock"
    exit
fi

host_uid=$(id -u)
(( host_uid >= 1000 )) || fail 'Run nas-dev as a regular user with a UID of at least 1000.'
[[ -r /dev/kvm && -w /dev/kvm ]] || fail 'The host must expose writable /dev/kvm.'

mkdir -p -- "$state"
(
    flock -x 9
    checkout=$state/checkout
    if [[ ! -e $checkout ]]; then
        seed=$(mktemp -d "$state/seed.XXXXXXXX")
        trap 'rm -rf -- "$seed"' EXIT
        (umask 022; git -c core.hooksPath=/dev/null clone --no-local --single-branch --template= -- "$repo" "$seed")
        seed_git=(git -c core.hooksPath=/dev/null -C "$seed")
        "${seed_git[@]}" remote remove origin
        "${seed_git[@]}" fetch --no-write-fetch-head --no-tags -- "$repo" \
            'refs/heads/*:refs/remotes/snapshot/local/*' \
            'refs/remotes/*:refs/remotes/snapshot/remotes/*'
        "${seed_git[@]}" switch -C nas-dev
        mv -T -- "$seed" "$checkout"
    fi
    [[ -d $checkout/.git && ! -L $checkout && ! -L $checkout/.git ]] ||
        fail 'The nas-dev checkout must be a standalone clone.'

    if ! machine status --json >/dev/null 2>&1; then
        provision=$(cat -- "$repo/scripts/nas-dev-provision.sh")
        model_socket=()
        enable_model=0
        if [[ -n ${NAS_DEV_MODEL_SOCKET:-} ]]; then
            [[ -S $NAS_DEV_MODEL_SOCKET ]] || fail 'NAS_DEV_MODEL_SOCKET must point to a listening Unix socket.'
            socket_path=$(realpath -- "$NAS_DEV_MODEL_SOCKET")
            [[ $socket_path != *:* ]] || fail 'NAS_DEV_MODEL_SOCKET cannot contain a colon.'
            model_socket=(--mount-socket "$socket_path:/run/nas-dev-model.sock")
            enable_model=1
        fi
        machine create --nested --block-private --image docker.io/library/fedora:45 \
            --cpus "${NAS_DEV_CPUS:-4}" --mem "${NAS_DEV_MEM:-8192}" --storage "${NAS_DEV_STORAGE:-100}" \
            -v "$checkout:/workspace:rw" -v /home/agent -v /var/lib/docker \
            -v /var/lib/containerd -v /var/lib/containers \
            "${model_socket[@]}" --init "bash -s -- $host_uid $enable_model <<'NAS_DEV_PROVISION'
$provision
NAS_DEV_PROVISION" -- /usr/sbin/init
    fi
    if ! machine exec -- true >/dev/null 2>&1; then
        machine start
        machine exec -- timeout 45 bash -c '
            until [[ -S /run/user/$1/bus && -S /run/docker.sock ]]; do
                sleep 0.25
            done
        ' _ "$host_uid" || fail 'The guest started, but the Docker or user bus socket did not become ready.'
    fi
) 9>"$state/launch.lock"

guest_options=(machine exec --state-dir "$state/smolvm" --name nas-dev --user agent --workdir /workspace
    --env HOME=/home/agent --env PWD=/workspace --env "XDG_RUNTIME_DIR=/run/user/$host_uid"
    --env PATH=/home/linuxbrew/.linuxbrew/bin:/home/linuxbrew/.linuxbrew/sbin:/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin
    --env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$host_uid/bus")
case $action in
    exec) exec "$smolvm" "${guest_options[@]}" --stream -- "$@" ;;
    install-brew)
        provision=$(cat -- "$repo/scripts/nas-dev-provision.sh")
        exec "$smolvm" "${guest_options[@]}" --stream -- sudo /usr/bin/bash -c "$provision" _ install-brew ;;
    shell) exec "$smolvm" "${guest_options[@]}" -it -- bash -l ;;
esac
