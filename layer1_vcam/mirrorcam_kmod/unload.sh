#!/usr/bin/env bash
# Emergency / clean teardown script for mirrorcam.ko
set -euo pipefail

if lsmod | grep -q '^mirrorcam\b'; then
  echo "Unloading mirrorcam.ko..."
  sudo rmmod mirrorcam || sudo modprobe -r mirrorcam
  echo "mirrorcam.ko unloaded."
else
  echo "mirrorcam.ko is not currently loaded."
fi

