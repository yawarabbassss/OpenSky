#!/usr/bin/env python3
"""Render every OpenSky icon from assets/brand/opensky-mark.svg.

    pip install cairosvg pillow && python3 scripts/make_brand.py

Writes the macOS .icns, the Windows .ico, the Linux icon and the README
logos. The SVGs are the source; never edit the rendered files by hand.
"""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import cairosvg
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "assets/brand"
MARK = BRAND / "opensky-mark.svg"


def render(svg: Path, width: int) -> Image.Image:
    return Image.open(io.BytesIO(cairosvg.svg2png(url=str(svg), output_width=width))).convert("RGBA")


def main() -> None:
    # macOS icons sit inside a margin of about 10%.
    icon = Image.new("RGBA", (1024, 1024))
    icon.paste(render(MARK, 824), (100, 100))
    icon.save(ROOT / "app/Resources/AppIcon.icns")
    render(MARK, 256).save(
        ROOT / "clients/windows/packaging/opensky.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)]
    )
    shutil.copyfile(MARK, ROOT / "clients/linux/packaging/opensky.svg")
    render(MARK, 512).save(BRAND / "opensky-mark.png")
    for mode in ("light", "dark"):
        render(BRAND / f"opensky-logo-{mode}.svg", 1040).save(BRAND / f"opensky-logo-{mode}.png")


if __name__ == "__main__":
    main()
