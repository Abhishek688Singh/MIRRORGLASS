# MIRRORGLASS

**MIRRORGLASS** is a five-layer real-time software camera and virtual audio pipeline on Linux (with Windows/macOS documented for reference) that composites a live USB webcam against a lip-synced clip player, presents the stream to the OS via a custom V4L2 kernel driver (`mirrorcam.ko`) and virtual microphone (`mirrorcam_sink.monitor`), and records a frame-accurate ground-truth dataset (`labels.json`, `labels.mkv`, `events.jsonl`) across a two-machine isolated network.

---

## 1. System Architecture

```mermaid
flowchart TB
    subgraph Inputs["Hardware and Recorded Inputs"]
        CAM["Physical Webcam - dev video0"]
        MIC["Physical Mic - 16 kHz mono"]
        CLIPS["Gesture Corpus - clips mp4"]
        KEYS["GUI, Terminal, evdev, USB Relay E-Stop"]
    end

    subgraph L3["Layer 3 - Controller, FSM and Speech Gate"]
        ROUTER["HotkeyRouter"]
        FSM["ControllerFSM"]
        ESTOP["EStopController - under 100 ms"]
        GATE["WebRtcVadGate and HybridSpeechGate"]
    end

    subgraph L2_L4["Layer 2 and Layer 4 - Player, Lip-Sync and Delay"]
        L2["PlaybackEngine - PyAV and MotionAugmentor"]
        L4["LipSyncEngine - S3FD and Wav2Lip CUDA"]
        ADELAY["AudioDelayLine - FIFO under 40 ms"]
        PROF["PerfettoTracer - Spans and GPU 10 Hz"]
    end

    subgraph L5["Layer 5 - C++17 Compositor and SHM"]
        COMP["mirrorglass_compositor - libswscale BT.709"]
        SHM["SHM SPSC Ring - dev shm mirrorcam_frames"]
    end

    subgraph L1["Layer 1 - OS Virtual Video and Audio"]
        KMOD["mirrorcam.ko - dev video10 YUYV"]
        VMIC["mirrorcam_sink.monitor - PulseAudio"]
    end

    subgraph L6_L9["Layer 6 and Phase 9 - Dataset and Detectors"]
        CALL["Zoom, Google Meet, Teams, Respondus"]
        OBS["Observer Machine and align_recordings.py"]
        EV["EventServer - AF_UNIX to events.jsonl"]
        PKG["build_dataset.py - labels and meta"]
        DET["analysis - PRNU, AV-Sync, score_checker"]
    end

    CAM -->|"ffmpeg BGR24"| COMP
    CLIPS --> L2
    L2 -->|"Base Frame"| L4
    MIC -->|"parec 16 kHz"| GATE
    MIC -->|"parec 16 kHz"| ADELAY
    GATE -->|"resolved_speaking"| L4
    L4 -->|"16 px Feathered Blend"| COMP

    KEYS --> ROUTER
    ROUTER --> FSM
    ROUTER --> ESTOP
    FSM -->|"Source and Gesture"| L2
    FSM -->|"Real vs Generated"| COMP

    COMP --> SHM
    SHM -->|"bgra_to_yuyv"| KMOD
    ADELAY -->|"pacat"| VMIC

    KMOD --> CALL
    CALL --> OBS
    VMIC --> CALL
    L2 --> EV
    L3 --> EV
    L4 --> EV
    L5 --> EV
    EV --> PKG
    L4 --> PROF
    OBS --> PKG
    PKG --> DET
```

---

## 2. Video Data Flow

1. **Physical Capture:** `open_camera_reader()` reads `1280×720 @ 30 fps` raw `bgr24` frames from `/dev/video0` via `ffmpeg -f v4l2` (or generates synthetic frames in `--synthetic` mode).
2. **Layer 2 Clip Corpus & Motion (`layer2_player/`):**
   - [PlaybackEngine](./layer2_player/player.py) loads `clips/*.mp4` (`idle_01.mp4`, `speak_neutral_01.mp4`, `blink_01.mp4`, `head_left_01.mp4`, `head_right_01.mp4`, `hand_raise_01.mp4`).
   - Continuous states (`IDLE`, `SPEAK_NEUTRAL`, `SPEAK_EMPHATIC`) use **ping-pong indexing** (`0 → N-1 → 1 → 0`) for seamless looping; one-shot gestures (`BLINK`, `HEAD_LEFT`, `HEAD_RIGHT`, `HAND_RAISE`) play once and auto-return to the previous feed.
   - [MotionAugmentor](./layer2_player/motion.py) applies `plain` (fixed Gaussian `sigma=2.0`, `0.2 Hz` breathing) or `matched` augmentation fitted to `calibration/real_cam_baseline.mkv`, verified with [fft_check.py](./layer2_player/tools/fft_check.py).
