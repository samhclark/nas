# Monitoring coverage backlog

Working note for monitoring gaps identified on 2026-12-05. This is not a
statement of deployed behavior; the authoritative sources remain
`quadlets/*.toml`, `overlay-root/usr/share/nas/victoria-metrics/promscrape.yml`,
`overlay-root/usr/share/nas/vmalert/alert-rules.yml`, and the provisioned
dashboard JSON under `overlay-root/usr/share/nas/grafana/dashboards/`.

## Completed

- [x] **Mullvad PQC egress.** Added `mullvad-egress-metrics.timer` and
  `mullvad-egress-metrics.sh`, metric `nas_egress_mullvad_*`, the
  `mullvad-egress` dashboard, and `MullvadEgressNotReady` /
  `MullvadHandshakeStale` alerts. Readiness uses the current-boot
  `/run/nas-egress/mullvad/ready` marker; traffic uses node-exporter `netdev`
  counters for `wg-arr`.
- [x] **Caddy edge and client TLS.** Enabled structured Caddy access logs to
  the journald log driver, taught Vector to parse the JSON and promote HTTP and
  TLS fields, gave the VictoriaLogs datasource a stable UID, and added the
  `caddy-edge` dashboard. Request health, status, and latency use Caddy's
  Prometheus endpoint; HTTP version, TLS version, cipher suite, ALPN, session
  resumption, and key-exchange group use access logs. Caddy 2.11.9 does not log
  `tls.curve_id`, so the key-exchange panel is intentionally empty until the
  edge image exposes the negotiated group.
- [x] **Immich backup visibility.** Added the `backup-health` dashboard for
  local and B2 recovery-point age, last run and integrity results, integrity
  age, repository and source size, B2 transfer, run duration, and `/var`
  capacity. Panels show `MISSING` or `NO DATA` rather than a green state when
  the textfile sample is absent, and the dashboard points operators to the
  host journal because backup logs are not in VictoriaLogs.
- [x] **Media-automation health.** Added one `media-automation-health` blackbox
  job for Sonarr, Radarr, Prowlarr, SABnzbd, and Bazarr using unauthenticated
  liveness routes (`/ping`, SABnzbd `mode=version`, and Bazarr
  `/api/system/ping`) and a no-redirect module so a login page cannot pass.
  Declared `blackbox-exporter` as a consumer on every media endpoint, added
  `MediaAutomationServiceDown` and `MediaAutomationHealthProbeBroken`, and
  provisioned the `media-automation` dashboard with probe latency, shared
  `tank/videos` capacity, host pressure, Mullvad egress, and VictoriaLogs
  panels. Queue depth remains unavailable without a reviewed API-key path.

## Current coverage snapshot

| Area | Service | Metrics | Health probe | Dashboard | Alerts |
| --- | --- | --- | --- | --- | --- |
| Observability | grafana | yes | no | no | `ServiceDown` |
| Observability | victoria-metrics | yes | no | no | `ServiceDown` |
| Observability | victoria-logs | yes | no | no | `ServiceDown` |
| Observability | vmalert | yes | no | yes | `ServiceDown` |
| Observability | alertmanager | yes | no | yes | `ServiceDown` |
| Observability | blackbox-exporter | no | no | no | indirect |
| Edge | caddy | yes | no | yes | `ServiceDown` |
| Jellyfin | jellyfin | health only | yes | yes | health alerts |
| Jellyfin | jellyfin-exporter | yes | no | yes | exporter alert |
| Immich | immich-server | health only | yes | no | health alerts |
| Immich | immich-database | no | no | no | indirect |
| Immich | immich-valkey | no | no | no | indirect |
| Immich | immich-machine-learning | no | no | no | no |
| Garage | garage | yes | yes | yes | health alerts |
| Forgejo | forgejo | health only | yes | no | health alerts |
| Media automation | sonarr | no | yes | yes | probe alerts |
| Media automation | radarr | no | yes | yes | probe alerts |
| Media automation | prowlarr | no | yes | yes | probe alerts |
| Media automation | sabnzbd | no | yes | yes | probe alerts |
| Media automation | bazarr | no | yes | yes | probe alerts |
| Host/storage | node-exporter | yes | no | fragments | `RootFilesystemFull` |
| Host/storage | ZFS + SMART | yes | no | yes | pool/SMART alerts |
| Host/storage | Immich backups | yes | no | yes | stale/failed alerts |
| Host/storage | ZFS snapshots | no | no | no | no |
| Host/network | Mullvad `wg-arr` | yes | readiness marker | yes | readiness/handshake |
| Host/network | Tailscale | no | no | no | no |
| Host/network | Vector | no | no | no | no |
| Host/network | krun network policy | no | readiness marker | no | no |

