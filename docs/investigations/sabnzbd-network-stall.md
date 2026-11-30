# SABnzbd network stall

On November 1, 2026, Radarr and Sonarr could no longer reach SABnzbd. The
SABnzbd process kept logging and its TAP still appeared configured, but the
guest stopped answering inbound ARP and HTTP requests. Restarting just the
SABnzbd service recreated the guest and restored HTTP and download progress.

## If it recurs

Before restarting, decide whether to preserve evidence from the stalled guest.
Compare an HTTP probe to SABnzbd with a probe to a healthy peer. Capture a
short sample of TAP counters and the relevant host journal timestamps. The
restart discards the old guest state.

After an operator-run SABnzbd restart, verify three things separately:

1. The SABnzbd HTTP endpoint responds.
2. An actual download advances.
3. Radarr and Sonarr can submit work and their queues recover.

The November incident confirmed the first two. Radarr still reported its
earlier download-client failure at the last check.

The cause remains open. A local experiment suggested a possible libkrun
receive-notification problem. Linking it to a sustained stall would require
evidence from a recurrence or a disposable VM. Further investigation is
deferred. Any upstream report or patch requires a separate operator decision.
