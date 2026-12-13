"""PyTorch Wav2Lip + S3FD face detector + 80-bin mel-spectrogram for Layer 4."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


class Conv2d(nn.Module):
    def __init__(self, cin: int, cout: int, kernel_size: int, stride: int, padding: int, residual: bool = False) -> None:
        super().__init__()
        self.conv_block = nn.Sequential(
            nn.Conv2d(cin, cout, kernel_size, stride, padding),
            nn.BatchNorm2d(cout),
        )
        self.act = nn.ReLU()
        self.residual = residual

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = self.conv_block(x)
        if self.residual:
            out = out + x
        return self.act(out)


class Conv2dTranspose(nn.Module):
    def __init__(self, cin: int, cout: int, kernel_size: int, stride: int, padding: int, output_padding: int = 0) -> None:
        super().__init__()
        self.conv_block = nn.Sequential(
            nn.ConvTranspose2d(cin, cout, kernel_size, stride, padding, output_padding),
            nn.BatchNorm2d(cout),
        )
        self.act = nn.ReLU()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.act(self.conv_block(x))


class Wav2LipNet(nn.Module):
    """Canonical Wav2Lip generator matching wav2lip_gan.pth state_dict."""

    def __init__(self) -> None:
        super().__init__()
        self.face_encoder_blocks = nn.ModuleList([
            nn.Sequential(Conv2d(6, 16, 7, 1, 3)),
            nn.Sequential(Conv2d(16, 32, 3, 2, 1), Conv2d(32, 32, 3, 1, 1, residual=True), Conv2d(32, 32, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2d(32, 64, 3, 2, 1), Conv2d(64, 64, 3, 1, 1, residual=True), Conv2d(64, 64, 3, 1, 1, residual=True), Conv2d(64, 64, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2d(64, 128, 3, 2, 1), Conv2d(128, 128, 3, 1, 1, residual=True), Conv2d(128, 128, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2d(128, 256, 3, 2, 1), Conv2d(256, 256, 3, 1, 1, residual=True), Conv2d(256, 256, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2d(256, 512, 3, 2, 1), Conv2d(512, 512, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2d(512, 512, 3, 1, 0), Conv2d(512, 512, 1, 1, 0)),
        ])
        self.audio_encoder = nn.Sequential(
            Conv2d(1, 32, 3, 1, 1),
            Conv2d(32, 32, 3, 1, 1, residual=True),
            Conv2d(32, 32, 3, 1, 1, residual=True),
            Conv2d(32, 64, 3, (3, 1), 1),
            Conv2d(64, 64, 3, 1, 1, residual=True),
            Conv2d(64, 64, 3, 1, 1, residual=True),
            Conv2d(64, 128, 3, 3, 1),
            Conv2d(128, 128, 3, 1, 1, residual=True),
            Conv2d(128, 128, 3, 1, 1, residual=True),
            Conv2d(128, 256, 3, (3, 2), 1),
            Conv2d(256, 256, 3, 1, 1, residual=True),
            Conv2d(256, 512, 3, 1, 0),
            Conv2d(512, 512, 1, 1, 0),
        )
        self.face_decoder_blocks = nn.ModuleList([
            nn.Sequential(Conv2d(512, 512, 1, 1, 0)),
            nn.Sequential(Conv2dTranspose(1024, 512, 3, 1, 0), Conv2d(512, 512, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2dTranspose(1024, 512, 3, 2, 1, 1), Conv2d(512, 512, 3, 1, 1, residual=True), Conv2d(512, 512, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2dTranspose(768, 384, 3, 2, 1, 1), Conv2d(384, 384, 3, 1, 1, residual=True), Conv2d(384, 384, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2dTranspose(512, 256, 3, 2, 1, 1), Conv2d(256, 256, 3, 1, 1, residual=True), Conv2d(256, 256, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2dTranspose(320, 128, 3, 2, 1, 1), Conv2d(128, 128, 3, 1, 1, residual=True), Conv2d(128, 128, 3, 1, 1, residual=True)),
            nn.Sequential(Conv2dTranspose(160, 64, 3, 2, 1, 1), Conv2d(64, 64, 3, 1, 1, residual=True), Conv2d(64, 64, 3, 1, 1, residual=True)),
        ])
        self.output_block = nn.Sequential(
            Conv2d(80, 32, 3, 1, 1),
            nn.Conv2d(32, 3, 1, 1, 0),
            nn.Sigmoid(),
        )

    def forward(self, audio_sequences: torch.Tensor, face_sequences: torch.Tensor) -> torch.Tensor:
        audio_embedding = self.audio_encoder(audio_sequences)
        feats = []
        x = face_sequences
        for f in self.face_encoder_blocks:
            x = f(x)
            feats.append(x)
        x = audio_embedding
        for f in self.face_decoder_blocks:
            x = f(x)
            x = torch.cat((x, feats[-1]), dim=1)
            feats.pop()
        return self.output_block(x)


class L2Norm(nn.Module):
    def __init__(self, n_channels: int, scale: float = 10.0) -> None:
        super().__init__()
        self.weight = nn.Parameter(torch.Tensor(n_channels))
        nn.init.constant_(self.weight, scale)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        norm = x.pow(2).sum(dim=1, keepdim=True).sqrt() + 1e-10
        return self.weight[None, :, None, None] * (x / norm)


class S3FDNet(nn.Module):
    """S3FD face detector matching s3fd-619a316812.pth state_dict."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1_1 = nn.Conv2d(3, 64, 3, 1, 1)
        self.conv1_2 = nn.Conv2d(64, 64, 3, 1, 1)
        self.conv2_1 = nn.Conv2d(64, 128, 3, 1, 1)
        self.conv2_2 = nn.Conv2d(128, 128, 3, 1, 1)
        self.conv3_1 = nn.Conv2d(128, 256, 3, 1, 1)
        self.conv3_2 = nn.Conv2d(256, 256, 3, 1, 1)
        self.conv3_3 = nn.Conv2d(256, 256, 3, 1, 1)
        self.conv4_1 = nn.Conv2d(256, 512, 3, 1, 1)
        self.conv4_2 = nn.Conv2d(512, 512, 3, 1, 1)
        self.conv4_3 = nn.Conv2d(512, 512, 3, 1, 1)
        self.conv5_1 = nn.Conv2d(512, 512, 3, 1, 1)
        self.conv5_2 = nn.Conv2d(512, 512, 3, 1, 1)
        self.conv5_3 = nn.Conv2d(512, 512, 3, 1, 1)
        self.fc6 = nn.Conv2d(512, 1024, 3, 1, 3)
        self.fc7 = nn.Conv2d(1024, 1024, 1, 1, 0)
        self.conv6_1 = nn.Conv2d(1024, 256, 1, 1, 0)
        self.conv6_2 = nn.Conv2d(256, 512, 3, 2, 1)
        self.conv7_1 = nn.Conv2d(512, 128, 1, 1, 0)
        self.conv7_2 = nn.Conv2d(128, 256, 3, 2, 1)

        self.conv3_3_norm = L2Norm(256, 10.0)
        self.conv4_3_norm = L2Norm(512, 8.0)
        self.conv5_3_norm = L2Norm(512, 5.0)

        self.conv3_3_norm_mbox_conf = nn.Conv2d(256, 4, 3, 1, 1)
        self.conv3_3_norm_mbox_loc = nn.Conv2d(256, 4, 3, 1, 1)
        self.conv4_3_norm_mbox_conf = nn.Conv2d(512, 2, 3, 1, 1)
        self.conv4_3_norm_mbox_loc = nn.Conv2d(512, 4, 3, 1, 1)
        self.conv5_3_norm_mbox_conf = nn.Conv2d(512, 2, 3, 1, 1)
        self.conv5_3_norm_mbox_loc = nn.Conv2d(512, 4, 3, 1, 1)
        self.fc7_mbox_conf = nn.Conv2d(1024, 2, 3, 1, 1)
        self.fc7_mbox_loc = nn.Conv2d(1024, 4, 3, 1, 1)
        self.conv6_2_mbox_conf = nn.Conv2d(512, 2, 3, 1, 1)
        self.conv6_2_mbox_loc = nn.Conv2d(512, 4, 3, 1, 1)
        self.conv7_2_mbox_conf = nn.Conv2d(256, 2, 3, 1, 1)
        self.conv7_2_mbox_loc = nn.Conv2d(256, 4, 3, 1, 1)

    @torch.no_grad()
    def detect_face(self, bgr: np.ndarray, device: str) -> Optional[tuple[int, int, int, int, float]]:
        """Return (x1, y1, x2, y2, confidence) for the highest-confidence face, or None."""
        h, w, _ = bgr.shape
        scale = 320.0 / max(h, w)
        nh, nw = max(64, int(round(h * scale))), max(64, int(round(w * scale)))
        img = torch.from_numpy(bgr.astype(np.float32)).to(device).permute(2, 0, 1).unsqueeze(0)
        img = F.interpolate(img, size=(nh, nw), mode="bilinear", align_corners=False)
        img = img - torch.tensor([104.0, 117.0, 123.0], device=device).view(1, 3, 1, 1)

        x = F.relu(self.conv1_2(F.relu(self.conv1_1(img))))
        x = F.max_pool2d(x, 2, 2, ceil_mode=True)
        x = F.relu(self.conv2_2(F.relu(self.conv2_1(x))))
        x = F.max_pool2d(x, 2, 2, ceil_mode=True)
        x = F.relu(self.conv3_3(F.relu(self.conv3_2(F.relu(self.conv3_1(x))))))
        f3_3 = self.conv3_3_norm(x)
        x = F.max_pool2d(x, 2, 2, ceil_mode=True)
        x = F.relu(self.conv4_3(F.relu(self.conv4_2(F.relu(self.conv4_1(x))))))
        f4_3 = self.conv4_3_norm(x)
        x = F.max_pool2d(x, 2, 2, ceil_mode=True)
        x = F.relu(self.conv5_3(F.relu(self.conv5_2(F.relu(self.conv5_1(x))))))
        f5_3 = self.conv5_3_norm(x)
        x = F.max_pool2d(x, 2, 2, ceil_mode=True)
        fc7 = F.relu(self.fc7(F.relu(self.fc6(x))))
        c6 = F.relu(self.conv6_2(F.relu(self.conv6_1(fc7))))
        c7 = F.relu(self.conv7_2(F.relu(self.conv7_1(c6))))

        # Collect multi-scale conf & loc
        layers = [
            (f3_3, self.conv3_3_norm_mbox_conf, self.conv3_3_norm_mbox_loc, 4, 16),
            (f4_3, self.conv4_3_norm_mbox_conf, self.conv4_3_norm_mbox_loc, 8, 32),
            (f5_3, self.conv5_3_norm_mbox_conf, self.conv5_3_norm_mbox_loc, 16, 64),
            (fc7, self.fc7_mbox_conf, self.fc7_mbox_loc, 32, 128),
            (c6, self.conv6_2_mbox_conf, self.conv6_2_mbox_loc, 64, 256),
            (c7, self.conv7_2_mbox_conf, self.conv7_2_mbox_loc, 128, 512),
        ]
        best_score = 0.0
        best_box: Optional[tuple[int, int, int, int, float]] = None

        for feat, conf_fn, loc_fn, stride, anchor_size in layers:
            conf = conf_fn(feat)
            loc = loc_fn(feat)
            if conf.shape[1] == 4:
                neg = conf[:, :3, :, :].max(dim=1, keepdim=True)[0]
                pos = conf[:, 3:4, :, :]
                conf2 = torch.cat([neg, pos], dim=1)
            else:
                conf2 = conf
            probs = F.softmax(conf2, dim=1)[0, 1]
            max_val = float(probs.max().item())
            if max_val <= best_score:
                continue
            iy, ix = divmod(int(probs.argmax().item()), probs.shape[1])
            cx = (ix + 0.5) * stride
            cy = (iy + 0.5) * stride
            dx, dy, dw, dh = [float(loc[0, k, iy, ix].item()) for k in range(4)]
            pcx = cx + dx * 0.1 * anchor_size
            pcy = cy + dy * 0.1 * anchor_size
            pw = anchor_size * math.exp(dw * 0.2)
            ph = anchor_size * math.exp(dh * 0.2)
            x1 = max(0, int((pcx - pw * 0.5) / scale))
            y1 = max(0, int((pcy - ph * 0.5) / scale))
            x2 = min(w, int((pcx + pw * 0.5) / scale))
            y2 = min(h, int((pcy + ph * 0.5) / scale))
            if x2 > x1 + 10 and y2 > y1 + 10:
                best_score = max_val
                best_box = (x1, y1, x2, y2, best_score)
        return best_box


