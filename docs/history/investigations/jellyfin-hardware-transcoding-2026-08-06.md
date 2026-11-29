# Jellyfin hardware transcoding evidence, 2026-08-06

> Archived evidence — not authoritative. This is a dated investigation,
> not a current operational procedure.

See the
[active handoff](../../investigations/jellyfin-hardware-transcoding.md) for the
current decision and execution boundary. Versions and observations below are
from the investigation, not claims about the current deployment.

The host had an Intel Alder Lake-N GPU (`8086:46d1`) using `i915`.
`_nas_jellyfin` could access `/dev/dri/renderD128`. The official Jellyfin image
exposed Intel iHD decode and encode profiles under ordinary crun; passing the
same device directly into krun did not work. The crun result was a diagnostic
control, not an accepted production runtime.

With libkrun 1.19 and virglrenderer 1.3, `krun.gpu_flags=2048` crashed the
VMM with status 139 before guest startup. DRM native-context mask `1411`
booted a Fedora 44 guest with Mesa 26.1.5, but the libkrunfw 5.5.0 Linux
6.12.91 guest exposed only `VAEntrypointVideoProc`, not decode or encode, and
logged rejected VirtIO-GPU commands. The host kernel was 7.1.4.

The [external-kernel prototype](../../../containers/jellyfin-krun-kernel-prototype/README.md)
selected an image-contained Linux 6.18.42 ELF kernel through `/.krun_vm.json`.
It booted the OCI root, mediated GPU, and virtio-net through passt in a
temporary host network namespace, then exited cleanly without replacing host
libkrunfw. Mesa 26.1.5 again reported only `VAEntrypointVideoProc`, generic
VirGL, and VirtIO-GPU `0x1200` errors. Guest kernel age alone was therefore
not sufficient to explain the missing codecs. Production Jellyfin was not
restarted or reconfigured; a disposable image was imported into its rootless
store. The local prototype built a 28.2 MiB kernel and 159 MiB OCI archive.

Fedora's libkrun build enabled `GPU=1`, and the installed library returned `1`
for `krun_has_feature(KRUN_FEATURE_GPU)`. This proves GPU support was present,
not that Intel VA-API native context worked. The libkrunfw 5.5.0 30-patch
kernel stack failed to apply to Linux 6.18.42 at the first patch. Patch 0018
addresses fence passing and did not apply cleanly; its relevance to the observed
fallback remains unproven. The separate TSI series would require substantial
additional porting. Nested rootless pasta tests found passt listeners confined
to the container's private namespace, with outer port publishing controlling
host exposure; this did not validate the production routed-TAP topology.

Sources consulted during the investigation:

- [Jellyfin Intel hardware acceleration](https://jellyfin.org/docs/general/post-install/transcoding/hardware-acceleration/intel/)
- [QEMU virtio-gpu and DRM native context](https://www.qemu.org/docs/master/system/devices/virtio/virtio-gpu.html)
- [libkrun source](https://github.com/containers/libkrun) and [1.19 GPU build feature](https://github.com/libkrun/libkrun/blob/v1.19.0/Makefile)
- [crun 1.28 krun annotations](https://github.com/containers/crun/blob/1.28/krun.1.md)
- [libkrunfw 5.5.0 kernel build](https://github.com/containers/libkrunfw/blob/v5.5.0/Makefile) and [fence-passing patch 0018](https://github.com/containers/libkrunfw/blob/v5.5.0/patches/0018-drm-virtio-Support-fence-passing-feature.patch)
- [Linux kernel releases](https://www.kernel.org/)
- [Fedora 44 libkrun spec](https://src.fedoraproject.org/rpms/libkrun/raw/f44/f/libkrun.spec) and [virglrenderer spec](https://src.fedoraproject.org/rpms/virglrenderer/raw/f44/f/virglrenderer.spec)
- [smolvm GPU requirements](https://github.com/smol-machines/smolvm#known-limitations)
- [Podman 5.8.1 Quadlet AddDevice reference](https://docs.podman.io/en/v5.8.1/markdown/podman-systemd.unit.5.html#adddevice)
