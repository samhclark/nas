#!/usr/bin/env bash
# ABOUTME: Provisions the Fedora guest used by make nas-dev.
set -euo pipefail

install_brew() {
    local brew=/home/linuxbrew/.linuxbrew/bin/brew
    if [[ ! -x $brew ]]; then
        dnf -y install gcc gcc-c++ make patch file curl
        runuser -u agent -- env NONINTERACTIVE=1 HOMEBREW_NO_ANALYTICS=1 bash -c '
            set -e
            installer=$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)
            bash -c "$installer"
        '
    fi
    runuser -u agent -- env "PATH=${brew%/*}:$PATH" HOMEBREW_NO_ANALYTICS=1 \
        "$brew" install opencode pi-coding-agent
}

if [[ $1 == install-brew ]]; then
    install_brew
    exit
fi

host_uid=$1
model_socket=$2
dnf -y install systemd sudo git make uv gh jq ripgrep podman skopeo moby-engine docker-buildx \
    qemu-system-x86-core qemu-img edk2-ovmf bcvk virtiofsd crun-krun \
    libkrunfw iproute iptables-nft nftables procps-ng

# Restore the mapping helpers' packaged capabilities on smolvm's overlay.
rpm --setcaps shadow-utils
# The bundled kernel supports nftables but lacks the legacy raw table.
alternatives --set iptables /usr/bin/iptables-nft

if ! id agent >/dev/null 2>&1; then
    useradd --uid "$host_uid" --no-create-home --shell /bin/bash agent
fi
install -d -m 0700 -o agent -g agent /home/agent
usermod -aG docker,kvm agent
printf 'agent ALL=(ALL) NOPASSWD:ALL\n' | install -m 0440 /dev/stdin /etc/sudoers.d/agent
install -d /var/lib/systemd/linger
touch /var/lib/systemd/linger/agent
printf '[Service]\nDelegate=cpu io memory pids\n' |
    install -D -m 0644 /dev/stdin "/etc/systemd/system/user@${host_uid}.service.d/delegate.conf"
systemctl enable docker

if (( model_socket )); then
    cat > /etc/systemd/system/nas-dev-model.socket <<'UNIT'
[Socket]
ListenStream=127.0.0.1:3301

[Install]
WantedBy=sockets.target
UNIT
    cat > /etc/systemd/system/nas-dev-model.service <<'UNIT'
[Service]
ExecStart=/usr/lib/systemd/systemd-socket-proxyd /run/nas-dev-model.sock
UNIT
    systemctl enable nas-dev-model.socket
fi

install_brew
runuser -u agent -- uv python install 3.14
dnf clean all
