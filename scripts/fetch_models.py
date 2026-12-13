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
        "url": "https://iiitaphyd-my.sharepoint.com/personal/radrabha_m_research_iiit_ac_in/_layouts/15/download.aspx?share=EdjI7bZlgApMqsVoEUUXpLsBxqXbn5z8VTmoxp55YNDcIA",
        "sha256": None,
    },
    "s3fd": {
        "filename": "s3fd-619a316812.pth",
        "url": "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
        "sha256": "619a31681264d4e7226d156d0250427f051c600b0f74e8d20fb992eb0c95436e",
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
        urllib.request.urlretrieve(spec["url"], out)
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

