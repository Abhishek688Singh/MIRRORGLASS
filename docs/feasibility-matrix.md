# MIRRORGLASS Layer 0 Feasibility Matrix

Field-by-field descriptor mutability and inspectability across Linux (V4L2 + PulseAudio/PipeWire), Windows (DirectShow / Media Foundation), and macOS (CoreMediaIO / HAL).

Legend:
- `writable`: Software-configurable at device creation or module load without kernel/OS signing bypass.
- `partly writable`: Configurable within OS constraints (e.g., bus/port topology or driver-defined strings remain visible to privileged probes).
- `fixed`: Controlled by kernel bus enumeration, hardware topology, or OS code-signing/entitlements.
- `unknown`: Requires target-platform hardware validation.

| Descriptor / Attribute | Linux (`mirrorcam.ko` + PulseAudio) | Windows (`MirrorCamFilter` DirectShow) | macOS (`MirrorCam.plugin` CMIO) | Notes / Observable Artifacts |
|---|---|---|---|---|
| `idVendor` (`VID`) | `partly writable` (sysfs/udev/module param for virtual; USB bus fixed for real) | `partly writable` (INF/registry `HardwareID`) | `partly writable` (`Info.plist` / CMIO property) | `v4l2-ctl --all` shows `card`/`bus_info`; `lsusb -v` only lists real USB devices (no USB descriptor tree for virtual V4L2). |
| `idProduct` (`PID`) | `partly writable` (same as `idVendor`) | `partly writable` | `partly writable` | Same as above; mismatch between V4L2 `card` and `lsusb` absence is an observable artifact. |
| `serial` | `writable` (module param / `udev` property) | `writable` (DeviceInterface / registry) | `writable` (`kCMIODevicePropertyDeviceUID`) | Variant B copies built-in camera serial; Variant A uses fresh synthetic serial. |
| `USB bus path` (`bus_info` / `DEVPATH`) | `partly writable` (`v4l2_capability.bus_info` writable; sysfs `/sys/devices/virtual/...` vs `/sys/devices/pci...` is `fixed`) | `fixed` (PnP enumerator path `ROOT\...` vs `USB\VID_...`) | `fixed` (IOKit registry plane) | Kernel sysfs path (`/sys/devices/virtual/` vs `pci0000:00/...`) cannot be spoofed without kernel bus emulation. |
| `driver` (`v4l2_capability.driver`) | `writable` (module `driver` string, up to 16 bytes) | `fixed` (driver binary / filter CLSID) | `fixed` (extension bundle ID) | Variant B sets `uvcvideo` in `v4l2_capability.driver`; `lsmod` / `readlink /sys/class/video4linux/videoN/device/driver` still reveals `mirrorcam` unless hidden. |
| `card` (`v4l2_capability.card`) | `writable` (module param, up to 32 bytes) | `writable` (FriendlyName) | `writable` (`kCMIOObjectPropertyName`) | Directly exposed to WebRTC `enumerateDevices()` `label`. |
| `signing cert` | `fixed` (kernel module signature if Secure Boot / `CONFIG_MODULE_SIG_FORCE` enabled) | `fixed` (EV Authenticode + WHQL for kernel/AVStream; user-mode DirectShow unsigned or self-signed) | `fixed` (Apple Developer ID + `com.apple.developer.system-extension.install` + notarization) | See `layer1_vcam/docs/windows_directshow.md` and `macos_cmio.md` for D11 cost analysis. |
| `firmware` (`version` / `uvc` quirks) | `writable` (`v4l2_capability.version` u32) | `partly writable` | `fixed` | `v4l2_capability.version` is writable in `vidioc_querycap`. |
| `capabilities` / `device_caps` | `writable` (`V4L2_CAP_VIDEO_CAPTURE \| V4L2_CAP_STREAMING \| V4L2_CAP_READWRITE`) | `writable` (IAMStreamConfig / KSPROPERTY) | `writable` (CMIOStream format descriptions) | Must match `V4L2_PIX_FMT_YUYV` / `NV12` / `BGR24` negotiated by Chrome/Zoom. |
| `audio_device` (`mirrorcam_sink.monitor`) | `writable` (PulseAudio/PipeWire `device.description`, `device.nick`) | `writable` (WASAPI / Virtual Audio Cable) | `writable` (CoreAudio HAL `AudioServerPlugIn`) | `pactl` / PipeWire node properties expose `node.driver` / `factory.name` (`module-null-sink`). |

