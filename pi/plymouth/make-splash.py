#!/usr/bin/env python3
"""
Draw pi/plymouth/mello-splash.png: the boot screen, the same picture the app
shows first (SlintDisplay.show_splash), so power-on goes logo -> logo -> Mello
without the screen changing in between.

The background follows mello.ui.mello.slint ('gradient': #0d0d0d with a
150 px glow towards #23192b along the long edge at x 570-720), the logo is
the app's own ('logo', 320). Run from the repo root after changing either:

    venv/bin/python pi/plymouth/make-splash.py

(Render it on a Pi: the app's Pillow there scales the logo.)
"""
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from mello.config import ICONS_DIR, SCREEN_WIDTH, SCREEN_HEIGHT  # noqa: E402
from mello.ui.bitmaps import Bitmaps  # noqa: E402

BASE = (0x0d, 0x0d, 0x0d)
GLOW = (0x23, 0x19, 0x2b)
GLOW_X, GLOW_W = 570, 150
OUT = Path(__file__).with_name('mello-splash.png')


def draw() -> Image.Image:
    """The picture as the app draws it, in the panel's own 720 x 1280."""
    image = Image.new('RGB', (SCREEN_WIDTH, SCREEN_HEIGHT), BASE)
    strip = Image.new('RGB', (GLOW_W, 1))
    for x in range(GLOW_W):
        t = (x + 0.5) / GLOW_W
        strip.putpixel((x, 0), tuple(round(a + (b - a) * t) for a, b in zip(BASE, GLOW)))
    image.paste(strip.resize((GLOW_W, SCREEN_HEIGHT)), (GLOW_X, 0))
    logo = Bitmaps(ICONS_DIR).image(('logo', 320))
    w, h = logo.size
    image.paste(logo, ((SCREEN_WIDTH - w) // 2, (SCREEN_HEIGHT - h) // 2), logo)
    return image


def boot_picture() -> Image.Image:
    """Plymouth knows the panel is mounted sideways (rotation=90 in config.txt)
    and draws in 1280 x 720 itself, so it gets the picture the right way up."""
    return draw().rotate(90, expand=True)


if __name__ == '__main__':
    boot_picture().save(OUT, optimize=True)
    print(f'Wrote {OUT}')
