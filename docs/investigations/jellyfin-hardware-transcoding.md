# Jellyfin hardware transcoding under libkrun

Jellyfin remains under libkrun with software processing. The August 2026
experiments did not expose usable Intel media codecs through the microVM.
Both the bundled Linux 6.12.91 guest and an external Linux 6.18.42 guest with
Mesa 26.1.5 exposed only `VAEntrypointVideoProc` and rejected VirtIO-GPU
commands. The external kernel booted successfully, so kernel age alone did
not explain the missing codecs.
With direct GPU access under ordinary rootless crun, `vainfo` advertised
Intel encode and decode entrypoints. Production Jellyfin and its plugins
require the VM boundary.

Use the [playback dashboard](../operations/jellyfin-monitoring.md) to measure
representative client workloads after scans and subtitle extraction settle.
Distinguish Direct Play, Direct Stream, audio transcoding, subtitle burn-in,
and video transcoding; capture the ffmpeg command and resource use when useful.
Try text subtitles instead of forced graphical subtitle burn-in, schedule
expensive library work outside viewing time, and reconsider resource limits
only with steady-state evidence. Software processing is acceptable if normal
playback remains responsive.

If the workload justifies another experiment, first seek upstream guidance
with the versions and rejected VirtIO-GPU commands from the experiment. The
one bounded private-kernel follow-up is to adapt libkrunfw 5.5.0's
[fence-passing patch 0018](https://github.com/containers/libkrunfw/blob/v5.5.0/patches/0018-drm-virtio-Support-fence-passing-feature.patch)
to the existing [external-kernel prototype](../../containers/jellyfin-krun-kernel-prototype/README.md).
Keep the image, Mesa version, GPU flags, isolated passt runner, and capability
criterion comparable. Capture negotiated virtio-gpu features, initialization
logs, and the full `vainfo` output. If it still exposes only
`VAEntrypointVideoProc`, stop private microVM GPU work unless upstream
identifies another specific, bounded missing component.

If decode or encode entrypoints appear, prove the corresponding VA-API operation
with ffmpeg from the fleet's pinned Jellyfin image before considering production
networking or integration. A production solution must
be reproducible, isolated to Jellyfin, preserve its storage and security
contracts, provide a measurable playback benefit, and have a maintainable
update path. Otherwise retain software processing or evaluate a full KVM/QEMU
guest with GPU assignment. Do not start a broad libkrunfw or TSI forward-port
without new causal evidence.

Experiments must not stop or reconfigure production Jellyfin or mount its
config, cache, or media. Do not replace host libkrunfw for a probe. Follow the
repository's NAS execution boundary: prepare reviewed operator commands and
wait for their output. Pin experimental artifacts and record their cleanup.
The passt prototype's networking result does not establish compatibility with
the production routed TAP; validate that separately if the GPU gate passes.
