# Immich backups

Immich has a 24-hour off-site database recovery objective. The recovery point pairs
a validated SQL dump with a later snapshot of the authoritative photo library.
The restore procedure and the November 2026 laptop drill are in the
[recovery runbook](../operations/immich-restore.md).

## Daily backup

At 04:00 America/Chicago, after Immich's scheduled 02:00 dump, the runner checks
that the newest dump is nonempty, gzip-valid, stable while checked and at most
26 hours old. It measures regular-file bytes outside `.zfs` and takes a
nonrecursive snapshot of `tank/immich-server/library`. This captures uploaded
and managed originals, profiles and database dumps. Generated thumbnails and
encoded videos live on child datasets. Live PostgreSQL storage, queue state,
model caches and bulk media are outside the backup.

The restic and rclone image digests and the restic fixture config ID are
maintained in `overlay-root/usr/share/nas/immich-backup-images.json`. The
production runner and local smoke tests use this same image-owned data. The VM
guest checks the checkout’s pin file against the copy installed in the bootc image.

A pinned restic image runs in a short-lived, networkless libkrun guest. It
mounts the staging snapshot read-only and the encrypted repository at
`/var/lib/nas-backups/immich/restic` read-write. It receives the restic
password. Only the photo-reading invocation gets `CAP_DAC_READ_SEARCH` to
traverse the private snapshot. Any nonzero restic exit, including status 3,
fails the run. The newest matching snapshot must contain files and account
for at least 99% of the measured bytes. If a successful backup produces a snapshot below those thresholds, the
runner attempts to forget it and stops before mirroring. Local success
advances only after a structural check.
It cleans up its staging snapshot on exit. Later runs may remove stale
backup-owned staging snapshots older than 48 hours if they have no holds or clones.

## Replication and retention

A separate rclone guest on the root-owned `krun-backup` TAP gets the encrypted
repository read-only and the B2 connection credentials. Its mounts exclude
the photo library and restic password. The TAP provides outbound access,
with host, inbound and inter-guest traffic restricted by fleet policy.
Rclone mirrors the Immich prefix at 5 MiB/s using checksums, excludes restic
locks and deletes obsolete objects after upload. Remote success advances
only after the byte comparison passes. A mirror failure preserves the local
recovery point.

Weekly maintenance retains 14 daily, 8 weekly, 12 monthly and 3 yearly
snapshots, prunes locally, verifies the local repository and mirrors it.
A direct remote restic check receives both sets of credentials and rotates
through one twelfth of the pack data per week. Daily and weekly jobs share
one lock.

The operator provisions the private bucket and scopes the writer key to
`immich/restic/` with read, write and delete access. The prefix lifecycle
rule keeps hidden versions for 30 days (`daysFromHidingToDeleting`) and has
no upload-age hiding. This provides a deletion-recovery window and preserves current objects
regardless of their age. The five host-only SOPS values and their
delivery are documented in [secrets](secrets.md). Keep independent recovery
credentials and the repository password available outside the NAS.

## Operator entry points

| Command | Effect |
| --- | --- |
| `nas-backup-immich init` | Initializes an empty repository and performs the first mirror. After an interrupted first mirror, a retry requires the repository config and local-success marker, authenticates the repository and confirms it still has zero snapshots. |
| `nas-backup-immich run` | Creates and checks a local recovery point and mirrors it to B2. |
| `nas-backup-immich maintain` | Applies retention and checks local and remote integrity. |
| `nas-backup-immich status` | Reads capacity, repository size, success timestamps and staging-snapshot counts. |

Node-exporter textfile metrics distinguish local success, remote success,
run result and integrity. Alerts cover a failed run, missing or stale success
(36 hours), stale integrity (10 days), and low free space on `/var`
(100 GiB or 20%). The provisioned `backup-health` Grafana dashboard visualizes
recovery-point freshness, integrity, repository growth, transfer, duration,
and capacity, including missing and stale states. The
[Immich operations guide](../operations/immich.md) describes the capacity gate
before a large import.
