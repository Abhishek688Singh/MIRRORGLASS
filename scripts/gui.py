"""MIRRORGLASS Desktop GUI.
Provides a live control & preview interface for the MIRRORGLASS pipeline:
- Live camera capture (/dev/video0) or synthetic test source
- Real-time switching between Real Camera and Generated (Layer 2 + Layer 4 LipSync)
- Gesture triggers (Blink, Head Left/Right, Hand Raise) & E-Stop
- Optional live output to a V4L2 virtual camera (/dev/video10) for Zoom/Meet/Teams
- Optional session recording to sessions/<session_id>/session_recording.mkv
"""

from __future__ import annotations

import glob
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Optional

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.paths import get_data_dir, get_runtime_dir, sanitize_session_id, validate_video_config
from common.shm_ring import DEFAULT_SHM_PATH, ShmRingBuffer
from layer1_vcam.mirrorcam_kmod.shm_to_mirrorcam import bgra_to_yuyv
from layer2_player.player import PlaybackEngine
from layer3_control.estop import EStopController
from layer3_control.fsm import ControllerFSM
from layer3_control.hotkeys import HotkeyRouter
from layer3_control.mic_gate import HybridSpeechGate, WebRtcVadGate, query_os_mic_unmuted
from layer4_lipsync.audio_delay import AudioDelayLine
from layer4_lipsync.lipsync_engine import LipSyncEngine
from logger.client import EventClient
from logger.event_server import EventServer
from scripts.run_session import open_camera_reader, open_video_writer