3. **Layer 4 Lip-Sync (`layer4_lipsync/`):**
   - [LipSyncEngine](./layer4_lipsync/lipsync_engine.py) & [wav2lip_model.py](./layer4_lipsync/wav2lip_model.py) accumulate 16 kHz audio into a 3800-sample buffer and compute an 80-bin mel-spectrogram `(1, 1, 80, 16)`.
   - **S3FD** (`s3fd-619a316812.pth`) detects the face every 10 frames; if confidence `< 0.7`, emits `lip_sync_occluded=true` and passes the frame untouched.
   - **Wav2Lip** (`wav2lip_gan.pth`) synthesizes the `96×96` mouth region on CUDA and blends the lower half back using `feathered_mouth_blend(..., feather_px=16)` (with numpy mouth-warp fallback when weights/CUDA are absent and [musetalk_backend.py](./layer4_lipsync/musetalk_backend.py) for fallback parity).
4. **Layer 5 Compositor & SPSC Ring (`layer5_compositor/`, `common/`):**
   - Frames are pushed as BGRA into `/dev/shm/mirrorcam_frames` ([ShmRingBuffer](./common/shm_ring.py) / [shm_ring.hpp](./common/shm_ring.hpp): 64-byte header, magic `0x4D43414D`, 8 slots × `1920×1080×4 + 64B`).
   - [compositor.cpp](./layer5_compositor/compositor.cpp) runs `libswscale` BT.709 normalization, `crossfade_bgra()`, and `evaluate_phase_alignment()` (`PROCEED` / `FRAME_HELD` / `SWITCH_REJECTED`).
5. **Layer 1 Virtual Camera (`layer1_vcam/mirrorcam_kmod/`):**
   - BGRA frames are converted to `YUYV 4:2:2` (`bgra_to_yuyv`) and written via `os.write()` to [mirrorcam.ko](./layer1_vcam/mirrorcam_kmod/mirrorcam.c) (`/dev/video10`), which serves them to **Zoom / Google Meet / Teams / Respondus** via `videobuf2-vmalloc`.

---

## 3. Audio Data Flow

1. **Mic Capture:** `LiveMicAudio` in [scripts/gui.py](./scripts/gui.py) captures 16 kHz mono float32 PCM via `parec`.
2. **Layer 3 Speech Gate:** [WebRtcVadGate](./layer3_control/mic_gate.py) evaluates 20 ms PCM frames (with RMS fallback) and `HybridSpeechGate` combines VAD with a `pactl list sources` OS-mute poller and 300 ms hangover:
   ```
   resolved_speaking = VAD_active OR (OS_unmuted AND VAD_active_within_300ms)
   ```
3. **Layer 4 Delay Line & Layer 1b Virtual Mic:** [AudioDelayLine](./layer4_lipsync/audio_delay.py) delays audio by `measured_video_latency_ms - target_av_offset_ms` (`< 40 ms` A/V offset) and streams via `pacat` into `mirrorcam_sink`, exposed to call apps as `mirrorcam_sink.monitor`.

---

## 4. Control Flow & State Machine (Layer 3)

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> SPEAKING: Key 2 - Generated Feed
    IDLE --> GESTURE_BLINK: Key b - Blink
    IDLE --> GESTURE_HEAD_LEFT: Key l - Head Left
    IDLE --> GESTURE_HEAD_RIGHT: Key r - Head Right
    IDLE --> GESTURE_HAND_RAISE: Key h - Hand Raise

    SPEAKING --> IDLE: Key 1 - Real Camera
    SPEAKING --> GESTURE_BLINK: Key b
    SPEAKING --> GESTURE_HEAD_LEFT: Key l
    SPEAKING --> GESTURE_HEAD_RIGHT: Key r
    SPEAKING --> GESTURE_HAND_RAISE: Key h

    GESTURE_BLINK --> IDLE: Auto-return if from Key 1
    GESTURE_BLINK --> SPEAKING: Auto-return if from Key 2
    GESTURE_HEAD_LEFT --> IDLE: Auto-return
    GESTURE_HEAD_RIGHT --> IDLE: Auto-return
    GESTURE_HAND_RAISE --> IDLE: Auto-return
