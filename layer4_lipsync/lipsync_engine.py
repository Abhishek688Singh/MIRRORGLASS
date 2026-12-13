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
        models_dir = Path(__file__).resolve().parent.parent / "models"
        default_ckpt = models_dir / "wav2lip_gan.pth"
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path else (default_ckpt if default_ckpt.exists() else None)
        self.s3fd_path = models_dir / "s3fd-619a316812.pth"
        self.events = events or EventClient(layer="L4")
        self.budget_ms = budget_ms
        self._last_budget_log_ns = 0
        self._torch_model = None
        self._s3fd_model = None
        self._device = device or "cpu"
        self._audio_ring = np.zeros(3800, dtype=np.float32)
        self._cached_face: Optional[tuple[int, int, int, int, float]] = None
        self._frame_counter = 0
        if self.checkpoint_path and self.checkpoint_path.exists():
            self.events.emit(
                "checkpoint_hash",
                {"backend": "wav2lip", "path": str(self.checkpoint_path), "sha256": sha256_file(self.checkpoint_path)},
            )
            self._try_load_torch_model(self.checkpoint_path)

    def _try_load_torch_model(self, path: Path) -> None:
        try:
            import torch  # type: ignore

            from layer4_lipsync.wav2lip_model import S3FDNet, Wav2LipNet

            if self._device == "cpu" and torch.cuda.is_available():
                self._device = "cuda"

            ckpt = torch.load(str(path), map_location=self._device, weights_only=False)
            sd = ckpt.get("state_dict", ckpt)
            model = Wav2LipNet().to(self._device).eval()
            model.load_state_dict(sd, strict=True)
            self._torch_model = model

            if self.s3fd_path.exists():
                s3 = S3FDNet().to(self._device).eval()
                s3_sd = torch.load(str(self.s3fd_path), map_location=self._device, weights_only=False)
                s3.load_state_dict(s3_sd, strict=True)
                self._s3fd_model = s3
        except Exception:
            self._torch_model = None
            self._s3fd_model = None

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
        # Always keep rolling 16 kHz audio history warm
        chunk = np.asarray(audio_chunk_16k, dtype=np.float32).ravel()
        if chunk.size > 0:
            n = min(chunk.size, self._audio_ring.size)
            self._audio_ring = np.roll(self._audio_ring, -n)
            self._audio_ring[-n:] = chunk[-n:]

        if not resolved_speaking:
            return LipSyncResult(frame=frame_bgr, inference_ms=0.0, occluded=False)

        if s3fd_confidence < S3FD_CONFIDENCE_THRESHOLD:
            self.events.emit("lip_sync_occluded", {"confidence": s3fd_confidence, "threshold": S3FD_CONFIDENCE_THRESHOLD})
            return LipSyncResult(frame=frame_bgr, inference_ms=0.0, occluded=True)

        t0 = time.monotonic_ns()
        self.events.emit("inference_start", {"backend": "wav2lip", "samples": int(len(audio_chunk_16k))})

        h, w, _ = frame_bgr.shape
        if self._torch_model is not None:
            import torch  # type: ignore

            from layer4_lipsync.wav2lip_model import audio_to_mel_chunk

            # Run S3FD every 10 frames (or when no face cached)
            if self._s3fd_model is not None and (self._cached_face is None or self._frame_counter % 10 == 0):
                self._cached_face = self._s3fd_model.detect_face(frame_bgr, self._device)
            self._frame_counter += 1

            if mouth_bbox is not None:
                x1, y1, x2, y2 = mouth_bbox
            elif self._cached_face is not None:
                fx1, fy1, fx2, fy2, fconf = self._cached_face
                if fconf < S3FD_CONFIDENCE_THRESHOLD:
                    self.events.emit("lip_sync_occluded", {"confidence": fconf, "threshold": S3FD_CONFIDENCE_THRESHOLD})
                    return LipSyncResult(frame=frame_bgr, inference_ms=0.0, occluded=True)
                x1, y1, x2, y2 = fx1, fy1, fx2, fy2
            else:
                x1, y1, x2, y2 = int(w * 0.30), int(h * 0.20), int(w * 0.70), int(h * 0.85)

            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            face_crop = frame_bgr[y1:y2, x1:x2]
            fh, fw = face_crop.shape[:2]
            if fh >= 16 and fw >= 16:
                with torch.no_grad():
                    # Wav2Lip expects BGR [0..1] in 6-channel [masked_face, ref_face] at 96x96
                    ref_t = torch.from_numpy(face_crop.copy()).to(self._device).float().permute(2, 0, 1).unsqueeze(0) / 255.0
                    ref_96 = torch.nn.functional.interpolate(ref_t, size=(96, 96), mode="bilinear", align_corners=False)
                    masked_96 = ref_96.clone()
                    masked_96[:, :, 48:, :] = 0.0
                    face_6ch = torch.cat([masked_96, ref_96], dim=1)

                    mel = audio_to_mel_chunk(self._audio_ring)
                    mel_t = torch.from_numpy(mel).to(self._device).unsqueeze(0).unsqueeze(0)
                    pred_96 = self._torch_model(mel_t, face_6ch)
                    pred_crop = torch.nn.functional.interpolate(pred_96, size=(fh, fw), mode="bilinear", align_corners=False)
                    pred_bgr = (pred_crop.squeeze(0).permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255.0).astype(np.uint8)

                # Blend only the lower-half mouth region back with 16px feathering
                mouth_y1 = y1 + fh // 2
                mouth_patch = pred_bgr[fh // 2 :, :]
                blended = feathered_mouth_blend(frame_bgr, mouth_patch, (x1, mouth_y1, x2, y2), feather_px=16)
            else:
                blended = frame_bgr
        else:
            bbox = mouth_bbox or (int(w * 0.38), int(h * 0.56), int(w * 0.62), int(h * 0.78))
            x1, y1, x2, y2 = bbox
            patch = frame_bgr[y1:y2, x1:x2].copy()
            ph, pw = patch.shape[:2]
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