## Priority 1: fill the largest blind spots

### 1. Media-automation health and alerting (complete)

Added the `media-automation` dashboard, one `media-automation-health` blackbox
job, and `MediaAutomationServiceDown` / `MediaAutomationHealthProbeBroken`
alerts. Probes use unauthenticated liveness routes and treat redirects as
failures. Queue depth remains out of scope because the application API keys are
UI-managed config, not repo-managed secrets; use the service UIs until a
reviewed credential path exists.

### 2. NAS overview dashboard (roadmap R4)

Make one landing page answer:

- Are user-facing endpoints reachable? Use blackbox `probe_success` for Garage,
  Jellyfin, Immich, Forgejo, and the new media-automation probes.
- Are alerts firing? Use `ALERTS{alertstate="firing"}` and pending counts.
- Are all scrapes fresh? Use `up`, `scrape_duration_seconds`, and
  `timestamp(...)`-style freshness checks.
- Is host/ZFS capacity healthy? Use node filesystem metrics plus
  `zpool_healthy` and dataset usage.
- Are snapshot timers succeeding? Requires new snapshot telemetry first.
- Is log ingestion current? Requires Vector/VictoriaLogs ingestion metrics.
- Show a missing/stale-data state, not only green/red.

Add application rows with links to component dashboards and logs.

### 3. Observability-platform dashboard (roadmap R9)

Build one view for Caddy, Grafana, VictoriaMetrics, VictoriaLogs,
blackbox-exporter, and Vector.

- [x] Caddy edge view. Caddy exposes request rate, errors, latency, and
  per-host series on `caddy.krun:2019`, but not client TLS labels. The
  `caddy-edge` dashboard combines those metrics with structured access logs
  from VictoriaLogs for HTTP version, TLS version, cipher suite, ALPN,
  resumption, and (when the runtime emits it) key-exchange group.
- Add a direct `blackbox-exporter` scrape job; today it is only used as a
  prober, so its own process health has no direct target.
- VictoriaMetrics/VictoriaLogs self-metrics are already scraped; add ingestion,
  query, storage, and error panels.
- Add Vector internal metrics (see item 7).
- Cover alertmanager/vmalert resource pressure as well; `vmalert.json` exists,
  but Alertmanager owns only alert-specific panels.

## Priority 2: application depth

### 4. Immich application dashboard

The existing blackbox ping covers total server failure only. Consider:

- Probe `immich-machine-learning` `/ping` and the server API separately.
- Add database and Valkey TCP/health probes at minimum.
- Consider `postgres_exporter` and a Valkey/Redis exporter only if the extra
  attack surface and credential path are justified.
- Show queue/background-job depth if Immich exposes it, plus storage growth,
  backup recency, and container resource pressure.
- Link to Immich logs in VictoriaLogs.

### 5. Backup dashboard

- [x] Provisioned as `backup-health`. It visualizes the existing textfile
  metrics:

  - `nas_backup_last_success_timestamp_seconds`
  - `nas_backup_last_run_success`
  - `nas_backup_last_run_duration_seconds`
  - `nas_backup_last_transferred_bytes`
  - `nas_backup_repository_size_bytes`
  - `nas_backup_source_size_bytes`
  - `nas_backup_integrity_last_success_timestamp_seconds`
  - `nas_backup_integrity_last_run_success`
  - `nas_backup_filesystem_available_bytes` / `_size_bytes`

  The dashboard shows local/B2 recovery-point age, duration, transferred
  bytes, repository growth, integrity age, and capacity using the existing
  alert thresholds.

