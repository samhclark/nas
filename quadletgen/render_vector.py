"""Render the host Vector journald collector from typed service identity."""

from __future__ import annotations

from .headers import generated_header
from .model import Fleet, Service


VECTOR_CONFIG_PATH = "etc/vector/vector.yaml"


def _component_name(service: Service) -> str:
    """Return a stable Vector component name for a service."""
    return service.info.name.replace("-", "_")


def journald_services(fleet: Fleet) -> tuple[Service, ...]:
    """Return services which opt into host journald collection.

    ``container.log-driver = "journald"`` is deliberately the single
    declaration: Quadlet rendering and Vector collection cannot drift apart.
    """
    return tuple(
        sorted(
            (
                service
                for service in fleet.services
                if service.container.log_driver == "journald"
            ),
            key=lambda service: service.info.name,
        )
    )


def _caddy_access_log_fields() -> list[str]:
    """Extract client HTTP/TLS fields from Caddy's structured access log.

    Caddy's Prometheus endpoint exposes request counts and latency, but not the
    negotiated HTTP version or TLS parameters. Those live in the access log, so
    the journald message is parsed when it is JSON and a small set of fields is
    promoted for LogsQL queries. Numeric TLS identifiers are kept alongside a
    readable name. Unknown numeric IDs use their string representation, and
    values that cannot be converted get a null name.
    """
    return [
        "      parsed, err = parse_json(.message)",
        "      if err == null && is_object(parsed) {",
        "        tls = null",
        "        if is_object(parsed.request) {",
        "          .http_method = parsed.request.method",
        "          .http_proto = parsed.request.proto",
        "          .http_host = parsed.request.host",
        "          .remote_ip = parsed.request.remote_ip",
        "          tls = parsed.request.tls",
        "        }",
        "        if !is_object(tls) {",
        "          tls = parsed.tls",
        "        }",
        "        if is_object(tls) {",
        "          .tls_version = tls.version",
        "          .tls_cipher_suite = tls.cipher_suite",
        "          .tls_curve_id = tls.curve_id",
        "          .tls_alpn = tls.proto",
        "          .tls_resumed = tls.resumed",
        "          .tls_server_name = tls.server_name",
        "        }",
        "        .status = parsed.status",
        "        .duration = parsed.duration",
        "        .level = parsed.level",
        "        .logger = parsed.logger",
        "        .caddy_msg = parsed.msg",
        "      }",
        "      if .tls_version != null {",
        '        .tls_version_name = if .tls_version == 772 {',
        '          "TLS 1.3"',
        "        } else if .tls_version == 771 {",
        '          "TLS 1.2"',
        "        } else if .tls_version == 770 {",
        '          "TLS 1.1"',
        "        } else if .tls_version == 769 {",
        '          "TLS 1.0"',
        "        } else {",
        "          to_string(.tls_version) ?? null",
        "        }",
        "      }",
        "      if .tls_cipher_suite != null {",
        '        .tls_cipher_name = if .tls_cipher_suite == 4865 {',
        '          "TLS_AES_128_GCM_SHA256"',
        "        } else if .tls_cipher_suite == 4866 {",
        '          "TLS_AES_256_GCM_SHA384"',
        "        } else if .tls_cipher_suite == 4867 {",
        '          "TLS_CHACHA20_POLY1305_SHA256"',
        "        } else if .tls_cipher_suite == 49195 {",
        '          "ECDHE-ECDSA-AES128-GCM-SHA256"',
        "        } else if .tls_cipher_suite == 49196 {",
        '          "ECDHE-ECDSA-AES256-GCM-SHA384"',
        "        } else if .tls_cipher_suite == 49199 {",
        '          "ECDHE-RSA-AES128-GCM-SHA256"',
        "        } else if .tls_cipher_suite == 49200 {",
        '          "ECDHE-RSA-AES256-GCM-SHA384"',
        "        } else if .tls_cipher_suite == 52392 {",
        '          "ECDHE-RSA-CHACHA20-POLY1305"',
        "        } else if .tls_cipher_suite == 52393 {",
        '          "ECDHE-ECDSA-CHACHA20-POLY1305"',
        "        } else {",
        "          to_string(.tls_cipher_suite) ?? null",
        "        }",
        "      }",
        "      if .tls_curve_id != null {",
        '        .tls_curve_name = if .tls_curve_id == 4588 {',
        '          "X25519MLKEM768"',
        "        } else if .tls_curve_id == 4587 {",
        '          "SecP256r1MLKEM768"',
        "        } else if .tls_curve_id == 4589 {",
        '          "SecP384r1MLKEM1024"',
        "        } else if .tls_curve_id == 29 {",
        '          "X25519"',
        "        } else if .tls_curve_id == 23 {",
        '          "P-256"',
        "        } else if .tls_curve_id == 24 {",
        '          "P-384"',
        "        } else if .tls_curve_id == 25 {",
        '          "P-521"',
        "        } else {",
        "          to_string(.tls_curve_id) ?? null",
        "        }",
        "      }",
    ]


def vector_config(fleet: Fleet) -> str:
    """Render the complete image-managed Vector configuration."""
    services = journald_services(fleet)
    lines = [
        generated_header("*.toml"),
        "data_dir: /var/lib/nas-vector",
        "",
    ]

    lines += ["sources:"]
    for service in services:
        component = _component_name(service)
        lines += [
            f"  {component}_journald:",
            "    type: journald",
            "    include_matches:",
            "      _UID:",
            f'        - "{service.host.uid}"',
            "    current_boot_only: false",
            "    since_now: false",
            "",
        ]

    lines += ["transforms:"]
    for service in services:
        component = _component_name(service)
        lines += [
            f"  {component}:",
            "    type: remap",
            "    inputs:",
            f"      - {component}_journald",
            "    source: |",
            '      .host = "nas"',
            f'      .service = "{service.info.name}"',
        ]
        if service.info.name == "caddy":
            lines += _caddy_access_log_fields()
        lines.append("")

    lines += ["sinks:", "  victoria_logs:", "    type: http", "    inputs:"]
    for service in services:
        lines.append(f"      - {_component_name(service)}")
    lines += [
        "    uri: http://127.0.0.1:9428/insert/jsonline?_stream_fields=host,service&_msg_field=message&_time_field=timestamp",
        "    compression: gzip",
        "    framing:",
        "      method: newline_delimited",
        "    encoding:",
        "      codec: json",
        "    healthcheck:",
        "      enabled: false",
        "    buffer:",
        "      type: disk",
        "      max_size: 1073741824",
        "      when_full: block",
        "",
    ]
    return "\n".join(lines)
