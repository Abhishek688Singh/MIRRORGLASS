# MIRRORGLASS Per-Layer Observable Artifact Catalogue

| Layer | Component | Observable Artifacts / Detection Surface |
|---|---|---|
| L1 | `mirrorcam.ko` | Sysfs `/sys/devices/virtual/` path vs PCI/USB bus topology; absence of matching `lsusb -v` USB descriptor tree even in Variant B. |
| L1b | `mirrorcam_sink.monitor` | PulseAudio/PipeWire `factory.name = module-null-sink` and `node.driver` properties. |
| L2 | `PlaybackEngine` | Periodic FFT peaks in frame-to-frame difference energy on plain profile; reduced by matched noise + jittered blink/breathing. |
| L3 | `HybridSpeechGate` | Gate-boundary mouth-region step transitions when `resolved_speaking` flips. |
| L4 | `LipSyncEngine` / `AudioDelayLine` | A/V offset step changes across real↔generated transitions; mouth-patch boundary smoothness. |
| L5 | `compositor.cpp` | PRNU sensor-noise correlation drop on generated segments; `frame_held` / crossfade luminance-variance dip. |

