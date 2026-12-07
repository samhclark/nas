# NAS development VM

Run `make nas-dev` from the NAS repository on a Linux x86-64 host with
[smolvm 1.39.6 or newer](https://github.com/smol-machines/smolvm/releases),
writable `/dev/kvm`, and
[nested KVM enabled](https://github.com/smol-machines/smolvm/blob/main/docs/nested-virtualization.md).
The first launch provisions Fedora, Docker with Buildx, rootless Podman,
NAS smoke-test tools, Python 3.14, and Homebrew. Homebrew installs OpenCode
and Pi. `make nas-dev` opens
an interactive Bash shell at `/workspace` in your current terminal. Later
launches reuse the same machine. Exit the shell to leave it running, or run
`make nas-dev-stop` on the host to release its resources.

The launcher clones the current local commit and its history into
`${XDG_DATA_HOME:-$HOME/.local/share}/nas-dev/checkout` on first use, on branch
`nas-dev`. Commit changes you want included before the first launch. The
guest sees the clone under `/workspace` and commits there are immediately
visible on the host. Choose `NAS_DEV_STATE` for a separate machine and clone.
Set `SMOLVM` to use a specific release wrapper. The first creation honors
`NAS_DEV_CPUS`, `NAS_DEV_MEM` (MiB), and `NAS_DEV_STORAGE` (GiB), which default
to 4, 8192, and 100. Guest home and container storage live on the VM disk.

At first use, the launcher also snapshots the host's local branches and its
cached remote branches. In the guest, list them with `git branch -r` and use
`git switch -c review snapshot/remotes/origin/BRANCH` to review a branch.
For a fork PR, fetch its head on the host before seeding, for example
`git fetch origin refs/pull/123/head:refs/heads/pr-123`, then use
`git switch -c review-123 snapshot/local/pr-123` in the guest.
These are offline snapshots. The guest clone has no configured remote.

The VM gets public internet access with smolvm's `--block-private` policy.
The only writable host directory shared with the guest is its dedicated
clone. The launcher leaves host credentials and agent sockets on the host.
Keep production NAS credentials out of the guest and follow the
NAS execution boundary in `AGENTS.md`. Review guest changes before using
the clone with host tools that execute repository-controlled code or
configuration.

Set a Git author inside the guest, then run `opencode` or `pi` from
`/workspace`. Use `brew install <formula>` for additional CLI tools.
For a VM created before Homebrew was added, run
`./scripts/nas-dev.sh install-brew` on the host. The launcher puts
Homebrew's binaries first on the guest shell's path.
For noninteractive commands use `./scripts/nas-dev.sh exec <command>` on
the host. Use the existing [release and testing workflows](../architecture/release-and-testing.md)
for smoke-test fixtures and inputs. `make build` needs read access for the
GitHub release lookup. The exact-image smoke test needs a freshly built image.

## Git handoff and refresh

The VM checkout is a persistent standalone clone with no configured origin.
Relaunching the VM reuses it without fetching updates from the host checkout.
The current workflow is to move commits in both directions from the host
using local-path fetches. Run these commands from the regular NAS checkout.

To review VM work, fetch the VM branch and create a local review branch:

```sh
vm_checkout="${NAS_DEV_STATE:-${XDG_DATA_HOME:-$HOME/.local/share}/nas-dev}/checkout"
git fetch "$vm_checkout" nas-dev
git branch review/nas-dev FETCH_HEAD
```

To refresh the VM checkout between tasks, make sure its working tree is clean
and it is on `nas-dev`. Fetch the host's `main` and fast-forward:

```sh
git -C "$vm_checkout" fetch "$PWD" main
git -C "$vm_checkout" merge --ff-only FETCH_HEAD
```

If the branches diverged, including after a squash merge or cherry-pick,
the fast-forward stops. A fresh task branch from the fetched `main` preserves
the old branch, while a rebase can carry forward commits still needed in the VM.

This handoff is manual in both directions. A future refinement could make
importing a task and starting the next one from an updated baseline routine
while preserving unfinished VM work.

## Direct Immich libkrun smoke

The smolvm 1.39.6 bundled kernel lacks `io.weight` and `io.max`. For
`make smoke-immich-backup-krun`, build matching firmware with I/O cost and
throttling support. This uses the [libkrunfw revision from smolvm 1.39.6](https://github.com/smol-machines/smolvm/tree/v1.39.6)
and the kernel checksum in its Makefile. Build it once on the host with
the kernel build dependencies and `uv`.

```sh
mkdir -p "$HOME/.local/share"
firmware=$(mktemp -d "$HOME/.local/share/nas-dev-firmware.XXXXXXXX")
git init "$firmware/src"
git -C "$firmware/src" fetch --depth=1 https://github.com/smol-machines/libkrunfw.git db0518617a013fa4af34722aaa7268962b31085b
git -C "$firmware/src" checkout --detach FETCH_HEAD
sed -i -E 's/^# (CONFIG_BLK_CGROUP_IOCOST|CONFIG_BLK_DEV_THROTTLING) is not set$/\1=y/' "$firmware/src/config-libkrunfw_x86_64"
sed -i 's/shasum -a 256 -c -/sha256sum -c -/' "$firmware/src/Makefile"
uv run --no-project --with pyelftools==0.32 make -C "$firmware/src" -j"$(nproc)"
lib_dir="$(dirname "$(realpath "$(command -v smolvm)")")/lib"
mkdir "$firmware/lib"
cp -aL "$lib_dir/." "$firmware/lib/"
cp --remove-destination "$firmware/src/libkrunfw.so.5.5.0" "$firmware/lib/libkrunfw.so.5"
make nas-dev-stop
export SMOLVM_LIB_DIR="$firmware/lib"
make nas-dev
```

If Fedora 45 installs crun 1.31, run `sudo dnf downgrade -y crun crun-krun`
inside the development guest before the direct smoke. The base Fedora 45
release has 1.29.1. [Upstream read-only mount issue](https://github.com/containers/podman/issues/30301).

## Optional Tinfoil access

Run [Tinfoil Proxy](https://github.com/tinfoilsh/tinfoil-proxy) on the host
loopback at port 3301. It forwards the bearer token from the incoming request.
Use a host-side [Caddy Unix listener](https://caddyserver.com/docs/caddyfile/directives/bind)
to supply the token while sharing just that model endpoint with the VM.

Set `NAS_DEV_MODEL_SOCKET` to an absolute socket path in a private host
directory, and give only the host Caddy process the `TINFOIL_API_KEY`
environment variable. Run Caddy with this configuration.

```caddyfile
{
	admin off
	persist_config off
}

http://:3301 {
	bind unix/{$NAS_DEV_MODEL_SOCKET}|0600
	@model_api path /v1/models /v1/chat/completions
	handle @model_api {
		reverse_proxy 127.0.0.1:3301 {
			header_up Authorization "Bearer {env.TINFOIL_API_KEY}"
		}
	}
	respond 404
}
```

Once Caddy is listening, run `make nas-dev` with `NAS_DEV_MODEL_SOCKET`
exported and a new `NAS_DEV_STATE`. The socket is selected at VM creation.
In the guest, `curl http://127.0.0.1:3301/v1/models` lists available models.
Add this provider to `~/.config/opencode/opencode.json` in the guest, replacing
`MODEL_ID` with a model from that list. Requests through the relay use the host
account's inference credits.

```json
{
  "providers": {
    "tinfoil-local": {
      "package": "@opencode/ai/providers/openai-compatible",
      "name": "Tinfoil via host",
      "settings": {
        "baseURL": "http://127.0.0.1:3301/v1",
        "apiKey": "host-relay"
      },
      "models": {
        "MODEL_ID": { "modelID": "MODEL_ID", "name": "Tinfoil model" }
      }
    }
  }
}
```
