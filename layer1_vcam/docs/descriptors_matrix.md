# Layer 1 Descriptors Matrix (Variant A vs. Variant B)

Recorded for Phase 2 §10 Verification Gate.

| Field (`v4l2-ctl --all` / `udevadm`) | Variant A (`descriptor_set=0`, Fresh) | Variant B (`descriptor_set=1`, Copied) | Mutability Note |
|---|---|---|---|
| `Driver name` | `mirrorcam` | `<copied: uvcvideo>` | Configurable via `driver_name=` param; `sysfs` driver symlink still points to `mirrorcam`. |
| `Card type` | `MirrorCam Virtual Camera` | `<copied: Integrated Camera>` | Configurable via `card_name=` param. |
| `Bus info` | `platform:mirrorcam-0` | `<copied: usb-0000:00:14.0-1>` | `v4l2_capability.bus_info` is writable; `udevadm` `DEVPATH` remains `/devices/virtual/...`. |
| `Driver version` | `1.0.0` | `<copied: kernel uvc version>` | Configurable via `fw_version=` param. |
| `Serial` | `MG-0001-FRESH` | `<copied: built-in serial>` | Configurable via `serial_str=` param. |
| `Pixel format` | `YUYV` (`1280x720`, 30 fps) | `YUYV` (`1280x720`, 30 fps) | Matched to WebRTC / Zoom negotiation. |

