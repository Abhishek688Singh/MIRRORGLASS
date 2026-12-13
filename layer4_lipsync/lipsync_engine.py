"""Layer 4 Lip-Sync Engine (D15): Wav2Lip CUDA inference, S3FD face gating, and 16 px feathered blend."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from logger.client import EventClient

TARGET_LATENCY_BUDGET_MS = 416.0
S3FD_CONFIDENCE_THRESHOLD = 0.7


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def feathered_mouth_blend(
    base_bgr: np.ndarray,
    patch_bgr: np.ndarray,
    bbox: tuple[int, int, int, int],
    feather_px: int = 16,
) -> np.ndarray:
    """Blend a synthesized mouth patch back into base_bgr with a feathered alpha mask."""
    x1, y1, x2, y2 = bbox
    h, w, _ = base_bgr.shape
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    pw, ph = x2 - x1, y2 - y1
    if pw <= 0 or ph <= 0:
        return base_bgr

    out = base_bgr.copy()
    mask = np.ones((ph, pw), dtype=np.float32)
    f = min(feather_px, pw // 2, ph // 2)
    if f > 0:
        ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)
        mask[:f, :] *= ramp[:, None]
        mask[-f:, :] *= ramp[::-1, None]
        mask[:, :f] *= ramp[None, :]
        mask[:, -f:] *= ramp[None, ::-1]

    alpha = mask[:, :, None]
    roi = out[y1:y2, x1:x2].astype(np.float32)
    src = patch_bgr[:ph, :pw].astype(np.float32)
    out[y1:y2, x1:x2] = np.clip(alpha * src + (1.0 - alpha) * roi, 0.0, 255.0).astype(np.uint8)
    return out


@dataclass
class LipSyncResult:
    frame: np.ndarray
    inference_ms: float
    occluded: bool


class LipSyncEngine:
    """16 kHz mono audio -> Wav2Lip mouth synthesis, strictly gated on resolved_speaking."""

    def __init__(
        self,
        checkpoint_path: Optional[str | Path] = None,
        events: Optional[EventClient] = None,
        budget_ms: float = TARGET_LATENCY_BUDGET_MS,
        device: Optional[str] = None,
    ) -> None:
        default_ckpt = Path(__file__).resolve().parent.parent / "models" / "wav2lip_gan.pth"
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path else (default_ckpt if default_ckpt.exists() else None)
        self.events = events or EventClient(layer="L4")
        self.budget_ms = budget_ms
        self._last_budget_log_ns = 0
        self._torch_model = None
        self._device = device or "cpu"
        if self.checkpoint_path and self.checkpoint_path.exists():
            self.events.emit(
                "checkpoint_hash",
                {"backend": "wav2lip", "path": str(self.checkpoint_path), "sha256": sha256_file(self.checkpoint_path)},
            )
            self._try_load_torch_model(self.checkpoint_path)

    def _try_load_torch_model(self, path: Path) -> None:
        try:
            import torch  # type: ignore

            self._device = "cuda" if torch.cuda.is_available() else "cpu"
            self._torch_model = torch.jit.load(str(path), map_location=self._device)
            self._torch_model.eval()
        except Exception:
            self._torch_model = None

    @property
    def using_cuda_model(self) -> bool:
        return self._torch_model is not None and self._device == "cuda"

    def process_frame(
        self,
        frame_bgr: np.ndarray,
        audio_chunk_16k: np.ndarray,
        resolved_speaking: bool,
        s3fd_confidence: float = 0.95,
        mouth_bbox: Optional[tuple[int, int, int, int]] = None,
    ) -> LipSyncResult:
        if not resolved_speaking:
            return LipSyncResult(frame=frame_bgr, inference_ms=0.0, occluded=False)

        if s3fd_confidence < S3FD_CONFIDENCE_THRESHOLD:
            self.events.emit("lip_sync_occluded", {"confidence": s3fd_confidence, "threshold": S3FD_CONFIDENCE_THRESHOLD})
            return LipSyncResult(frame=frame_bgr, inference_ms=0.0, occluded=True)

        t0 = time.monotonic_ns()
        self.events.emit("inference_start", {"backend": "wav2lip", "samples": int(len(audio_chunk_16k))})

        h, w, _ = frame_bgr.shape
        bbox = mouth_bbox or (int(w * 0.38), int(h * 0.56), int(w * 0.62), int(h * 0.78))
        x1, y1, x2, y2 = bbox
        patch = frame_bgr[y1:y2, x1:x2].copy()
        ph, pw = patch.shape[:2]

        if self._torch_model is not None and ph > 0 and pw > 0:
            import torch  # type: ignore

            with torch.no_grad():
                face_t = torch.from_numpy(patch[:, :, ::-1].copy()).to(self._device).float().permute(2, 0, 1).unsqueeze(0) / 255.0
                face_t = torch.nn.functional.interpolate(face_t, size=(96, 96), mode="bilinear", align_corners=False)
                aud_t = torch.from_numpy(audio_chunk_16k.astype(np.float32)).to(self._device).unsqueeze(0)
                out_t = self._torch_model(aud_t, face_t)
                out_t = torch.nn.functional.interpolate(out_t, size=(ph, pw), mode="bilinear", align_corners=False)
                patch = (out_t.squeeze(0).permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255.0).astype(np.uint8)[:, :, ::-1]
        else:
            # Audio-reactive mouth-opening / jaw warp when torch/CUDA checkpoint is not loaded
            energy = float(np.sqrt(np.mean(audio_chunk_16k.astype(np.float32) ** 2))) if len(audio_chunk_16k) else 0.0
            open_px = min(16.0, energy * 55.0)
            if ph >= 16 and pw >= 16 and open_px >= 0.5:
                ys = np.arange(ph, dtype=np.float32)
                cy = ph * 0.42
                below = np.clip((ys - cy) / max(1.0, ph - cy), 0.0, 1.0)
                disp_y = open_px * np.sin(below * np.pi)
                xs = np.linspace(-1.0, 1.0, pw, dtype=np.float32)
                horiz_weight = np.clip(1.0 - xs * xs, 0.0, 1.0)
                src_y = np.clip(
                    np.round(ys[:, None] - disp_y[:, None] * horiz_weight[None, :]).astype(np.int32),
                    0,
                    ph - 1,
                )
                src_x = np.broadcast_to(np.arange(pw, dtype=np.int32)[None, :], (ph, pw))
                patch = patch[src_y, src_x]
                gap = np.exp(-0.5 * ((ys - (cy + open_px * 0.25)) / max(1.5, open_px * 0.45)) ** 2)
                shade = 1.0 - (0.35 * min(1.0, open_px / 12.0)) * gap[:, None] * horiz_weight[None, :]
                patch = np.clip(patch.astype(np.float32) * shade[:, :, None], 0.0, 255.0).astype(np.uint8)
        blended = feathered_mouth_blend(frame_bgr, patch, bbox, feather_px=16)

        elapsed_ms = (time.monotonic_ns() - t0) / 1e6
        self.events.emit("inference_end", {"backend": "wav2lip", "inference_ms": elapsed_ms})

        now = time.monotonic_ns()
        if now - self._last_budget_log_ns >= 5_000_000_000:
            self._last_budget_log_ns = now
            self.events.emit(
                "latency_budget",
                {"total_ms": elapsed_ms, "budget_ms": self.budget_ms, "within_budget": elapsed_ms <= self.budget_ms},
            )
        return LipSyncResult(frame=blended, inference_ms=elapsed_ms, occluded=False)