def open_v4l2_writer(device: str, width: int, height: int, fps: int) -> subprocess.Popen[bytes]:
    """Stream composited BGR24 frames into a V4L2 virtual camera (e.g. /dev/video10)."""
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
        "-pix_fmt",
        "yuv420p",
        "-f",
        "v4l2",
        device,
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def bgr_to_ppm_bytes(bgr: np.ndarray, preview_w: int = 640, preview_h: int = 360) -> bytes:
    """Downsample BGR24 numpy array and encode as PPM (P6) bytes for tk.PhotoImage."""
    h, w, _ = bgr.shape
    step_y = max(1, h // preview_h)
    step_x = max(1, w // preview_w)
    small_rgb = bgr[::step_y, ::step_x, ::-1]
    sh, sw, _ = small_rgb.shape
    header = f"P6\n{sw} {sh}\n255\n".encode("ascii")
    return header + np.ascontiguousarray(small_rgb).tobytes()


def list_video_devices() -> list[str]:
    return sorted(glob.glob("/dev/video*"))


GESTURE_CLIPS: list[tuple[str, str]] = [
    ("IDLE", "Idle"),
    ("SPEAK_NEUTRAL", "Speaking"),
    ("BLINK", "Blink"),
    ("HEAD_LEFT", "Head Left"),
    ("HEAD_RIGHT", "Head Right"),
    ("HAND_RAISE", "Hand Raise"),
]


def clip_path_for_state(clips_dir: Path, state: str) -> Path:
    """Return canonical MP4 path expected by PlaybackEngine.load_corpus()."""
    return clips_dir / f"{state.lower()}_01.mp4"


def _read_stderr(proc: subprocess.Popen[bytes]) -> str:
    if proc.stderr is None:
        return ""
    try:
        return proc.stderr.read().decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def _terminate_proc(proc: Optional[subprocess.Popen[bytes]]) -> None:
    if proc is None:
        return
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except Exception:
        pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()


class LiveMicAudio:
    """Non-blocking 16 kHz mono mic reader via parec, with time-varying fallback."""

    def __init__(self, samples_per_frame: int = 533) -> None:
        self.samples_per_frame = samples_per_frame
        self._chunk = np.zeros(samples_per_frame, dtype=np.float32)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._out_proc: Optional[subprocess.Popen[bytes]] = None
        self._thread: Optional[threading.Thread] = None
        self._vad = WebRtcVadGate()
        self._delay_line: Optional[AudioDelayLine] = None

    def start(self, delay_line: Optional[AudioDelayLine] = None) -> None:
        import shutil

        self._delay_line = delay_line
        if shutil.which("parec") is None:
            return
        try:
            self._proc = subprocess.Popen(
                ["parec", "--format=float32le", "--rate=16000", "--channels=1"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            if shutil.which("pacat") is not None and delay_line is not None:
                self._out_proc = subprocess.Popen(
                    ["pacat", "--device=mirrorcam_sink", "--format=float32le", "--rate=16000", "--channels=1"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            self._thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._thread.start()
        except Exception:
            self._proc = None

    def _reader_loop(self) -> None:
        nbytes = self.samples_per_frame * 4
        assert self._proc is not None and self._proc.stdout is not None
        while not self._stop.is_set():
            raw = self._proc.stdout.read(nbytes)
            if len(raw) < nbytes:
                break
            arr = np.frombuffer(raw, dtype=np.float32).copy()
            if self._delay_line is not None:
                delayed = self._delay_line.push_and_pop(arr)
                if self._out_proc is not None and self._out_proc.stdin is not None and self._out_proc.poll() is None:
                    try:
                        self._out_proc.stdin.write(delayed.tobytes())
                    except (BrokenPipeError, OSError):
                        self._out_proc = None
            with self._lock:
                self._chunk = arr

    def get_chunk(self, frame_idx: int) -> tuple[np.ndarray, bool]:
        if self._proc is not None and self._proc.poll() is None:
            with self._lock:
                chunk = self._chunk.copy()
            return chunk, self._vad.is_speech(chunk)
        # Fallback: natural syllable-cadence envelope (not a static constant)
        t = frame_idx / 30.0
        amp = 0.25 * max(0.0, float(np.sin(2.0 * np.pi * 2.2 * t) * np.sin(2.0 * np.pi * 0.45 * t)))
        chunk = np.sin(np.linspace(0, 8 * np.pi, self.samples_per_frame, dtype=np.float32)) * amp
        return chunk, amp > 0.02

    def stop(self) -> None:
        self._stop.set()
        _terminate_proc(self._proc)
        _terminate_proc(self._out_proc)


class MirrorGlassGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("MIRRORGLASS — Virtual Camera & Pipeline Controller")
        self.root.geometry("1220x720")
        self.root.configure(bg="#14161a")

        self._running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self._clip_recording_state: Optional[str] = None
        self._clip_stop_event = threading.Event()
        self._clip_thread: Optional[threading.Thread] = None
        self._replay_stop_event = threading.Event()
        self._replay_thread: Optional[threading.Thread] = None
        self._clip_widgets: dict[str, tuple[tk.Label, tk.Button, tk.Button, tk.Button]] = {}

        self._preview_queue: queue.Queue[tuple[bytes, str, str, int]] = queue.Queue(maxsize=2)
        self._log_queue: queue.Queue[str] = queue.Queue()
        self._key_queue: queue.Queue[str] = queue.Queue()
        self._photo: Optional[tk.PhotoImage] = None

        self._build_ui()
        self._refresh_clip_buttons()
        self._bind_keys()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_queues()

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background="#14161a")
        style.configure("TLabel", background="#14161a", foreground="#e6e9ef")
        style.configure("Header.TLabel", background="#14161a", foreground="#ffffff", font=("Sans", 13, "bold"))
        style.configure("TCheckbutton", background="#14161a", foreground="#e6e9ef")

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        # Top config bar
        cfg = ttk.Frame(main)
        cfg.pack(fill=tk.X, pady=(0, 10))

        devices = list_video_devices() or ["/dev/video0"]
        self.var_camera = tk.StringVar(value="/dev/video0" if "/dev/video0" in devices else devices[0])
        self.var_vcam = tk.StringVar(value="/dev/video10")
        self.var_session = tk.StringVar(value=f"gui_{int(time.time())}")
        self.var_synthetic = tk.BooleanVar(value=False)
        self.var_stream_vcam = tk.BooleanVar(value=Path("/dev/video10").exists())
        self.var_record = tk.BooleanVar(value=True)

        ttk.Label(cfg, text="Input Camera:").grid(row=0, column=0, sticky=tk.W, padx=(0, 4))
        self.cb_cam = ttk.Combobox(cfg, textvariable=self.var_camera, values=devices, width=13)
        self.cb_cam.grid(row=0, column=1, padx=(0, 4))

        tk.Button(
            cfg, text="↻", bg="#374151", fg="#ffffff", command=self._refresh_devices,
            relief=tk.FLAT, padx=6, pady=2,
        ).grid(row=0, column=2, padx=(0, 10))

        ttk.Checkbutton(cfg, text="Synthetic", variable=self.var_synthetic).grid(row=0, column=3, padx=(0, 10))

        ttk.Label(cfg, text="Zoom VCam:").grid(row=0, column=4, sticky=tk.W, padx=(0, 4))
        ttk.Entry(cfg, textvariable=self.var_vcam, width=13).grid(row=0, column=5, padx=(0, 6))
        ttk.Checkbutton(cfg, text="Stream to VCam", variable=self.var_stream_vcam).grid(row=0, column=6, padx=(0, 10))

        ttk.Checkbutton(cfg, text="Record MKV", variable=self.var_record).grid(row=0, column=7, padx=(0, 10))

        self.btn_start = tk.Button(
            cfg, text="Start Session", bg="#22c55e", fg="#000000", font=("Sans", 10, "bold"),
            command=self.start_session, padx=12, pady=4, relief=tk.FLAT,
        )
        self.btn_start.grid(row=0, column=8, padx=(0, 6))

        self.btn_stop = tk.Button(
            cfg, text="Stop", bg="#ef4444", fg="#ffffff", font=("Sans", 10, "bold"),
            command=self.stop_session, padx=12, pady=4, relief=tk.FLAT, state=tk.DISABLED,
        )
        self.btn_stop.grid(row=0, column=9)

        # Middle: Gesture Clip Recorder + Preview + Live Controls
        mid = ttk.Frame(main)
        mid.pack(fill=tk.BOTH, expand=True)

        clips_panel = ttk.Frame(mid, width=290)
        clips_panel.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        clips_panel.pack_propagate(False)

        ttk.Label(clips_panel, text="1. Record Gesture Clips", style="Header.TLabel").pack(anchor=tk.W, pady=(0, 4))
        tk.Label(
            clips_panel,
            text="Record each gesture below before\nstarting a session. Tap to Start/Stop,\n▶ to Replay, ✕ to Delete & re-record.",
            bg="#1f232b", fg="#cbd5e1", justify=tk.LEFT, anchor=tk.W, padx=8, pady=6, font=("Sans", 9),
        ).pack(fill=tk.X, pady=(0, 8))

        for state, label in GESTURE_CLIPS:
            row = ttk.Frame(clips_panel)
            row.pack(fill=tk.X, pady=3)
            dot = tk.Label(row, text="○", bg="#14161a", fg="#6b7280", font=("Sans", 11, "bold"), width=2)
            dot.pack(side=tk.LEFT)
            btn_rec = tk.Button(
                row, text=f"● {label}", bg="#1d4ed8", fg="#ffffff", font=("Sans", 9, "bold"),
                command=lambda s=state: self._toggle_clip_record(s), pady=5, relief=tk.FLAT, anchor=tk.W, padx=8,
            )
            btn_rec.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 4))
            btn_play = tk.Button(
                row, text="▶", bg="#374151", fg="#ffffff", font=("Sans", 9, "bold"),
                command=lambda s=state: self._replay_clip(s), width=3, pady=5, relief=tk.FLAT,
            )
            btn_play.pack(side=tk.LEFT, padx=(0, 3))
            btn_del = tk.Button(
                row, text="✕", bg="#7f1d1d", fg="#ffffff", font=("Sans", 9, "bold"),
                command=lambda s=state: self._delete_clip(s), width=3, pady=5, relief=tk.FLAT,
            )
            btn_del.pack(side=tk.LEFT)
            self._clip_widgets[state] = (dot, btn_rec, btn_play, btn_del)

        ttk.Label(clips_panel, text="2. Calibration & Setup", style="Header.TLabel").pack(anchor=tk.W, pady=(16, 4))
        self.btn_baseline = tk.Button(
            clips_panel, text="Capture Baseline (10s) + FFT", bg="#0f766e", fg="#ffffff",
            font=("Sans", 9, "bold"), command=self._capture_baseline_async, pady=6, relief=tk.FLAT, anchor=tk.W, padx=8,
        )
        self.btn_baseline.pack(fill=tk.X, pady=3)
        tk.Button(
            clips_panel, text="Setup Virtual Mic (PulseAudio)", bg="#374151", fg="#ffffff",
            font=("Sans", 9, "bold"), command=self._setup_virtual_mic, pady=6, relief=tk.FLAT, anchor=tk.W, padx=8,
        ).pack(fill=tk.X, pady=3)

        left = ttk.Frame(mid)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.lbl_status = tk.Label(
            left, text="IDLE — Press Start Session", bg="#1f232b", fg="#9ca3af",
            font=("Monospace", 11, "bold"), anchor=tk.W, padx=10, pady=6,
        )
        self.lbl_status.pack(fill=tk.X, pady=(0, 6))

        self.canvas = tk.Label(left, bg="#0b0d10", text="No Video Feed", fg="#6b7280")
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Right control panel
        right = ttk.Frame(mid, width=250)
        right.pack(side=tk.RIGHT, fill=tk.Y, padx=(12, 0))
        right.pack_propagate(False)

        ttk.Label(right, text="Source Control", style="Header.TLabel").pack(anchor=tk.W, pady=(0, 6))
        self._make_btn(right, "1  Real Camera [1]", "#2563eb", lambda: self._send_key("1"))
        self._make_btn(right, "2  Generated Feed [2]", "#9333ea", lambda: self._send_key("2"))

        ttk.Label(right, text="Gestures", style="Header.TLabel").pack(anchor=tk.W, pady=(14, 6))
        self._make_btn(right, "Blink [b]", "#374151", lambda: self._send_key("b"))
        self._make_btn(right, "Head Left [l]", "#374151", lambda: self._send_key("l"))
        self._make_btn(right, "Head Right [r]", "#374151", lambda: self._send_key("r"))
        self._make_btn(right, "Hand Raise [h]", "#374151", lambda: self._send_key("h"))

        ttk.Label(right, text="Safety", style="Header.TLabel").pack(anchor=tk.W, pady=(14, 6))
        self._make_btn(right, "E-STOP [q]", "#dc2626", lambda: self._send_key("q"))

        ttk.Label(right, text="Zoom Integration", style="Header.TLabel").pack(anchor=tk.W, pady=(16, 4))
        zoom_info = (
            "1. Load v4l2loopback or mirrorcam.ko\n"
            "   on /dev/video10\n"
            "2. Enable 'Stream to VCam'\n"
            "3. In Zoom -> Video Settings,\n"
            "   select 'MirrorCam-Scaffold'\n"
            "   (or MirrorCam) as Camera."
        )
        tk.Label(
            right, text=zoom_info, bg="#1f232b", fg="#cbd5e1",
            justify=tk.LEFT, anchor=tk.W, padx=8, pady=8, font=("Sans", 9),
        ).pack(fill=tk.X)

        # Bottom event log
        self.txt_log = tk.Text(main, height=6, bg="#0b0d10", fg="#a7f3d0", font=("Monospace", 9), state=tk.DISABLED)
        self.txt_log.pack(fill=tk.X, pady=(10, 0))

    def _make_btn(self, parent: tk.Widget, text: str, bg: str, cmd: object) -> tk.Button:
        b = tk.Button(
            parent, text=text, bg=bg, fg="#ffffff", font=("Sans", 10, "bold"),
            command=cmd, pady=6, relief=tk.FLAT, anchor=tk.W, padx=10,
        )
        b.pack(fill=tk.X, pady=3)
        return b

    def _bind_keys(self) -> None:
        for k in ("1", "2", "b", "l", "r", "h", "q"):
            self.root.bind(k, lambda _e, key=k: self._send_key(key))

    def _refresh_devices(self) -> None:
        devices = list_video_devices() or ["/dev/video0"]
        self.cb_cam["values"] = devices
        self._log(f"Detected video devices: {', '.join(devices)}")

    def _send_key(self, key: str) -> None:
        if not self._running:
            return
        self._key_queue.put(key)

    def _log(self, msg: str) -> None:
        self._log_queue.put(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def _on_close(self) -> None:
        self._clip_stop_event.set()
        self._replay_stop_event.set()
        if self._running:
            self._stop_event.set()
            if self._worker_thread is not None:
                self._worker_thread.join(timeout=3.0)
        if self._clip_thread is not None:
            self._clip_thread.join(timeout=2.0)
        if self._replay_thread is not None:
            self._replay_thread.join(timeout=1.0)
        self.root.destroy()

    def _clips_dir(self) -> Path:
        d = get_data_dir(ROOT) / "clips"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _refresh_clip_buttons(self) -> None:
        cdir = self._clips_dir()
        label_map = dict(GESTURE_CLIPS)
        for state, (dot, btn_rec, btn_play, btn_del) in self._clip_widgets.items():
            exists = clip_path_for_state(cdir, state).exists()
            is_rec = self._clip_recording_state == state
            dot.config(text="✓" if exists else "○", fg="#4ade80" if exists else "#6b7280")
            if is_rec:
                btn_rec.config(text=f"■ Stop {label_map[state]}", bg="#dc2626")
            else:
                btn_rec.config(text=f"● {label_map[state]}", bg="#1d4ed8")
            btn_play.config(state=tk.NORMAL if (exists and not is_rec) else tk.DISABLED)
            btn_del.config(state=tk.NORMAL if (exists and not is_rec) else tk.DISABLED)

    def _toggle_clip_record(self, state: str) -> None:
        if self._running:
            messagebox.showinfo("Session Active", "Stop the live session before recording gesture clips.")
            return
        if self._clip_recording_state == state:
            self._clip_stop_event.set()
            return
        if self._clip_recording_state is not None:
            messagebox.showinfo("Recording Active", f"Stop recording {self._clip_recording_state} first.")
            return

        self._replay_stop_event.set()
        camera = self.var_camera.get().strip()
        synthetic = self.var_synthetic.get()
        try:
            validate_video_config(camera, "", synthetic, stream_vcam=False)
        except Exception as exc:
            messagebox.showerror("Invalid Configuration", str(exc))
            return

        self._clip_recording_state = state
        self._clip_stop_event.clear()
        self._refresh_clip_buttons()
        self._clip_thread = threading.Thread(
            target=self._record_clip_worker,
            args=(state, camera, synthetic),
            daemon=True,
        )
        self._clip_thread.start()

    def _record_clip_worker(self, state: str, camera: str, synthetic: bool) -> None:
        width, height, fps = 1280, 720, 30
        out_path = clip_path_for_state(self._clips_dir(), state)
        tmp_path = out_path.with_suffix(".tmp.mp4")
        cam_proc: Optional[subprocess.Popen[bytes]] = None
        writer_proc: Optional[subprocess.Popen[bytes]] = None
        try:
            if not synthetic:
                cam_proc = open_camera_reader(camera, width, height, fps)
                time.sleep(0.3)
                if cam_proc.poll() is not None:
                    raise RuntimeError(f"Failed to open camera {camera}: {_read_stderr(cam_proc)}")

            writer_proc = subprocess.Popen(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-f", "rawvideo", "-pix_fmt", "bgr24",
                    "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
                    "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p", str(tmp_path),
                ],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            self._log(f"Recording clip {state} -> {out_path.name} (tap Stop when done)")
            frame_bytes = width * height * 3
            idx = 0
            next_t = time.monotonic()
            while not self._clip_stop_event.is_set():
                if synthetic:
                    frame = np.full((height, width, 3), 50 + (idx % 80), dtype=np.uint8)
                    next_t += 1.0 / fps
                    delay = next_t - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                else:
                    assert cam_proc is not None and cam_proc.stdout is not None
                    raw = cam_proc.stdout.read(frame_bytes)
                    if len(raw) < frame_bytes:
                        break
                    frame = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))

                if writer_proc.stdin is not None:
                    writer_proc.stdin.write(frame.tobytes())
                if idx % 2 == 0 and not self._preview_queue.full():
                    self._preview_queue.put_nowait((bgr_to_ppm_bytes(frame), f"REC:{state}", "CLIP_REC", idx))
                idx += 1

            if writer_proc.stdin is not None:
                writer_proc.stdin.close()
            writer_proc.wait(timeout=10)
            if tmp_path.exists() and tmp_path.stat().st_size > 0:
                tmp_path.replace(out_path)
                self._log(f"Saved {out_path.name} ({idx} frames)")
        except Exception as exc:
            self._log(f"Clip record error ({state}): {exc}")
            tmp_path.unlink(missing_ok=True)
            self.root.after(0, lambda msg=str(exc): messagebox.showerror("Clip Record Error", msg))
        finally:
            _terminate_proc(cam_proc)
            _terminate_proc(writer_proc)
            self._clip_recording_state = None
            self.root.after(0, self._refresh_clip_buttons)

    def _replay_clip(self, state: str) -> None:
        if self._running or self._clip_recording_state is not None:
            messagebox.showinfo("Busy", "Stop active recording/session before replaying.")
            return
        path = clip_path_for_state(self._clips_dir(), state)
        if not path.exists():
            return
        self._replay_stop_event.set()
        if self._replay_thread is not None:
            self._replay_thread.join(timeout=1.0)
        self._replay_stop_event.clear()
        self._replay_thread = threading.Thread(target=self._replay_worker, args=(state, path), daemon=True)
        self._replay_thread.start()

    def _replay_worker(self, state: str, path: Path) -> None:
        try:
            import av  # type: ignore

            self._log(f"Replaying {path.name}...")
            with av.open(str(path)) as container:
                for idx, frame in enumerate(container.decode(video=0)):
                    if self._replay_stop_event.is_set():
                        break
                    bgr = frame.to_ndarray(format="bgr24")
                    if not self._preview_queue.full():
                        self._preview_queue.put_nowait((bgr_to_ppm_bytes(bgr), f"REPLAY:{state}", "CLIP_REPLAY", idx))
                    time.sleep(1.0 / 30.0)
            self._log(f"Replay finished: {path.name}")
        except Exception as exc:
            self._log(f"Replay error ({state}): {exc}")

    def _delete_clip(self, state: str) -> None:
        path = clip_path_for_state(self._clips_dir(), state)
        if path.exists():
            path.unlink()
            self._log(f"Deleted {path.name} — ready to re-record.")
        self._refresh_clip_buttons()

    def _capture_baseline_async(self) -> None:
        if self._running or self._clip_recording_state is not None:
            messagebox.showinfo("Busy", "Stop active recording/session before capturing baseline.")
            return
        camera = self.var_camera.get().strip()
        if not camera:
            messagebox.showerror("Invalid Camera", "Select an input camera device first.")
            return
        self.btn_baseline.config(state=tk.DISABLED)
        threading.Thread(target=self._capture_baseline_worker, args=(camera,), daemon=True).start()

    def _capture_baseline_worker(self, camera: str) -> None:
        cal_dir = get_data_dir(ROOT) / "calibration"
        cal_dir.mkdir(parents=True, exist_ok=True)
        out_file = cal_dir / "real_cam_baseline.mkv"
        try:
            self._log(f"Capturing 10s calibration baseline from {camera} -> {out_file.name}...")
            res = subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-f", "v4l2", "-framerate", "30", "-video_size", "1280x720",
                    "-i", camera, "-t", "10", "-c:v", "libx264", "-crf", "18",
                    "-pix_fmt", "yuv420p", str(out_file),
                ],
                capture_output=True, text=True, check=False, timeout=25,
            )
            if res.returncode != 0:
                raise RuntimeError(res.stderr.strip() or "ffmpeg baseline capture failed")
            self._log(f"Saved baseline: {out_file}")

            from layer2_player.motion import MotionAugmentor, fit_noise_profile_from_video
            from layer2_player.tools.fft_check import compute_loop_fft_peak_ratio

            prof = fit_noise_profile_from_video(out_file)
            idle_path = clip_path_for_state(self._clips_dir(), "IDLE")
            if idle_path.exists():
                import av  # type: ignore

                with av.open(str(idle_path)) as c:
                    base = [f.to_ndarray(format="bgr24") for _, f in zip(range(90), c.decode(video=0))]
                if base:
                    plain = [MotionAugmentor("plain", seed=1).apply(base[i % len(base)], i / 30.0)[0] for i in range(120)]
                    matched = [MotionAugmentor("matched", profile=prof, seed=2).apply(base[i % len(base)], i / 30.0)[0] for i in range(120)]
                    r_plain = compute_loop_fft_peak_ratio(plain)
                    r_matched = compute_loop_fft_peak_ratio(matched)
                    self._log(f"FFT check: plain_peak={r_plain:.4f} vs matched_peak={r_matched:.4f} (sigma={prof.sigma:.2f})")
        except Exception as exc:
            self._log(f"Baseline error: {exc}")
            self.root.after(0, lambda msg=str(exc): messagebox.showerror("Baseline Error", msg))
        finally:
            self.root.after(0, lambda: self.btn_baseline.config(state=tk.NORMAL))

    def _setup_virtual_mic(self) -> None:
        script = ROOT / "layer1_vcam" / "audio" / "setup_virtual_mic.sh"
        try:
            res = subprocess.run(["bash", str(script), "A"], capture_output=True, text=True, check=False, timeout=10)
            if res.returncode != 0:
                raise RuntimeError(res.stderr.strip() or "setup_virtual_mic.sh failed")
            self._log(res.stdout.strip() or "Virtual mic mirrorcam_sink ready.")
        except Exception as exc:
            self._log(f"Virtual mic setup error: {exc}")
            messagebox.showerror("Virtual Mic Error", str(exc))

    def start_session(self) -> None:
        if self._running:
            return
        if self._clip_recording_state is not None:
            messagebox.showinfo("Recording Active", f"Stop recording {self._clip_recording_state} first.")
            return
        self._replay_stop_event.set()

        camera = self.var_camera.get().strip()
        vcam_device = self.var_vcam.get().strip()
        synthetic = self.var_synthetic.get()
        stream_vcam = self.var_stream_vcam.get()
        record_mkv = self.var_record.get()

        try:
            validate_video_config(camera, vcam_device, synthetic, stream_vcam)
        except Exception as exc:
            messagebox.showerror("Invalid Configuration", str(exc))
            return

        while not self._key_queue.empty():
            self._key_queue.get_nowait()

        self._stop_event.clear()
        self._running = True
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)

        session_id = sanitize_session_id(f"gui_{int(time.time())}")
        self.var_session.set(session_id)
        self._worker_thread = threading.Thread(
            target=self._run_pipeline,
            args=(session_id, camera, vcam_device, synthetic, stream_vcam, record_mkv),
            daemon=True,
        )
        self._worker_thread.start()

    def stop_session(self) -> None:
        self._stop_event.set()
        self._log("Stopping session...")

    def _run_pipeline(
        self,
        session_id: str,
        camera: str,
        vcam_device: str,
        synthetic: bool,
        stream_vcam: bool,
        record_mkv: bool,
    ) -> None:
        width, height, fps = 1280, 720, 30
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

        l2_client = EventClient(layer="L2", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
        l3_client = EventClient(layer="L3", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
        l4_client = EventClient(layer="L4", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
        l5_client = EventClient(layer="L5", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)
        l6_client = EventClient(layer="L6", session_id=session_id, sock_path=sock_path, fallback_jsonl=events_path)

        clips_dir = (data_dir / "clips") if (data_dir / "clips").exists() else (ROOT / "clips")
        player = PlaybackEngine(
            clips_dir=clips_dir,
            profile_mode="matched",
            event_client=l2_client,
            fps=float(fps),
            synthetic_shape=(height, width, 3),
        )
        player.load_corpus()
        fsm = ControllerFSM(initial_state="IDLE", events=l3_client)
        estop = EStopController(fsm=fsm, on_halt=self._stop_event.set, events=l3_client)
        router = HotkeyRouter(fsm=fsm, player=player, estop=estop, events=l3_client)

        speech_gate = HybridSpeechGate(events=l3_client)
        lipsync = LipSyncEngine(events=l4_client)
        audio_delay = AudioDelayLine(events=l4_client)
        audio_delay.configure_for_session(measured_video_latency_ms=65.0, target_av_offset_ms=0.0)

        cam_proc: Optional[subprocess.Popen[bytes]] = None
        writer_proc: Optional[subprocess.Popen[bytes]] = None
        vcam_proc: Optional[subprocess.Popen[bytes]] = None
        vcam_fd: Optional[int] = None
        mic_audio = LiveMicAudio()
        mic_audio.start(delay_line=audio_delay)

        try:
            if not synthetic:
                cam_proc = open_camera_reader(camera, width, height, fps)
                time.sleep(0.3)
                if cam_proc.poll() is not None:
                    raise RuntimeError(f"Failed to open camera {camera}: {_read_stderr(cam_proc)}")

            if record_mkv:
                writer_proc = open_video_writer(out_mkv, width, height, fps)

            if stream_vcam:
                if not Path(vcam_device).exists():
                    self._log(f"VCam {vcam_device} not found; skipping VCam output (load mirrorcam.ko or v4l2loopback first).")
                elif Path("/sys/module/mirrorcam").exists():
                    try:
                        vcam_fd = os.open(vcam_device, os.O_WRONLY)
                        self._log(f"Streaming YUYV directly to mirrorcam.ko at {vcam_device} (ready for Meet/Zoom)")
                    except OSError as exc:
                        self._log(f"Failed to open mirrorcam {vcam_device}: {exc}")
                        vcam_fd = None
                else:
                    vcam_proc = open_v4l2_writer(vcam_device, width, height, fps)
                    time.sleep(0.2)
                    if vcam_proc.poll() is not None:
                        self._log(f"VCam {vcam_device} failed to open: {_read_stderr(vcam_proc)}")
                        vcam_proc = None
                    else:
                        self._log(f"Streaming live feed to {vcam_device} via v4l2loopback (ready for Meet/Zoom)")

            self._log(f"LipSync backend: {'Wav2Lip+S3FD CUDA' if lipsync.using_cuda_model else 'NumPy fallback'}")

            l6_client.emit("session_start", {"camera": camera, "synthetic": synthetic, "vcam": vcam_device})
            self._log(f"Session {session_id} started -> {sdir}")
            frame_bytes = width * height * 3
            idx = 0
            next_frame_t = time.monotonic()
            gesture_frames_remaining = 0
            return_key = "1"
            gesture_keys = {"b", "l", "r", "h"}
            gesture_fsm_states = {"GESTURE_BLINK", "GESTURE_HEAD_LEFT", "GESTURE_HEAD_RIGHT", "GESTURE_HAND_RAISE"}

            with ShmRingBuffer(DEFAULT_SHM_PATH, create=True, capacity=8, width=width, height=height) as ring:
                while not self._stop_event.is_set():
                    while not self._key_queue.empty():
                        key = self._key_queue.get_nowait()
                        if key in gesture_keys:
                            if fsm.state not in gesture_fsm_states:
                                return_key = "2" if (router.state.manual_override and router.state.use_generated) else "1"
                            router.handle_key(key)
                            gesture_frames_remaining = len(player._get_or_make_frames(player._state).frames)
                        else:
                            gesture_frames_remaining = 0
                            router.handle_key(key)
                        self._log(f"Key action: [{key}] -> state={fsm.state}")
                        if self._stop_event.is_set():
                            break
                    if self._stop_event.is_set():
                        break

                    pts_ns = int((idx / fps) * 1e9)
                    if synthetic:
                        real_frame = np.full((height, width, 3), 40 + (idx % 60), dtype=np.uint8)
                        next_frame_t += 1.0 / fps
                        delay = next_frame_t - time.monotonic()
                        if delay > 0:
                            time.sleep(delay)
                    else:
                        assert cam_proc is not None and cam_proc.stdout is not None
                        raw = cam_proc.stdout.read(frame_bytes)
                        if len(raw) < frame_bytes:
                            err = _read_stderr(cam_proc)
                            self._log(f"Camera stream ended{': ' + err if err else '.'}")
                            break
                        real_frame = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))

                    if idx == 0 and not player._clips:
                        player.register_clip("IDLE", "live_seed_idle", [real_frame.copy() for _ in range(15)])
                        player.register_clip("SPEAK_NEUTRAL", "live_seed_speak", [real_frame.copy() for _ in range(15)])

                    use_generated = router.state.manual_override and router.state.use_generated
                    if use_generated:
                        gen_base = player.get_frame(pts_ns)
                        os_unmuted = query_os_mic_unmuted() if idx % 15 == 0 else True
                        audio_chunk, vad_active = mic_audio.get_chunk(idx)
                        speaking = speech_gate.update(vad_active=vad_active, os_unmuted=os_unmuted)
                        out_bgr = lipsync.process_frame(gen_base, audio_chunk, resolved_speaking=speaking).frame
                        source_label = "GENERATED"
                        source_tag = 1
                    else:
                        out_bgr = real_frame
                        source_label = "REAL"
                        source_tag = 0

                    bgra = np.empty((height, width, 4), dtype=np.uint8)
                    bgra[:, :, :3] = out_bgr
                    bgra[:, :, 3] = 255
                    ring.push_frame(bgra.tobytes(), width, height, width * 4, pts_ns, source=source_tag)

                    if writer_proc is not None and writer_proc.stdin is not None:
                        try:
                            writer_proc.stdin.write(out_bgr.tobytes())
                        except (BrokenPipeError, OSError):
                            self._log(f"MKV writer closed: {_read_stderr(writer_proc)}")
                            _terminate_proc(writer_proc)
                            writer_proc = None

                    if vcam_fd is not None:
                        try:
                            os.write(vcam_fd, bgra_to_yuyv(bgra))
                        except OSError as exc:
                            self._log(f"mirrorcam write stopped: {exc}")
                            os.close(vcam_fd)
                            vcam_fd = None
                    elif vcam_proc is not None and vcam_proc.stdin is not None:
                        try:
                            vcam_proc.stdin.write(out_bgr.tobytes())
                        except (BrokenPipeError, OSError):
                            self._log(f"VCam stream stopped: {_read_stderr(vcam_proc)}")
                            _terminate_proc(vcam_proc)
                            vcam_proc = None

                    if idx % 2 == 0 and not self._preview_queue.full():
                        ppm = bgr_to_ppm_bytes(out_bgr)
                        self._preview_queue.put_nowait((ppm, source_label, fsm.state, idx))

                    l5_client.emit("output_frame", {"frame_idx": idx, "pts_ns": pts_ns, "source": source_label.lower(), "state": fsm.state, "write_seq": ring.write_seq})
                    if gesture_frames_remaining > 0:
                        gesture_frames_remaining -= 1
                        if gesture_frames_remaining == 0:
                            router.handle_key(return_key)
                            self._log(f"Gesture finished -> returned to [{return_key}] (state={fsm.state})")
                    idx += 1

        except Exception as exc:
            self._log(f"ERROR: {exc}")
            self.root.after(0, lambda msg=str(exc): messagebox.showerror("MIRRORGLASS Error", msg))
        finally:
            mic_audio.stop()
            if vcam_fd is not None:
                try:
                    os.close(vcam_fd)
                except OSError:
                    pass
            _terminate_proc(cam_proc)
            _terminate_proc(writer_proc)
            _terminate_proc(vcam_proc)
            l6_client.emit("session_end", {"recorded_frames": srv.accepted_count})
            for c in (l2_client, l3_client, l4_client, l5_client, l6_client):
                c.close()
            srv.stop()
            srv_thread.join(timeout=1.0)
            ShmRingBuffer.unlink(DEFAULT_SHM_PATH)
            if sock_path.exists():
                sock_path.unlink(missing_ok=True)
            self._running = False
            self.root.after(0, self._on_stopped)

    def _on_stopped(self) -> None:
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self.lbl_status.config(text="STOPPED", fg="#9ca3af")
        self._log("Session stopped.")

    def _poll_queues(self) -> None:
        while not self._log_queue.empty():
            line = self._log_queue.get_nowait()
            self.txt_log.config(state=tk.NORMAL)
            self.txt_log.insert(tk.END, line + "\n")
            self.txt_log.see(tk.END)
            self.txt_log.config(state=tk.DISABLED)

        latest = None
        while not self._preview_queue.empty():
            latest = self._preview_queue.get_nowait()
        if latest is not None:
            ppm, src_label, state, idx = latest
            self._photo = tk.PhotoImage(data=ppm)
            self.canvas.config(image=self._photo, text="")
            color = "#c084fc" if src_label == "GENERATED" else "#4ade80"
            self.lbl_status.config(text=f"LIVE | Source: {src_label} | FSM: {state} | Frame: {idx}", fg=color)

        self.root.after(33, self._poll_queues)


def main() -> int:
    root = tk.Tk()
    MirrorGlassGUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
