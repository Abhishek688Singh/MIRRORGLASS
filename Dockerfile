FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv \
    build-essential cmake pkg-config \
    ffmpeg libswscale-dev libavutil-dev \
    v4l-utils pulseaudio-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace/mirrorglass
COPY . /workspace/mirrorglass

RUN python3 -m pip install --break-system-packages --no-cache-dir -e ".[dev]" \
    && cmake -B build -S . \
    && cmake --build build -j"$(nproc)"

CMD ["python3", "scripts/audit_pipeline.py"]

