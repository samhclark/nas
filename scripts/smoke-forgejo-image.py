#!/usr/bin/env python3
# ABOUTME: Smoke-tests the pinned Forgejo rootless image with its real config.
# ABOUTME: Verifies identity, read-only config, secrets, readiness, and restart.

"""Opt-in startup smoke test for the Forgejo rootless image.

The runner materializes the image-controlled config and disposable managed
storage, generates valid secrets through the image's own CLI, starts the
unmodified upstream entrypoint under its declared `1000:1000` identity, and
checks readiness, read-only config, secret loading, the one-off admin CLI path,
clean restart, and host ownership. It uses a disposable temporary directory
under `/var/tmp` and never recreates the production TAP or host UID.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from quadletgen.model import Service  # noqa: E402
from quadletgen.parser import load_service  # noqa: E402


CONTAINER_CLI = os.environ.get("CONTAINER_CLI", "podman")
OVERLAY_ROOT = REPO / "overlay-root"
TIMEOUT_SECONDS = 120
COMMAND_TIMEOUT_SECONDS = 120
SECRET_GENERATORS = {
    "forgejo-secret-key": "SECRET_KEY",
    "forgejo-internal-token": "INTERNAL_TOKEN",
    "forgejo-jwt-secret": "JWT_SECRET",
}
ADMIN_USERNAME = "forgejo-smoke"
ADMIN_EMAIL = "forgejo-smoke@example.invalid"


@dataclass(frozen=True)
class Mount:
    source: Path
    target: str
    read_only: bool

    def argument(self) -> str:
        suffix = "ro,Z" if self.read_only else "Z"
        return f"{self.source}:{self.target}:{suffix}"


def run(
    arguments: list[str],
    *,
    capture: bool = False,
    check: bool = True,
    timeout: int = COMMAND_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [CONTAINER_CLI, *arguments],
        capture_output=capture,
        check=check,
        text=True,
        timeout=timeout,
    )


def service() -> Service:
    return load_service(REPO / "quadlets/forgejo.toml")


def base_arguments(spec: Service, name: str) -> list[str]:
    user = spec.container.container_user
    if user is None or user <= 0:
        raise RuntimeError("Forgejo smoke requires a positive container-user")
    arguments = [
        "run",
        "--name",
        name,
        "--pull=missing",
        "--network=none",
        f"--user={user}:{user}",
        f"--userns=keep-id:uid={user},gid={user}",
    ]
    if spec.container.no_new_privileges:
        arguments.append("--security-opt=no-new-privileges")
    for capability in spec.container.drop_capabilities:
        arguments.append(f"--cap-drop={capability}")
    if spec.container.shm_size_mib is not None:
        arguments.append(f"--shm-size={spec.container.shm_size_mib}m")
    if spec.container.entrypoint is not None:
        arguments.append(f"--entrypoint={spec.container.entrypoint}")
    return arguments


def materialize_config(spec: Service, temporary: Path) -> Path:
    if spec.asset_root is None:
        raise RuntimeError("Forgejo smoke requires the mounted config asset")
    asset_path = Path(spec.asset_root)
    if not asset_path.is_absolute():
        raise RuntimeError("Forgejo asset path must be absolute")
    source = (OVERLAY_ROOT / asset_path.relative_to("/")).resolve(strict=True)
    overlay = OVERLAY_ROOT.resolve()
    if source != overlay and overlay not in source.parents:
        raise RuntimeError("Forgejo config asset escapes overlay-root")
    destination = temporary / "image-assets" / asset_path.relative_to("/")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination, follow_symlinks=False)
    return destination / "app.ini"


def generate_secrets(
    spec: Service,
    temporary: Path,
) -> tuple[dict[str, Path], dict[str, Mount]]:
    secret_dir = temporary / "secrets"
    secret_dir.mkdir(mode=0o700)
    paths: dict[str, Path] = {}
    mounts: dict[str, Mount] = {}
    declared = {secret.name for secret in spec.container.secrets}
    if declared != set(SECRET_GENERATORS):
        raise RuntimeError(
            "Forgejo smoke secret declarations changed: "
            f"{sorted(declared)} != {sorted(SECRET_GENERATORS)}"
        )
    for secret in spec.container.secrets:
        result = run(
            [
                "run",
                "--rm",
                "--network=none",
                "--pull=missing",
                "--entrypoint=/app/gitea/gitea",
                spec.container.image,
                "generate",
                "secret",
                SECRET_GENERATORS[secret.name],
            ],
            capture=True,
            timeout=60,
        )
        value = result.stdout.strip()
        if not value:
            raise RuntimeError(f"Forgejo generated an empty {secret.name}")
        path = secret_dir / secret.name
        path.write_text(value)
        path.chmod(0o400)
        paths[secret.name] = path
        mounts[secret.name] = Mount(
            path,
            secret.target or f"/run/secrets/{secret.name}",
            read_only=True,
        )
    return paths, mounts


def config_mount(spec: Service, config: Path) -> Mount:
    declared = tuple(
        volume
        for volume in spec.container.volumes
        if volume.source == "/usr/share/nas/forgejo/app.ini"
    )
    if len(declared) != 1 or declared[0].options != "ro":
        raise RuntimeError("Forgejo smoke requires the read-only app.ini mount")
    return Mount(config, declared[0].target, read_only=True)


def storage_mount(spec: Service, data: Path) -> Mount:
    exports = {
        export.container_path
        for storage in spec.storage
        for export in storage.exports
        if export.subpath == "."
    }
    if exports != {"/var/lib/gitea"}:
        raise RuntimeError("Forgejo smoke requires one /var/lib/gitea export")
    return Mount(data, "/var/lib/gitea", read_only=False)


def mount_arguments(mounts: list[Mount]) -> list[str]:
    arguments: list[str] = []
    for mount in mounts:
        arguments += ["--volume", mount.argument()]
    return arguments


def environment_arguments(spec: Service) -> list[str]:
    arguments: list[str] = []
    for key, value in spec.container.environment:
        arguments += ["--env", f"{key}={value}"]
    return arguments


def container_arguments(
    spec: Service,
    name: str,
    mounts: list[Mount],
) -> list[str]:
    arguments = base_arguments(spec, name)
    arguments.append("--detach")
    arguments += mount_arguments(mounts)
    arguments += environment_arguments(spec)
    arguments.append(spec.container.image)
    return arguments


def one_off_admin_arguments(
    spec: Service,
    name: str,
    mounts: list[Mount],
) -> list[str]:
    arguments = base_arguments(spec, name)
    arguments.append("--rm")
    arguments += mount_arguments(mounts)
    arguments += environment_arguments(spec)
    arguments += [
        spec.container.image,
        "forgejo",
        "admin",
        "user",
        "create",
        "--username",
        ADMIN_USERNAME,
        "--email",
        ADMIN_EMAIL,
        "--admin",
        "--random-password",
        "--random-password-length",
        "24",
    ]
    return arguments


def wait_for_health(name: str) -> None:
    deadline = time.monotonic() + TIMEOUT_SECONDS
    last_error = ""
    while time.monotonic() < deadline:
        result = run(
            [
                "exec",
                name,
                "curl",
                "--fail",
                "--silent",
                "--show-error",
                "http://127.0.0.1:3000/api/healthz",
            ],
            capture=True,
            check=False,
            timeout=10,
        )
        if result.returncode == 0 and '"status": "pass"' in result.stdout:
            return
        last_error = (result.stderr or result.stdout).strip()
        running = run(
            ["inspect", "--format={{.State.Running}}", name],
            capture=True,
            check=False,
            timeout=10,
        )
        if running.returncode != 0 or running.stdout.strip() != "true":
            break
        time.sleep(1)

    logs = run(["logs", name], capture=True, check=False, timeout=30)
    state = run(
        [
            "inspect",
            "--format={{.State.Status}} exit={{.State.ExitCode}} error={{.State.Error}}",
            name,
        ],
        capture=True,
        check=False,
        timeout=10,
    )
    raise RuntimeError(
        f"Forgejo did not become ready: {last_error}\n"
        f"container state: {(state.stdout or state.stderr).strip()}\n"
        f"{logs.stdout}{logs.stderr}"
    )


def assert_exec(name: str, command: list[str], description: str) -> str:
    result = run(["exec", name, *command], capture=True)
    if result.returncode != 0:
        raise RuntimeError(f"{description} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def ownership_snapshot(path: Path) -> dict[Path, tuple[int, int]]:
    paths = [path, *sorted(path.rglob("*"))]
    return {
        candidate.relative_to(path): (
            candidate.lstat().st_uid,
            candidate.lstat().st_gid,
        )
        for candidate in paths
    }


def assert_host_ownership(
    path: Path,
    before: Mapping[Path, tuple[int, int]],
    description: str,
) -> None:
    after = ownership_snapshot(path)
    expected = (os.geteuid(), os.getegid())
    for relative, ownership in after.items():
        if ownership != expected:
            raise RuntimeError(
                f"{description} changed host ownership for {relative}: "
                f"expected {expected[0]}:{expected[1]}, "
                f"got {ownership[0]}:{ownership[1]}"
            )
    for relative, ownership in before.items():
        if after.get(relative) != ownership:
            raise RuntimeError(
                f"{description} changed existing host ownership for {relative}: "
                f"before {ownership[0]}:{ownership[1]}, "
                f"after {after.get(relative)}"
            )


def smoke_forgejo(
    spec: Service,
    temporary: Path,
) -> None:
    name = f"forgejo-smoke-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    data = temporary / "data"
    data.mkdir(mode=0o750)
    before = ownership_snapshot(data)
    config = materialize_config(spec, temporary)
    config_digest = hashlib.sha256(config.read_bytes()).digest()
    _secret_paths, secret_mounts = generate_secrets(spec, temporary)
    mounts = [
        storage_mount(spec, data),
        config_mount(spec, config),
        *secret_mounts.values(),
    ]
    for secret in spec.container.secrets:
        target = secret.target or f"/run/secrets/{secret.name}"
        if target not in {mount.target for mount in mounts}:
            raise RuntimeError(f"Forgejo smoke did not mount {target}")

    print(f"smoke Forgejo: {spec.container.image}", flush=True)
    failure: Exception | None = None
    try:
        run(container_arguments(spec, name, mounts), capture=True)
        wait_for_health(name)
        identity = assert_exec(
            name,
            ["sh", "-c", "id -u; id -g"],
            "Forgejo process identity check",
        ).splitlines()
        if identity != ["1000", "1000"]:
            raise RuntimeError(f"Forgejo ran as {identity!r}, expected 1000:1000")
        assert_exec(
            name,
            [
                "sh",
                "-c",
                "test -r /etc/forgejo/app.ini && "
                "if (: >> /etc/forgejo/app.ini) 2>/dev/null; then exit 1; fi && "
                "test -r /run/secrets/forgejo-secret-key && "
                "test -r /run/secrets/forgejo-internal-token && "
                "test -r /run/secrets/forgejo-jwt-secret",
            ],
            "Forgejo read-only config and secrets check",
        )
        assert_exec(
            name,
            [
                "sh",
                "-c",
                "test -f /var/lib/gitea/data/forgejo.db && "
                "test -d /var/lib/gitea/git",
            ],
            "Forgejo storage initialization check",
        )
        if hashlib.sha256(config.read_bytes()).digest() != config_digest:
            raise RuntimeError("Forgejo modified the read-only app.ini")
        assert_host_ownership(data, before, "Forgejo startup")

        run(["stop", name], capture=True, timeout=60)
        admin_name = f"forgejo-smoke-admin-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        run(one_off_admin_arguments(spec, admin_name, mounts), capture=True)
        run(["start", name], capture=True, timeout=60)
        wait_for_health(name)
        if hashlib.sha256(config.read_bytes()).digest() != config_digest:
            raise RuntimeError("Forgejo modified app.ini after restart")
        assert_host_ownership(data, before, "Forgejo restart")
    except Exception as exc:
        failure = exc
        logs = run(["logs", name], capture=True, check=False, timeout=30)
        print(f"{logs.stdout}{logs.stderr}", file=sys.stderr, flush=True)
    finally:
        run(["rm", "--force", "--ignore", name], capture=True, timeout=30)
        try:
            assert_host_ownership(data, before, "Forgejo smoke data")
        except Exception as exc:
            if failure is None:
                failure = exc
    if failure is not None:
        raise failure


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="forgejo-image-smoke-",
        dir="/var/tmp",
    ) as root:
        smoke_forgejo(service(), Path(root))
    print("Forgejo image smoke test passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
