"""One-command MIRRORGLASS session runner & video recorder.

Runs all layers in a single process (no multiple terminals needed):
- Starts EventServer writing sessions/<session_id>/events.jsonl
- Captures live webcam frames from --camera (e.g. /dev/video0) via ffmpeg
- Runs Layer 2 PlaybackEngine, Layer 3 FSM + Speech Gate, Layer 4 LipSync + AudioDelay,
  Perfetto/GPU telemetry, and /dev/shm/mirrorcam_frames SPSC ring buffer
- Records composited output to sessions/<session_id>/session_recording.mkv
- Packages labels.json, labels.mkv, meta.json, recording_alignment.json, perfetto_trace.json
"""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np

from common.paths import get_data_dir, get_runtime_dir, sanitize_session_id
from common.shm_ring import DEFAULT_SHM_PATH, ShmRingBuffer
from layer2_player.player import PlaybackEngine
from layer3_control.estop import EStopController
from layer3_control.fsm import ControllerFSM
from layer3_control.hotkey_evdev import EvdevHotkeyListener
from layer3_control.hotkeys import HotkeyRouter, TerminalHotkeyListener
from layer3_control.mic_gate import HybridSpeechGate, query_os_mic_unmuted
from layer4_lipsync.audio_delay import AudioDelayLine
from layer4_lipsync.lipsync_engine import LipSyncEngine
from layer6_recording.build_dataset import package_session
from logger.client import EventClient
from logger.event_server import EventServer
from profiling.perfetto_trace import PerfettoTracer

ROOT = Path(__file__).resolve().parent.parent


