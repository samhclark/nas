# Roadmap

The platform migration is complete. The current goal is to keep the NAS
boring, make service additions declarative, and spend maintenance effort only
where production evidence justifies it.

## Current platform

- Each container service runs as a dedicated rootless user under libkrun.
- Each microVM has a generated root-managed routed TAP, `/30`, DHCP lease,
  nftables policy, and fail-closed readiness lifecycle.
- `quadlets/*.toml` is the service source of truth. The typed Python compiler
  validates the fleet and generates Quadlets, identities, subordinate IDs,
  TAP configuration, nftables policy, and consumer-specific fleet manifests.
- SOPS is decrypted once by a root-owned boot service into service-owned files
  below `/run/nas-secrets/`. Rootless containers mount only their copies.
- ZFS-backed services use dedicated host preparation units and persistent
  SELinux labeling; large datasets are not recursively relabeled by Podman.
- CI runs strict typing, behavioral tests, generated-artifact parity, image
  builds, signature verification, and publication with pinned actions.

Historical design and rollout evidence remains below `docs/history/`. That
subtree explains why current invariants exist but is not part of the active
architecture or operating instructions.

## Settled invariants

1. Rootless secrets are runtime files, not Podman `Secret=` objects.
2. Generated files with a `GENERATED` header are never hand-edited.
3. Every service identity has an allocate-only UID and a non-overlapping
   subordinate ID range. Retired UIDs must never be reused.
4. TAP guests start only after the current-boot network-policy marker exists;
   stopping networkd or nftables first quiesces the service user managers.
5. Cross-manager startup requirements use typed, bounded readiness checks,
   not raw systemd directive escape hatches.
6. Image assets live under `/usr/share/nas`; mutable state lives
   under `/var`; large ZFS data keeps host-managed SELinux labels.
7. The production NAS is never an agent execution target. Operators run the
   smallest reviewed commands when live evidence is necessary.

## Operating posture

It is reasonable to let the system coast. There is no planned platform
migration and no need to add services merely to keep the project moving. While
coasting, respond to alerts, keep normal dependency updates flowing, and turn
production surprises into a test or runbook entry. Manual TPM enrollment, SOPS
age-credential installation, and occasional `tank` import remain accepted
single-admin bootstrap rather than backlog items.

Work through open items in the order shown. IDs stay stable when priorities
change. R20 must precede the planned large photo import.

## Tier 0 — Recover independently and detect failures