### 6. ZFS snapshots and scrub telemetry

There is no metrics path for snapshot or scrub success. Options:

- Add a root textfile collector that records the newest snapshot timestamp per
  dataset/cadence from `zfs list -t snapshot`, plus the last scrub finish/state.
- Or export timer state with `systemctl show` for the snapshot units.
- Alert on failed timers, stale snapshots, and scrub age.
- Add panels to `zfs-disk-health.json` or the NAS overview.

## Priority 3: host and infrastructure visibility

### 7. Vector and log pipeline health

Vector currently has no internal metrics source. Add an `internal_metrics`
source and a loopback `prometheus_exporter` sink in the generated Vector
configuration, then scrape it from VictoriaMetrics.

Useful signals: component errors, buffer bytes/events, dropped events,
checkpoint state, and sink latency. Combine with VictoriaLogs self-metrics to
answer "is log ingestion current?" for roadmap R4.

### 8. Host overview

Node exporter is already scraped. Add a host page for CPU, memory, pressure
stall, disk I/O, filesystem usage, network throughput, and uptime. Some of this
is embedded in the Jellyfin dashboard, but there is no authoritative host view.

### 9. Tailscale and MagicDNS

Add a small exporter that reports daemon health and peer state from
`tailscale status --json` (or scrape `tailscaled` metrics if configured). Cover:

- daemon up;
- MagicDNS resolution path;
- selected guest DNS dependency (`100.100.100.100` via `tailscale0`);
- peer presence if operationally useful.

### 10. krun network policy readiness

`nas-krun-network-policy.service` publishes
`/run/nas-krun-network/ready/policy-ready`. Export current-boot presence like
the Mullvad readiness metric and alert if it disappears. This is the fail-closed
boundary for every TAP guest, not just media automation.

### 11. Optional per-guest Mullvad traffic

Current `wg-arr` counters are aggregate. If per-service accounting becomes
useful, add nftables counters for each selected TAP and export them. Do not add
high-cardinality personal labels.

## Gaps that are not just dashboards

- **Caddy access-log ingestion** now uses the same journald -> Vector ->
  VictoriaLogs path as Caddy runtime logs. Its HTTP/TLS fields are promoted for
  dashboards, but the access-log path still needs the normal production
  validation before it is treated as a long-term capacity assumption.
- **Mullvad/WireGuard host logs** remain in the host journal and are not in
  VictoriaLogs. The new dashboard documents this but does not change it.
- **`ServiceDown` coverage** is job-driven: any service without a scrape job is
  outside the alert. The media-automation probe job is deliberately excluded
  and covered by its own probe-failure alert.
- **Blackbox self-monitoring** is absent as a direct scrape target.
- Every new dashboard should expose health, resource pressure, errors, and a
  link to relevant logs, and should show missing/stale data rather than only a
  green state.

## Implementation checklist

1. Edit `quadlets/*.toml` for endpoint/consumer changes, then run
   `make generate-quadlets` and include generated files.
2. Add scrape jobs in
   `overlay-root/usr/share/nas/victoria-metrics/promscrape.yml`.
3. Add authored dashboards under
   `overlay-root/usr/share/nas/grafana/dashboards/`. Use
   `victoriametrics-metrics-datasource` for Prometheus-style panels and
   `victoriametrics-logs-datasource` with the stable `victoriametrics-logs`
   UID for LogsQL panels.
4. Add alerts under `overlay-root/usr/share/nas/vmalert/alert-rules.yml`.
5. Add or extend tests under `tests/` for each new collector, dashboard, alert,
   and generated allowlist edge.
6. Run `make check`, `make test`, and `make build` when the image changes.