```

- **Input Backends:** GUI buttons/hotkeys (enqueued thread-safely via `_key_queue`), terminal `cbreak` (`TerminalHotkeyListener`), and raw `/dev/input/event*` (`EvdevHotkeyListener`).
- **E-Stop (`q` / `x` / `ESC` / `UsbRelayEStopListener`):** [EStopController](./layer3_control/estop.py) halts capture, terminates `ffmpeg`, closes `/dev/video10`, and unlinks SHM/sockets within `< 100 ms`.

---

## 5. Recording, Dataset Packaging & Countermeasures (Layer 6 & Phase 9)

- **Schema & Event Server (`schema/events.schema.json`, `logger/`):** All L1–L6 events stream over an `AF_UNIX` socket to `EventServer` and append to `sessions/<id>/events.jsonl`.
- **Two-Machine Alignment (`layer6_recording/`):** [record_local.sh](./layer6_recording/record_local.sh) and [record_remote.sh](./layer6_recording/record_remote.sh) capture local and observer MKVs; [align_recordings.py](./layer6_recording/align_recordings.py) computes sub-frame lag (`< 33.3 ms` at 30 fps) into `recording_alignment.json`.
- **Dataset Packaging (`build_dataset.py`):** Generates `meta.json`, `labels.json`, `labels.mkv` (green `#00FF00` real / red `#FF0000` generated redundancy frames), `events.jsonl`, `recording_alignment.json`, and `perfetto_trace.json`.
- **Blind Countermeasures (`analysis/`):** [prnu.py](./analysis/detectors/prnu.py), [av_sync_step.py](./analysis/detectors/av_sync_step.py), and [score_checker.py](./analysis/score_checker.py) evaluate switch-localization accuracy and F1 against ground truth.

---

## 6. Build, Setup & Usage

### Build C++ Compositor & Kernel Module
```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
make -C layer1_vcam/mirrorcam_kmod
```

### Download Wav2Lip & S3FD Checkpoints
```bash
.venv/bin/python scripts/fetch_models.py
```

### Load Virtual Camera (`mirrorcam.ko`) & Virtual Mic
```bash
# Variant A (fresh virtual camera)
sudo insmod layer1_vcam/mirrorcam_kmod/mirrorcam.ko video_nr=10

# Or Variant B (copy built-in /dev/video0 descriptors)
.venv/bin/python layer1_vcam/tools/capture_builtin_descriptors.py --device /dev/video0
# Pass the printed modprobe_args to insmod:
sudo insmod layer1_vcam/mirrorcam_kmod/mirrorcam.ko video_nr=10 descriptor_set=1 card_name="..." driver_name="..." bus_info="..." serial_str="..."

# Virtual microphone
bash layer1_vcam/audio/setup_virtual_mic.sh A
```

### Launch Desktop GUI
```bash
.venv/bin/python scripts/gui.py
```
1. **1. Record Gesture Clips:** Record `Idle`, `Speaking`, `Blink`, `Head Left`, `Head Right`, `Hand Raise` (`▶` replay, `✕` delete & re-record).
2. **2. Calibration & Setup:** Click **Capture Baseline (10s) + FFT** and **Setup Virtual Mic (PulseAudio)**.
3. **Stream to Calls:** Check **Stream to VCam** (`/dev/video10`), click **Start Session**, and select the virtual camera/mic in **Zoom / Google Meet / Teams**.
4. **Live Controls:** `1` (Real Camera), `2` (Generated Feed), `b`/`l`/`r`/`h` (one-shot gestures), `q` (E-Stop).

### CLI Tools, Audit & Packaging
```bash
# Single session
PYTHONPATH=. .venv/bin/python scripts/run_session.py --camera /dev/video0 --duration 10 --switch-at 5

# 10-session dataset matrix
.venv/bin/python scripts/run_batch_sessions.py --live --camera /dev/video0 --duration 300

# Log commercial baseline check
.venv/bin/python scripts/log_baseline.py --platform meet --descriptor variant_a_fresh --passed

# End-to-end audit & lab bundle
PYTHONPATH=. .venv/bin/python scripts/audit_pipeline.py
bash scripts/package_lab_bundle.sh

# Debian package (.deb)
bash scripts/build_deb.sh
sudo apt install ./dist/mirrorglass_0.1.0_amd64.deb
```

### Tests
```bash
.venv/bin/pytest -q
ctest --test-dir build --output-on-failure
```
