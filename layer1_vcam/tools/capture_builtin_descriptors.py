"""Capture built-in camera descriptors (v4l2-ctl, udevadm, lsusb) for Variant B."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any


def run_cmd(cmd: list[str]) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=5)
        return res.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_v4l2_all(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    patterns = {
        "driver": r"Driver name\s*:\s*(.+)",
        "card": r"Card type\s*:\s*(.+)",
        "bus_info": r"Bus info\s*:\s*(.+)",
        "version": r"Driver version\s*:\s*(.+)",
    }
    for key, pat in patterns.items():
        m = re.search(pat, text)
        if m:
            fields[key] = m.group(1).strip()
    return fields


def build_modprobe_args(fields: dict[str, Any]) -> str:
    card = fields.get("card", "Integrated Camera")
    driver = fields.get("driver", "uvcvideo")
    bus_info = fields.get("bus_info", "usb-0000:00:14.0-1")
    serial = fields.get("serial", "0001")
    return (
        f'descriptor_set=1 card_name="{card}" driver_name="{driver}" '
        f'bus_info="{bus_info}" serial_str="{serial}"'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture built-in V4L2 descriptors for Variant B")
    parser.add_argument("--device", default="/dev/video0")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    v4l2_out = run_cmd(["v4l2-ctl", "-d", args.device, "--all"])
    udev_out = run_cmd(["udevadm", "info", "--query=all", f"--name={args.device}"])
    fields = parse_v4l2_all(v4l2_out)
    for line in udev_out.splitlines():
        if "ID_SERIAL_SHORT=" in line:
            fields["serial"] = line.split("=", 1)[1].strip()
    modprobe_args = build_modprobe_args(fields)
    result = {"device": args.device, "fields": fields, "modprobe_args": modprobe_args}
    print(json.dumps(result, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

