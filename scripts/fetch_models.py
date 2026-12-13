"""Download and SHA-256 verify Layer 4 Wav2Lip / S3FD checkpoints into models/."""

from __future__ import annotations

import argparse
import hashlib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS_DIR = ROOT / "models"

MODEL_REGISTRY = {
    "wav2lip_gan": {
        "filename": "wav2lip_gan.pth",
        "url": "https://huggingface.co/Nekochu/Wav2Lip/resolve/main/wav2lip_gan.pth",
        "sha256": None,
    },
    "s3fd": {
        "filename": "s3fd-619a316812.pth",
        "url": "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
        "sha256": "619a31681264d3f7f7fc7a16a42cbbe8b23f31a256f75a366e5a1bcd59b33543",
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_models(models_dir: Path = DEFAULT_MODELS_DIR, skip_existing: bool = True) -> dict[str, Path]:
    models_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for key, spec in MODEL_REGISTRY.items():
        out = models_dir / spec["filename"]
        if out.exists() and skip_existing:
            print(f"[fetch_models] {key}: already present at {out} (sha256={sha256_file(out)[:12]}...)")
            paths[key] = out
            continue
        print(f"[fetch_models] Downloading {key} -> {out} ...")
        req = urllib.request.Request(spec["url"], headers={"User-Agent": "mirrorglass/0.1"})
        with urllib.request.urlopen(req) as resp, out.open("wb") as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
        digest = sha256_file(out)
        if spec["sha256"] and digest != spec["sha256"]:
            out.unlink(missing_ok=True)
            raise RuntimeError(f"SHA-256 mismatch for {key}: got {digest}, expected {spec['sha256']}")
        print(f"[fetch_models] Verified {key} (sha256={digest[:12]}...)")
        paths[key] = out
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description="Download Layer 4 Wav2Lip & S3FD checkpoints")
    parser.add_argument("--models-dir", default=str(DEFAULT_MODELS_DIR))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    fetch_models(Path(args.models_dir), skip_existing=not args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