_MEL_BASIS: Optional[np.ndarray] = None


def _mel_filterbank(sr: int = 16000, n_fft: int = 800, n_mels: int = 80, fmin: float = 55.0, fmax: float = 7600.0) -> np.ndarray:
    global _MEL_BASIS
    if _MEL_BASIS is not None:
        return _MEL_BASIS

    def hz_to_mel(hz: float) -> float:
        return 2595.0 * math.log10(1.0 + hz / 700.0)

    def mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    mels = np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2)
    bins = np.floor((n_fft + 1) * np.array([mel_to_hz(m) for m in mels]) / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        f_left, f_center, f_right = bins[m - 1], bins[m], bins[m + 1]
        if f_center > f_left:
            fb[m - 1, f_left:f_center] = (np.arange(f_left, f_center) - f_left) / (f_center - f_left)
        if f_right > f_center:
            fb[m - 1, f_center:f_right] = (f_right - np.arange(f_center, f_right)) / (f_right - f_center)
    _MEL_BASIS = fb
    return fb


def audio_to_mel_chunk(audio_16k: np.ndarray, mel_step_size: int = 16) -> np.ndarray:
    """Convert 16 kHz mono float32 audio into (80, 16) normalized Wav2Lip mel chunk."""
    wav = np.asarray(audio_16k, dtype=np.float32).ravel()
    if wav.size < 3800:
        wav = np.pad(wav, (3800 - wav.size, 0))
    else:
        wav = wav[-3800:]
    # Pre-emphasis
    wav = np.append(wav[0], wav[1:] - 0.97 * wav[:-1]).astype(np.float32)

    n_fft, hop = 800, 200
    win = np.hanning(n_fft).astype(np.float32)
    frames = []
    for start in range(0, len(wav) - n_fft + 1, hop):
        spec = np.fft.rfft(wav[start : start + n_fft] * win)
        frames.append(np.abs(spec))
    mag = np.stack(frames, axis=1)  # (401, T)
    mel = _mel_filterbank() @ mag
    mel_db = 20.0 * np.log10(np.maximum(1e-5, mel)) - 20.0
    norm = np.clip((2.0 * 4.0) * ((mel_db + 100.0) / 100.0) - 4.0, -4.0, 4.0).astype(np.float32)
    if norm.shape[1] < mel_step_size:
        norm = np.pad(norm, ((0, 0), (0, mel_step_size - norm.shape[1])), mode="edge")
    return norm[:, -mel_step_size:]

