# Observer Machine Setup Specification (Layer 6, D7 / D20)

## Hardware & OS Matrix

| Observer Role | Supported OS | Target Clients | Capture Interface | Notes |
|---|---|---|---|---|
| Primary Observer | Ubuntu 24.04 x86_64 | Zoom, Google Meet (Chrome), Microsoft Teams (Web) | OBS / FFmpeg x11grab + PulseAudio monitor | Isolated VLAN with `chrony` NTP server on build host. |
| macOS Observer | macOS 14+ (Apple Silicon / Intel) | Zoom, Meet, Teams, **Respondus LockDown Browser** | `avfoundation` screen + BlackHole 2ch audio | Required when testing Respondus Monitor (no Linux client). |
| Windows Observer | Windows 11 23H2 | Zoom, Meet, Teams, **Respondus LockDown Browser** | `gdigrab` / `ddagrab` + WASAPI loopback | Alternative Respondus Monitor observer. |

## Network Isolation & Clock Sync
- Build machine and Observer machine are connected over an isolated gigabit switch (no external internet except controlled Meet/Teams/Zoom test rooms).
- `chrony` runs on both machines with local stratum-1/peer sync (`chronyc tracking` residual `< 2 ms`).
- Every session logs `session_start` with both `CLOCK_MONOTONIC` and `CLOCK_REALTIME` (`ts_monotonic_ns`, `ts_realtime_ns`).

