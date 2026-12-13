# MIRRORGLASS Cold-Start Rebuild Guide

1. **System Prerequisites (Ubuntu 24.04)**:
   - `sudo apt-get install -y build-essential cmake pkg-config ffmpeg libswscale-dev libavutil-dev v4l-utils pulseaudio-utils linux-headers-$(uname -r)`
2. **Python Environment**:
   - `python3 -m venv .venv && source .venv/bin/activate`
   - `pip install -e ".[dev]"`
3. **Build C++17 Compositor & Tests**:
   - `cmake -B build -S . && cmake --build build -j$(nproc)`
   - `ctest --test-dir build --output-on-failure`
4. **Build Kernel Module (in VM / Snapshot-backed Test Machine)**:
   - `make -C layer1_vcam/mirrorcam_kmod`
   - Keep `layer1_vcam/mirrorcam_kmod/unload.sh` ready before `insmod`.
5. **Run Test Suite & Full Audit**:
   - `pytest`
   - `python3 scripts/audit_pipeline.py`