- [ ] **R3 — Protect the recovery inputs themselves.** Document and test access
  after loss of the host and administrator devices. The December 11 drill
  [verified the age recipient and five LUKS passphrases](operations/disaster-recovery.md#verification-record)
  and [retrieved an Immich dump from B2](operations/immich-restore.md#independent-access-check-on-2026-12-11).
  Still open are off-site access to the recovery material, a fresh-host
  bootstrap rehearsal, and a full independent restore including database
  import and original-file checks. Secret values remain outside the
  repository. The separately escrowed read-only B2 credential still needs an
  end-to-end test; the R2 rehearsal used the laptop SOPS age identity.
  Rehearse from a clean environment without the NAS, a cached login, or the
  laptop's SOPS identity. Use the escrowed inputs to list and size a B2
  snapshot, restore in isolation, and verify the database and originals.
  Record any failed step and its resolution in the
  [restore runbook](operations/immich-restore.md). Test host recovery
  credentials separately from application recovery.
- [ ] **R17 — Measure the age of recoverable data.** Track the database dump
  timestamp in the latest verified off-site recovery point separately from
  replication and integrity checks. Initialization, maintenance, and copying
  the same dump again must never make the data appear newer. Alert on missing
  data and warn before the 24-hour objective expires. Schedule paired dumps
  and backups at least twice daily, allowing time for retries. Test a missed
  dump, a failed mirror, and maintenance after a failed backup.
- [ ] **R18 — Detect a silent NAS.** Route a periodic heartbeat through vmalert
  and Alertmanager to an independent receiver. Verify that the receiver can
  notify the operator when the host or alert pipeline goes silent and that
  notifications clear on recovery.

## Tier 1 — Protect persistent state

- [ ] **R19 — Review upgrades that can migrate data.** Keep routine updates
  automatic for stateless and reconstructible services. Require review for
  Immich, Garage, and Forgejo upgrades, a recent recovery point, and a
  documented path back to compatible data for database or storage-format
  changes. A bootc rollback leaves persistent state in place. Record which data
  can be rebuilt, restored independently, or lost by choice, especially Garage
  objects and Forgejo's off-forge Git copies.
- [ ] **R20 — Bound local backup growth before the large import.** Keep the
  [drive replacement and capacity checks](operations/immich.md#capacity-gate-before-a-large-import).
  Enforce a separate allocation for the restic repository. Test that backup
  and prune work cannot consume the host reserve of 100 GiB or 20%, whichever
  is larger. Budget for the initial upload at 5 MiB/s and retain the source
  until a restore from B2 verifies the imported data.
- [ ] **R21 — Monitor ZFS maintenance outcomes.** Report the latest successful
  snapshot per dataset and cadence, plus the last scrub result and age.
  Exercise missing, stale, and failed states as described in the
  [monitoring backlog](operations/monitoring-backlog.md#6-zfs-snapshots-and-scrub-telemetry).

## Tier 2 — Validate upgrades and improve visibility

- [ ] **R11 — Expand VM-backed integration coverage.** After R6, add one
  disposable scratch-disk ZFS acceptance test, populated-storage readiness
  reruns, service-user Quadlet generation/startup, and selected network-policy
  failure tests. Use bcvk's disposable disk attachment where useful. Keep
  destructive fixtures structurally unable to see production block devices,
  pools, credentials, or networks. Networked image/runtime compatibility
  probes remain opt-in.
- [ ] **R22 — Promote a tested image to stable.** Once R11 can run
  automatically, build a candidate and exercise representative services
  against that exact digest. Include the guest-root bootstrap path, TAP
  policy, and restart with populated storage. Verify and sign the candidate
  before moving `stable`. Prove that a failed gate leaves the previous
  release available. See the [current publishing decision](architecture/release-and-testing.md#publishing-decision).
- [ ] **R4 — Add a NAS overview dashboard.** Make one provisioned landing page
  answer: are user-facing endpoints reachable, are alerts firing, are all
  scrapes fresh, is host/ZFS capacity healthy, are snapshot timers succeeding,
  and is log ingestion current? Use blackbox results for Garage and other
  user-facing availability; do not substitute Garage's slow admin scrape.
  Use an application-level row with links to component dashboards and logs.
  Completion includes a
  missing/stale-data state, not only a green state.
- [ ] **R5 — Complete the staged journald rollout.** Production-validate the
  already-configured groups in order: observability/edge, Immich, Jellyfin,
  then media automation. Record read-only evidence for each group and the
  sampled outage, Vector restart and clean reboot for the first expansion. Archive
  closeout evidence and simplify the active status afterward. The exact
  sequence remains in [`operations/logging.md`](operations/logging.md).

## Tier 3 — Improve daily operation and release evidence

- [ ] **R7 — Operationalize BuildKit provenance and SBOM attestations.** The
  publisher currently disables both while separately attaching a GitHub
  artifact attestation. Enable BuildKit `provenance: mode=max` and `sbom: true`
  only together with consumers that make them release evidence. After push,
  verify by digest that provenance names this repository, commit, workflow,
  builder, platforms, and expected build materials; reject an absent or
  mismatched predicate. Consume the SPDX SBOM in a vulnerability-policy step
  and retain a human-usable package inventory for incident response and image
  comparison. Define severity, fix-availability, exception, and stale-database
  behavior before making scanning blocking. Ensure no secret is passed through
  build arguments because max provenance records their values. Reconcile the
  existing `actions/attest` step explicitly: retain it only if its GitHub
  verification path adds evidence not supplied by the BuildKit provenance,
  otherwise remove the duplicate. The current simultaneous `push: true` and
  `load: true` workflow also needs a tested output design because the local
  Docker image store does not preserve attestations; continue exact-image
  contract verification against the same published digest rather than
  weakening that gate. Apply this reusable verification contract to R8, R12,
  and R13 as those owned artifacts are introduced. See Docker's official
  [attestation guidance](https://docs.docker.com/build/ci/github-actions/attestations/)
  and [SBOM verification guidance](https://docs.docker.com/build/metadata/attestations/sbom/).
- [ ] **R8 — Move the Caddy repack into this repository.** Retire the separate
  `lab-caddy` repository and build its contents here as
  `ghcr.io/samhclark/nas/caddy-repack`. Preserve the current Caddy and
  Cloudflare-module version pins, multi-architecture expectations, labels,
  SBOM/provenance, and digest-pinned Quadlet consumption. Add it to this
  repository's existing build/release workflow rather than creating another
  independent CI/CD path. Prove configuration validation, startup, metrics,
  TLS issuance/renewal, and rollback before retiring the old image location.
- [ ] **R9 — Fill dashboard coverage by application.** Existing provisioned
  dashboards cover ZFS/disk health, Garage, Jellyfin, vmalert, Alertmanager,
  Mullvad egress, and the Caddy edge. Add focused views for the remaining
  ingress/logging/metrics services, Immich, and the media-automation stack
  before considering one dashboard per microservice. Grafana,
  VictoriaMetrics, VictoriaLogs, and blackbox-exporter can share a remaining
  observability-platform view. Group Immich and media automation by
  application. Add a separate service dashboard only
  when it has useful service-specific metrics or log queries. Every dashboard
  should expose health, resource pressure, errors, and a link to relevant
  logs, while avoiding secrets and high-cardinality personal labels.
- [ ] **R10 — Build a small `nas` operator CLI.** Start by inventorying repeated
  read-only operations and fold the existing `nas-diagnose-immich` behavior
  into commands such as `nas status`, `nas status <application>`, `nas logs
  <service>`, and `nas diagnose <application>`. Derive identities, units, and
  endpoints from generated fleet manifests rather than creating another
  service registry. Print the exact privileged command before any mutation;
  keep restart, repair authorization, restore, and VM execution as explicit
  subcommands rather than hiding them behind a generic shell. The CLI should
  improve operator ergonomics without becoming a second orchestrator.

## Tier 4 — Experiments and bounded technical debt

- [ ] **R12 — Evaluate owned media-automation images.** Sonarr, Radarr, and
  Prowlarr have the broadest exposure to untrusted indexer content and require
  repo-owned libkrun/logging entrypoint adapters. Decide explicitly whether a
  thin repack of the pinned LinuxServer images is enough or whether the threat
  justifies reproducible builds from upstream application sources on a
  smaller owned base. A thin derivative brings the adapter and image contract
  together but does not make inherited binaries more trustworthy. Start with
  one service, produce an SBOM and provenance, scan the final image, preserve
  non-root storage and signal behavior, and pass the existing ordinary-crun,
  libkrun, network, egress-kill-switch, populated-storage, and rollback gates.
  Extend the pattern only if the maintenance and update burden is justified.
  Evaluate SABnzbd separately under the same outbound-content threat even
  though it is not a Servarr application.
- [ ] **R13 — Publish patched crun as a repository-owned OCI artifact.** Move
  the current source verification, libocispec pins, patch application, build,
  and binary assertions into a dedicated image target, likely
  `ghcr.io/samhclark/nas/crun`. Publish it only when the crun version, patch
  set, toolchain/base, or target architecture changes; have the bootc build
  copy the verified binary from a digest-pinned artifact instead of compiling
  it every time. The artifact needs architecture and Fedora ABI compatibility
  metadata, an SBOM/provenance record, signature verification, a smoke proving
  both ordinary OCI and `krun.tap_name` behavior, and a documented rollback.
  Keep the patch source in this repository so the published binary remains
  reproducible and reviewable with the bootc image that consumes it.
- [ ] **R14 — Evaluate a libkrun block-device annotation.** Before patching
  crun, confirm the current libkrun API and lifecycle, then prototype with a
  disposable file-backed block device. If R13 proves the artifact pipeline,
  use it for this new patch rather than returning compilation to the bootc
  build. Use bcvk's `--mount-disk-file` support to help exercise guest
  filesystem and failure behavior. Only then evaluate a managed zvol for
  PostgreSQL-shaped workloads. The design must cover rootless device access,
  SELinux, stable device identity, guest formatting and fsck, resize,
  snapshot/backup consistency, discard, teardown, and prevention of
  cross-service attachment. Do not migrate the Immich database until the
  file-backed prototype, crash recovery, backup, restore, and rollback path
  are all proven; preserving a host-visible filesystem may remain the simpler
  operational choice.
- [ ] **R15 — Resolve known runtime test gaps.** Add a disposable systemd-user
  test for early container exit during the post-start listener probe, then
  avoid leaving the unit in `activating` for the full timeout. Separately test
  the real media-automation guest-root filesystem/credential path under
  libkrun; current adapter unit tests do not prove that boundary. See
  [`architecture/libkrun-networking.md`](architecture/libkrun-networking.md)
  and [`development/rootless-quadlets.md`](development/rootless-quadlets.md).
- [ ] **R16 — Continue Jellyfin hardware-transcoding research only when useful.**
  Preserve software processing and the VM boundary as the supported state.
  Follow the narrow next experiment in
  [`investigations/jellyfin-hardware-transcoding.md`](investigations/jellyfin-hardware-transcoding.md)
  rather than reopening ordinary-crun device passthrough as production.

## Completed milestones

- [x] **R1 — Rehearse an isolated Immich restore.** Completed 2026-08-29.
  See the [restore runbook](operations/immich-restore.md).
- [x] **R2 — Back up Immich to encrypted restic storage and B2.** Verified by
  the [direct-B2 laptop restore on 2026-11-21](operations/immich-restore.md#laptop-rehearsal-on-2026-11-21).
- [x] **R6 — Run the first real boot-image VM smoke.** The laptop booted the
  checkout's NAS image with no NIC, storage pool or production secrets on
  2026-11-29. QEMU exited successfully with the pass marker and an unchanged
  base disk. See [release and testing](architecture/release-and-testing.md#testing-ladder).
  A simpler runner can be reconsidered if it preserves these checks and isolation.

## Parking lot and revisit triggers

- Caddy access logs now share the journald/Vector/VictoriaLogs path. Mullvad
  and WireGuard host logging remain a separate project after R5, not a blocker
  for the service journald rollout.
- Revisit R22 earlier if another consumer appears or host update retry
  behavior changes.
- Add a retired-UID registry check when the first image-managed service is
  actually retired; allocated numeric identities are never reused.
- New services require an explicit storage, exposure, secrets, monitoring, and
  backup-or-no-backup disposition. There is currently no service-addition
  backlog. Follow the [service playbook](development/rootless-quadlets.md#add-a-service)
  when adding one.
