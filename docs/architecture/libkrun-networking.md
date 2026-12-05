# Routed libkrun networking

## Decision

Every active libkrun service has one root-managed TAP and one routed IPv4
`/30`. The guest uses its ordinary network stack; the host kernel owns DHCP,
routing, filtering, publication, and outbound NAT.

Short-lived host-launched microVMs may use a separately declared root-owned
TAP. Immich backup replication uses `krun-backup`, with guest
`10.253.19.2/30`; it has outbound NAT but no host access, publication, or
inter-service edge. It is persistent host network infrastructure even though
each rclone or remote-restic guest is disposable.

No Podman publisher, pasta, passt, gvproxy, low-port sysctl, or userspace TCP
terminator is part of the production service data path.

## Declarative source

`quadlets/*.toml` is authoritative. Service TAPs are declared in their service
files; root-owned host-VM TAPs are declared as `[[host-vm-taps]]` in
`_fleet.toml`:

- `[krun].ipv4` assigns the guest address; the first usable address is the host
  gateway.
- Each `[[container.endpoints]]` declaration names a listener and its allowed
  `consumers`; the compiler turns those relationships into TCP allowlists.
- `[krun].host-access` allowlists guest access to selected host-gateway ports.
- An endpoint's optional `host` declares host publication. For TAP guests, the
  compiler renders nftables DNAT rather than `PublishPort=`.

The compiler rejects undeclared peers, port mismatches, duplicate subnets,
unsupported bind addresses, spoofable topology, and overlapping identities.

The configured VictoriaLogs pilot uses the next allocated TAP,
`10.253.18.2/30`. TCP 9428 is published only on host loopback for the native
Vector collector and is consumable over the routed TAP network by Grafana and
VictoriaMetrics. Caddy is not a consumer.

## Generated data plane

For each service the compiler emits:

- `krun-<uid>.netdev`, owned by the service account with `VNetHeader=yes`;
- a matching networkd configuration with the gateway and one-address DHCP
  pool using Rapid Commit;
- `AddDevice=/dev/net/tun` and `Annotation=krun.tap_name=...` in its Quadlet;
- stable `*.krun` peer names;
- nftables anti-spoofing, declared ingress, host publication, and outbound NAT.

For each host-VM TAP it emits the same networkd DHCP, readiness, anti-spoofing,
TAP-exclusion, and outbound-NAT policy, with ownership fixed to root. Host-VM
TAPs remain outside rootless account manifests, user managers, peer hostnames,
and endpoint-consumer policy.

NetworkManager ignores both `krun-*` and `wg-arr`. systemd-networkd owns the
generated TAPs, and `nas-egress-mullvad.service` owns the host's `wg-arr`
WireGuard device.

## Mullvad-selected services

Each selected service opts in with `egress = "mullvad"` under `[krun]` in
its [Quadlet source](../../quadlets/). The [media automation runbook](../operations/media-automation.md)
lists application endpoints and their consumers.

The egress unit creates `wg-arr` from the typed `[egress.mullvad]` declaration
and reads the registered WireGuard private key from a systemd credential.
The registered key can reach only Mullvad's in-tunnel upgrade API at
`10.64.0.1:1337`, which is reserved for host traffic. Mullvad's
`mullvad-upgrade-tunnel` negotiates a preshared key with Classic McEliece and
ML-KEM-1024 and installs an ephemeral WireGuard key. The unit adds the guest
default route after the first handshake with the upgraded key.
[Mullvad's WireGuard PQ guide](https://mullvad.net/en/help/quantum-resistant-tunnels-with-wireguard)

Selected guests use policy routing for their public traffic and have explicit
nftables rules for two destinations:

- DNS to `100.100.100.100` (Tailscale MagicDNS), only when the route exits via
  `tailscale0` and only for TCP/UDP port 53;
- all other traffic, only when it exits via `wg-arr`.

Each selected guest has constrained established-traffic rules before the
fleet-wide conntrack acceptance rule, followed by an explicit final drop for
new traffic. If the WireGuard route, Tailscale route, interface, NAT rule, or
required policy chain disappears, neither a new nor an already-established
guest connection can fall through to the ordinary Comcast/WAN path. The generated
readiness unit publishes `/run/nas-egress/mullvad/ready` after the post-quantum
handshake and the interface, route, and nftables checks. It uses keepalives
and rebuilds the tunnel when the last handshake is more than four minutes
old. A deployment check confirms public Internet egress from the guests.

The DNS boundary is deliberate: guests are configured only with the Tailscale
MagicDNS address `100.100.100.100`. The Tailnet is configured to override
device DNS defaults and forward public resolution through Quad9's configured
resolver boundary (including its DoH path where enabled). The guests do not
query Comcast resolvers directly, and Mullvad's private DNS address is not
used. The generated selected-service policy also prevents DNS from leaving by
any interface other than Tailscale.

Caddy serves the management UIs through its private-ingress handler. It permits
LAN private ranges and the Tailscale `100.64.0.0/10` range, and returns `403`
for other clients. The individual Quadlets leave their ports unpublished.

## Fail-closed lifecycle

`nas-krun-network-policy.service` is the current-boot readiness boundary. It
publishes readiness only after:

1. every service identity exists;
2. networkd has configured every service TAP, host-VM TAP, and gateway;
3. the required nftables chains exist.

Only then does it start the dedicated service user managers. Each TAP Quadlet
also verifies its declared guest TCP listener after startup so a lost one-shot
DHCP exchange forces a bounded restart instead of leaving a false-positive
running state.

Known deferred lifecycle gap (2026-08-15): if the container exits while that
post-start listener probe is running, the probe can consume its full timeout
and leave the unit in `activating` before systemd restarts it. A generic
early-exit check needs a disposable systemd-user test of the tracked main PID
across Podman, conmon, and libkrun; do not infer that relationship in the
renderer without that evidence.

Stopping networkd or nftables first removes readiness and stops the service
user managers. Root backup units bind to this boundary, and labeled transient
host-VM containers are stopped before policy removal, including containers
started by a direct operator command. The nftables shutdown drop-in refuses to
flush policy while any managed guest remains active.

Do not weaken this into TAP-exists checks or direct cross-manager service
dependencies.

## Publication semantics

- `127.0.0.1:<port>` is loopback-only DNAT.
- `0.0.0.0:<port>` accepts any host address.
- Other bind addresses are rejected until interface-specific policy is
  modeled and tested.
- Inter-service traffic is denied unless the destination's named endpoint
  allows the source service as a consumer.
- Guest-to-host traffic is denied unless represented by typed host access.

The narrow `nas-krun-tun` SELinux module grants only the TUN operations needed
by the patched crun/libkrun path. Broad container SELinux disablement is not an
acceptable substitute.