def open_camera_reader(device: str, width: int, height: int, fps: int) -> subprocess.Popen[bytes]:
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-f",
        "v4l2",
        "-framerate",
        str(fps),
        "-video_size",
        f"{width}x{height}",
        "-i",
        device,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def open_video_writer(out_mkv: Path, width: int, height: int, fps: int) -> subprocess.Popen[bytes]:
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        str(out_mkv),
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def run_session(
    session_id: str,
    camera: str = "/dev/video0",
    duration_s: float = 10.0,
    switch_at_s: Optional[float] = None,
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
    profile_mode: str = "matched",
    synthetic: bool = False,
    evdev_device: Optional[str] = None,
) -> Path:
    session_id = sanitize_session_id(session_id)
    data_dir = get_data_dir(ROOT)
    sdir = data_dir / "sessions" / session_id
    sdir.mkdir(parents=True, exist_ok=True)
    sock_path = get_runtime_dir() / f"mirrorglass_{session_id}.sock"
    events_path = sdir / "events.jsonl"
    out_mkv = sdir / "session_recording.mkv"

    srv = EventServer(sock_path=sock_path, output_path=events_path)
    srv.start()
    srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_thread.start()

    stop_requested = False

    def _sig_handler(_signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    l2_client = EventClient(layer="L2", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
    l3_client = EventClient(layer="L3", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
    l4_client = EventClient(layer="L4", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
    l5_client = EventClient(layer="L5", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
    l6_client = EventClient(layer="L6", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)

    clips_dir = (data_dir / "clips") if (data_dir / "clips").exists() else (ROOT / "clips")
    player = PlaybackEngine(clips_dir=clips_dir, profile_mode=profile_mode, event_client=l2_client, fps=float(fps), synthetic_shape=(height, width, 3))
    player.load_corpus()
    fsm = ControllerFSM(initial_state="IDLE", events=l3_client)
    estop = EStopController(fsm=fsm, on_halt=lambda: _sig_handler(0, None), events=l3_client)
    router = HotkeyRouter(fsm=fsm, player=player, estop=estop, events=l3_client)
    term_keys = TerminalHotkeyListener(on_key=lambda k: router.handle_key(k))
    evdev_listener: Optional[EvdevHotkeyListener] = None
    if evdev_device:
        evdev_listener = EvdevHotkeyListener(evdev_device, on_key=lambda k: router.handle_key(k), events=l3_client)
        threading.Thread(target=evdev_listener.run_loop, daemon=True).start()
    else:
        term_keys.start()

    speech_gate = HybridSpeechGate(events=l3_client)
    lipsync = LipSyncEngine(events=l4_client)
    audio_delay = AudioDelayLine(events=l4_client)
    audio_delay.configure_for_session(measured_video_latency_ms=65.0, target_av_offset_ms=0.0)
    tracer = PerfettoTracer(events=l4_client)

    cam_proc: Optional[subprocess.Popen[bytes]] = None
    if not synthetic:
        cam_proc = open_camera_reader(camera, width, height, fps)
        time.sleep(0.3)
        if cam_proc.poll() is not None:
            err = cam_proc.stderr.read().decode("utf-8", errors="replace") if cam_proc.stderr else ""
            srv.stop()
            raise RuntimeError(f"Failed to open camera {camera}: {err.strip()}")

    writer_proc = open_video_writer(out_mkv, width, height, fps)
    frame_bytes = width * height * 3
    total_frames = max(1, int(round(duration_s * fps)))
    switch_frame = int(round((duration_s / 2.0 if switch_at_s is None else switch_at_s) * fps))

    l6_client.emit("session_start", {"camera": camera, "synthetic": synthetic, "duration_s": duration_s})
    print(f"[MIRRORGLASS] Recording {duration_s:.1f}s ({total_frames} frames) -> {out_mkv}")
    print(f"[MIRRORGLASS] Source: {'synthetic' if synthetic else camera} | Auto-switch at frame {switch_frame}")
    print("[MIRRORGLASS] Hotkeys: [1]=real  [2]=generated  [b]=blink  [l/r]=head  [h]=hand  [q]=E-Stop")

    last_real_frame: Optional[np.ndarray] = None
    switched = False

    try:
        with ShmRingBuffer(DEFAULT_SHM_PATH, create=True, capacity=8, width=width, height=height) as ring:
            for idx in range(total_frames):
                if stop_requested:
                    break
                t0_ns = time.monotonic_ns()
                pts_ns = int((idx / fps) * 1e9)

                # Read live camera frame (or synthesize if --synthetic)
                if synthetic:
                    real_frame = np.full((height, width, 3), 40 + (idx % 60), dtype=np.uint8)
                else:
                    assert cam_proc is not None and cam_proc.stdout is not None
                    raw = cam_proc.stdout.read(frame_bytes)
                    if len(raw) < frame_bytes:
                        print("[MIRRORGLASS] Camera stream ended early.", file=sys.stderr)
                        break
                    real_frame = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))

                # Seed Layer 2 IDLE clip from first live frame if no clips/ MP4s exist
                if idx == 0 and not player._clips:
                    player.register_clip("IDLE", "live_seed_idle", [real_frame.copy() for _ in range(15)])
                    player.register_clip("SPEAK_NEUTRAL", "live_seed_speak", [real_frame.copy() for _ in range(15)])
                last_real_frame = real_frame

                if router.state.manual_override:
                    use_generated = router.state.use_generated
                else:
                    use_generated = idx >= switch_frame
                    if use_generated and not switched:
                        switched = True
                        fsm.transition("SPEAKING", trigger="auto_switch")
                        player.transition_to("SPEAK_NEUTRAL", crossfade_ms=150)
                        l5_client.emit("source_switch", {"from": "real", "to": "generated", "frame_idx": idx})

                if use_generated:
                    gen_base = player.get_frame(pts_ns)
                    os_unmuted = query_os_mic_unmuted() if idx % 15 == 0 else True
                    speaking = speech_gate.update(vad_active=True, os_unmuted=os_unmuted)
                    fake_audio = np.sin(np.linspace(0, 8 * np.pi, 3200, dtype=np.float32)) * 0.2
                    out_bgr = lipsync.process_frame(gen_base, fake_audio, resolved_speaking=speaking).frame
                    source_label = "generated"
                    source_tag = 1
                else:
                    out_bgr = real_frame
                    source_label = "real"
                    source_tag = 0

                # Push BGRA to /dev/shm/mirrorcam_frames
                bgra = np.empty((height, width, 4), dtype=np.uint8)
                bgra[:, :, :3] = out_bgr
                bgra[:, :, 3] = 255
                ring.push_frame(bgra.tobytes(), width, height, width * 4, pts_ns, source=source_tag)

                # Write BGR to session_recording.mkv
                assert writer_proc.stdin is not None
                writer_proc.stdin.write(out_bgr.tobytes())

                l5_client.emit(
                    "output_frame",
                    {
                        "frame_idx": idx,
                        "pts_ns": pts_ns,
                        "source": source_label,
                        "state": fsm.state,
                        "write_seq": ring.write_seq,
                    },
                )

                if idx % 15 == 0:
                    tracer.record_gpu_sample()
                tracer.record_span("frame_pipeline", "L2_L5", t0_ns, time.monotonic_ns())

                if (idx + 1) % fps == 0:
                    print(f"  recorded {(idx + 1) // fps}/{int(duration_s)}s (source={source_label})")

    finally:
        term_keys.stop()
        if evdev_listener is not None:
            evdev_listener.stop()
        if cam_proc is not None:
            for stream in (cam_proc.stdout, cam_proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            cam_proc.terminate()
            try:
                cam_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                cam_proc.kill()
                cam_proc.wait(timeout=2)
        if writer_proc.stdin is not None:
            writer_proc.stdin.close()
        writer_proc.wait(timeout=10)
        l6_client.emit("session_end", {"recorded_frames": srv.accepted_count})
        for c in (l2_client, l3_client, l4_client, l5_client, l6_client):
            c.close()
        time.sleep(0.1)
        srv.stop()
        srv_thread.join(timeout=1.0)
        ShmRingBuffer.unlink(DEFAULT_SHM_PATH)
        if sock_path.exists():
            sock_path.unlink(missing_ok=True)

    tracer.export(sdir / "perfetto_trace.json")
    package_session(sdir, session_id=session_id, scenario="live_mixed_switch", profile_mode=profile_mode, render_mkv=True)
    print(f"\n[MIRRORGLASS] Done! Outputs in {sdir}:")
    print(f"  - Video:   {out_mkv}")
    print(f"  - Labels:  {sdir / 'labels.mkv'} & {sdir / 'labels.json'}")
    print(f"  - Events:  {events_path}")
    print(f"  - Trace:   {sdir / 'perfetto_trace.json'}")
    return sdir


def main() -> int:
    parser = argparse.ArgumentParser(description="One-command MIRRORGLASS live test & video recorder")
    parser.add_argument("--session-id", default=time.strftime("session_%Y%m%d_%H%M%S"))
    parser.add_argument("--camera", default="/dev/video0")
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument("--switch-at", type=float, default=None, help="Seconds before switching real -> generated")
    parser.add_argument("--profile", choices=["plain", "matched"], default="matched")
    parser.add_argument("--synthetic", action="store_true", help="Use synthetic frames instead of physical camera")
    parser.add_argument("--evdev", default=None, help="Optional /dev/input/event* path for raw evdev hotkeys")
    args = parser.parse_args()

    run_session(
        session_id=args.session_id,
        camera=args.camera,
        duration_s=args.duration,
        switch_at_s=args.switch_at,
        profile_mode=args.profile,
        synthetic=args.synthetic,
        evdev_device=args.evdev,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

