# NAS disaster recovery

Choose the recovery path before changing any disk.

- **Lost TPM, intact disks.** Use the recovery passphrases at the console.
  Verify each disk before changing any TPM binding. Preserve the existing
  root filesystem and pool.
- **Lost root, intact pool.** Follow [replacement host](#replacement-host).
  The application data on `tank` survives independently of the root drive.
  The local restic repository, host configuration and some service state
  live on root.
- **Lost pool or entire host.** Start with the [Immich B2 restore](immich-restore.md)
  on an isolated machine. The Immich repository covers the library and SQL
  dumps. It cannot recover Garage, media or the rest of `tank`.

## Independent recovery inputs

Keep a copy of both runbooks accessible off-site. From a clean device,
check access to the external password manager, email and any required second
factor without a cached session or a dependency on the lost devices.

| Input | How to identify it |
| --- | --- |
| Host access | Console access or an SSH key authorized by the installation profile |
| LUKS recovery | Separate passphrase for root and each data drive, indexed by WWN or LUKS UUID |
| SOPS | Private age identity matching the encrypted file in the intended deployment |
| Immich B2 | Bucket, S3 endpoint, read-only key ID and application key for `immich/restic/` |
| Restic | Repository password associated with that exact bucket, prefix and repository ID |

Keep the actual values and disk inventory in the private recovery record.
Associate each restic password with its repository, including older repositories
that might still be needed. Confirm the association by opening the repository
and [retrieving a dump](immich-restore.md#optional-independent-dump-check).

## Check existing credentials

Run disk checks as the operator on the host with the drives attached. These
checks leave active mappings and the pool in place.

```bash
lsblk -o NAME,TYPE,FSTYPE,LABEL,UUID,WWN,MOUNTPOINTS
ls -l /dev/disk/by-id/wwn-*
```

Match each private record to the underlying `crypto_LUKS` device. For each
data drive, substitute its actual stable path below. For root, use the verified
root partition path. Count a pass only after entering the saved passphrase at
the cryptsetup prompt and seeing success. If no passphrase is requested,
inspect the slots and repeat with the intended manual `--key-slot`.

```bash
sudo cryptsetup open --test-passphrase --disable-external-tokens --tries 1 \
    /dev/disk/by-id/wwn-REPLACE_ME && echo PASS
```

[Passphrase testing](https://man7.org/linux/man-pages/man8/cryptsetup-open.8.html)
does not activate another mapping. On failure, recheck the disk identity and
credential before any enrollment changes.

On a trusted workstation, use Bash from the repository root with an age
version that supports the stored identity. Paste only the private key line
at the hidden prompt. This compares the derived public recipient with the
single recipient in the encrypted file.

```bash
(
    set +x
    set -euo pipefail
    read -rsp 'Escrowed age identity: ' key
    printf '\n'
    actual=$(printf '%s\n' "$key" | age-keygen -y 2>/dev/null)
    unset key
    expected=$(awk '$1 == "recipient:" {print $2}' overlay-root/usr/share/nas/secrets/secrets.sops.yaml)
    [[ -n "$actual" && "$actual" == "$expected" ]]
    echo PASS
)
```

Only a printed `PASS` confirms the match. Verify actual secret distribution
separately after installing the host credential.

## Root recovery passphrase

Ignition configures Clevis TPM2 unlock. After a fresh installation, save a
unique recovery passphrase off-host and confirm the actual root slot layout.

```bash
sudo cryptsetup luksDump --dump-json-metadata /dev/disk/by-partlabel/root |
    jq '{keyslots: (.keyslots | keys), tokens: [.tokens[] | {type, keyslots}]}'
```

The following **writes the LUKS header**. Use it only when the sole slot is
Clevis slot 1, slot 2 is free and the original TPM works. Skip enrollment
when the recovery passphrase already works. If the layout differs, review
the slot assignments first. Never run the inner
[Clevis command](https://manpages.debian.org/experimental/clevis-luks/clevis-luks-pass.1.en.html)
alone because it outputs the existing secret.

```bash
sudo bash -c '
    dev=/dev/disk/by-partlabel/root
    cryptsetup luksAddKey "$dev" \
        --key-file <(clevis luks pass -d "$dev" -s 1) \
        --new-key-slot 2 --verify-passphrase
'
```

Enter the new passphrase twice. Retrieve it again from the private record
and test only the new slot. Keep the existing TPM slot.

```bash
sudo cryptsetup open --test-passphrase --key-slot 2 /dev/disk/by-partlabel/root && echo PASS
```

## Replacement host

This sequence still needs a disposable-host rehearsal.

1. Identify the replacement root disk. Disconnect surviving pool drives
   during installation. The [Ignition source](../../butane.yaml) wipes the
   partition labeled `root`. Verify the recovery operator has working access
   before using the profile. Follow the [installation steps](../../README.md#installation)
   through the signed image switch and root recovery enrollment.
2. **Protect the existing B2 mirror before installing secrets.** On the new
   host, disable both persistent timers and leave the backup services idle.
   With the writer credential still absent, run the following as the operator.
   This changes the replacement host's systemd configuration.

   ```bash
   sudo systemctl disable --now nas-backup-immich.timer nas-maintain-immich-backup.timer
   systemctl is-active nas-backup-immich.{timer,service} nas-maintain-immich-backup.{timer,service}
   ```

   Confirm no unit is active or activating. Investigate any failed job before
   continuing. The status check returns nonzero when all four units are idle.

3. Restore administrative connectivity. With the host powered down, reconnect
   surviving disks. Check each identity and passphrase. Recreate the original
   mapping names in `/etc/crypttab` using stable disk identifiers and enroll
   the replacement TPM while preserving the manual slots. Check `zpool status`
   and, if needed, list importable pools with `sudo zpool import`. Import the
   existing `tank` only after confirming its identity and exclusive ownership.
   Stop on missing devices or unexpected datasets. Never create a replacement
   pool over surviving data.
4. Verify the expected datasets and mountpoints with `zfs list -r tank`.
   Check [storage preparation](../architecture/storage.md) before allowing
   application writes. Preserve existing data and resolve any drift explicitly.
5. Install the verified age identity as a new root-only encrypted
   [systemd credential](../architecture/secrets.md) named `age-key` at
   `/var/lib/nas-secrets/age-key.cred`. Use `systemd-creds encrypt --name=age-key`
   with the identity on standard input. Keep plaintext out of files and shell
   history. Reboot and check `systemctl is-active sops-distribute-secrets.service`,
   `systemctl --failed`, pool health, application access and data continuity.
6. Restore the local encrypted restic repository from the existing B2 prefix
   into an empty staging location using read-only access. Verify the repository
   ID, snapshot history, integrity and capacity before putting it back at
   `/var/lib/nas-backups/immich/restic`. Review ownership and SELinux labels.
   **Do not run `nas-backup-immich init` against an existing mirror.** It can
   mirror an empty repository and delete remote objects. Review the
   [replication direction and retention policy](../architecture/immich-backups.md)
   before re-enabling and starting the two timers. A missed
   schedule can run immediately. Verify a new off-site recovery point.

## Verification record

On 2026-12-11 the operator added and tested a separate root recovery slot,
verified all four data-drive passphrases individually and matched the escrowed
age identity to the SOPS recipient. The [independent Immich check](immich-restore.md#independent-access-check-on-2026-12-11)
also passed. A replacement-host boot, off-site account access and full
application recovery using only escrowed inputs remain untested.
