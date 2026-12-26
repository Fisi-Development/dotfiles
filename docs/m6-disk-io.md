# Disk scheduling on m6

Chezmoi installs user unit overrides under `~/.config/systemd/user` on m6.
After a targeted apply, run `systemctl --user daemon-reload` and restart
`harbor-front-door-produce.timer` to load the six reporting slots per hour.
The trace sync waits for concurrent Carl backup and job health checks.
Reporting waits for a concurrent trace sync. These ordering rules do not
launch extra jobs or require the earlier job to succeed. The spend collector
runs in its own transient unit, so it gets its own priority settings.

The one-off Btrfs deduplication passes use the transient unit names
`cow-dedupe-full.service` and `cow-dedupe-next.service`. Both get nice 19,
idle I/O and 1 ms of CPU per 100 ms. The CPU limit slows metadata work
even when the disk scheduler gives idle I/O little effect. It does not cap
disk throughput directly. These overrides neither start a scan at boot nor
resume an interrupted process. Rerunning the pass skips already shared data.

Check the active limits with `systemctl --user show cow-dedupe-next.service -p CPUQuotaPerSecUSec -p Nice -p IOSchedulingClass`
during a pass. Compare `/proc/pressure/io` with per-service pressure and
disk latency before adjusting the limits.
