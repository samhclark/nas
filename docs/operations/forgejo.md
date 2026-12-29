# Forgejo operations

## Runtime shape

Forgejo is a rootless libkrun service for the private Git forge at
`https://forgejo.i.samhclark.com`. The upstream rootless image runs as fixed
`1000:1000`, mapped by the Quadlet to `_nas_forgejo` (UID/GID `51170`,
subordinate range `511700000`–`511765535`). The guest owns one routed TAP,
`krun-51170`, with guest address `10.253.21.2/30`.

| Item | Value |
| --- | --- |
| Image | Official rootless `codeberg.org/forgejo/forgejo` release, pinned by digest in `quadlets/forgejo.toml` |
| HTTP | `forgejo.krun:3000`, consumed by Caddy and the blackbox exporter; no host publication |
| Ingress | Caddy `forgejo.i.samhclark.com` through `private-ingress` (LAN and Tailscale only; `403` otherwise) |
| Config | Read-only image asset `/usr/share/nas/forgejo/app.ini` mounted at `/etc/forgejo/app.ini` |
| Database | SQLite3 at `/var/lib/gitea/data/forgejo.db` |
| Logs | journald container driver; Vector emits `service=forgejo` |
| Health | blackbox job `forgejo-health` probing `/api/healthz`, with `ForgejoHealthDown` and `ForgejoHealthProbeBroken` alerts |

The service trusts forwarded headers only from Caddy's TAP address,
`10.253.9.2`, with `REVERSE_PROXY_LIMIT = 1`.

## Storage, snapshots, and backup disposition

- `tank/forgejo/data` is mounted at `/var/lib/gitea` and is authoritative for
  the instance: Git repositories, SQLite database, attachments, avatars,
  queues, indexes, and Forgejo-generated runtime keys.
- The daily local ZFS snapshot timer
  `zfs-snapshots-daily@forgejo-data.timer` uses the existing retention helper
  for local rollback and pre-upgrade recovery points.
- There is deliberately no off-site backup for `tank/forgejo/data`. Git
  repositories are expected to have another copy elsewhere, and loss of the
  local forge state is accepted by choice. Non-Git metadata such as issues,
  pull requests, releases, and attachments is not covered by another backup.
- The managed dataset is created only when absent; existing dataset properties
  are never changed in place. Repair follows the standard managed-ZFS boundary
  in [`../architecture/storage.md`](../architecture/storage.md).

## Configuration and secrets

`app.ini` is immutable and mounted read-only. It sets `DISABLE_SSH = true`,
disables registration, Actions, and metrics, requires sign-in to view the
forge, and leaves Git LFS off initially. Because the upstream rootless setup
helper runs `environment-to-ini`, do not add `FORGEJO__*` or `GITEA__*`
environment overrides; those would try to rewrite the read-only config.

Forgejo normally writes missing signing and internal secrets into `app.ini`.
The read-only configuration therefore loads each secret from a SOPS-managed
runtime file through a `_URI` setting:

| SOPS key | Runtime file | Setting |
| --- | --- | --- |
| `forgejo-secret-key` | `/run/secrets/forgejo-secret-key` | `[security] SECRET_KEY_URI` |
| `forgejo-internal-token` | `/run/secrets/forgejo-internal-token` | `[security] INTERNAL_TOKEN_URI` |
| `forgejo-jwt-secret` | `/run/secrets/forgejo-jwt-secret` | `[oauth2] JWT_SECRET_URI` |

`[oauth2] JWT_SIGNING_ALGORITHM = HS256` keeps OAuth2 and general token signing
on the SOPS-managed secret instead of generating a private key file. If LFS is
enabled later, add an LFS JWT secret and its `_URI` setting before changing the
configuration. The rootless image still creates its own Actions ID-token key
under `/var/lib/gitea/actions_id_token/` even with Actions disabled; that file
lives in the managed dataset. See
[`../architecture/secrets.md`](../architecture/secrets.md) for the runtime
secret distribution boundary.

## First-use administrator

The production libkrun handler does not support `podman exec`. Stop the service
and create the initial administrator with a one-off disposable container run
as the service user. Choose a non-reserved username such as `sam`; names such
as `admin` are rejected by Forgejo. `--random-password` prints a one-time
password that must be changed at first sign-in.

```bash
sudo runuser -u _nas_forgejo -- env \
  HOME=/var/home/_nas_forgejo \
  XDG_RUNTIME_DIR=/run/user/51170 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/51170/bus \
  systemctl --user stop forgejo.service

image="$(sudo sed -n 's/^Image=//p' /etc/containers/systemd/users/51170/forgejo.container)"

sudo runuser -u _nas_forgejo -- env \
  HOME=/var/home/_nas_forgejo \
  XDG_RUNTIME_DIR=/run/user/51170 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/51170/bus \
  podman run --rm --network=none \
    --user 1000:1000 --userns=keep-id:uid=1000,gid=1000 \
    --volume /usr/share/nas/forgejo/app.ini:/etc/forgejo/app.ini:ro \
    --volume /var/lib/gitea:/var/lib/gitea:rw \
    --volume /run/nas-secrets/forgejo/forgejo-secret-key:/run/secrets/forgejo-secret-key:ro,Z \
    --volume /run/nas-secrets/forgejo/forgejo-internal-token:/run/secrets/forgejo-internal-token:ro,Z \
    --volume /run/nas-secrets/forgejo/forgejo-jwt-secret:/run/secrets/forgejo-jwt-secret:ro,Z \
    --env GITEA_APP_INI=/etc/forgejo/app.ini \
    "${image}" \
    forgejo admin user create \
      --username <username> \
      --email <email> \
      --admin \
      --random-password --random-password-length 24

sudo runuser -u _nas_forgejo -- env \
  HOME=/var/home/_nas_forgejo \
  XDG_RUNTIME_DIR=/run/user/51170 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/51170/bus \
  systemctl --user start forgejo.service
```

## Upgrades

Forgejo runs one-way SQLite schema migrations and its upgrade guide requires a
recent recovery point and human verification. Renovate tracks the `-rootless`
release line but automerge is disabled for this dependency; review every
Forgejo pull request manually. Confirm a fresh daily snapshot exists before
merging, then verify `/api/healthz`, sign-in, and one Git fetch/push after the
scheduled image build rolls the update out. A bootc rollback leaves
`/var/lib/gitea` migrated in place; there is no supported downgrade without
restoring the dataset. This policy is tracked by roadmap R19.

## Operator verification

- `curl -fsS https://forgejo.i.samhclark.com/api/healthz` reports status
  `pass` from the LAN or Tailscale; requests from elsewhere return `403`.
- The service unit `forgejo.service` is active for `_nas_forgejo`, and
  `/var/lib/gitea/data/forgejo.db` exists on the managed dataset.
- Daily snapshots appear as `tank/forgejo/data@nas-auto-daily-*`.
- `make smoke-forgejo-image` runs the opt-in disposable startup smoke locally
  (fixed `1000:1000` identity, read-only config, runtime secrets, readiness,
  admin CLI, and restart).
