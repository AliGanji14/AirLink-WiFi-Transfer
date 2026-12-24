"""One-click Windows build script for AirLink.

Usage (from the repository root):
    python packaging/build.py

Produces:
    dist/AirLinkLauncher/AirLinkLauncher.exe
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = Path(__file__).resolve().parent / "AirLinkLauncher.spec"


def ensure_icon() -> Path:
    """Generate a simple AirLink icon if none exists yet."""
    icon_path = Path(__file__).resolve().parent / "airlink.ico"
    if icon_path.exists():
        return icon_path
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return icon_path  # will be skipped by the spec

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded-square gradient-like tile.
    draw.rounded_rectangle((8, 8, size - 8, size - 8), radius=56, fill=(10, 132, 255, 255))
    draw.rounded_rectangle((16, 16, size - 16, size - 16), radius=48,
                           fill=(0, 113, 227, 255))

    # Simple paper-plane / signal glyph drawn as lines.
    cx, cy = size / 2, size / 2
    r = 46
    for (a1, a2, w) in [(0, 90, 26), (90, 160, 18), (160, 190, 12)]:
        import math
        for a in range(int(a1), int(a2), 4):
            rad = math.radians(a)
            x1 = cx + (r - w) * math.cos(rad)
            y1 = cy + (r - w) * math.sin(rad)
            x2 = cx + r * math.cos(rad)
            y2 = cy + r * math.sin(rad)
            draw.line((x1, y1, x2, y2), fill=(255, 255, 255, 230), width=6)

    # Save all common sizes for an .ico.
    img.save(icon_path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64),
                               (128, 128), (256, 256)])
    return icon_path


def main() -> int:
    if not SPEC.exists():
        print(f"Spec not found: {SPEC}", file=sys.stderr)
        return 1

    ensure_icon()

    dist = ROOT / "dist"
    build = ROOT / "build"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           str(SPEC)]

    print("Running:", " ".join(cmd))
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print("PyInstaller failed.", file=sys.stderr)
        return result.returncode

    exe = dist / "AirLinkLauncher.exe"
    if exe.exists():
        print(f"\n✓ Built: {exe}")
        print(f"  Size: {exe.stat().st_size / 1024 / 1024:.1f} MB")
        return 0

    print("Executable not found after build.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
