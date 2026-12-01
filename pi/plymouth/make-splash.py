#!/usr/bin/env python3
"""
Draw the boot screen into pi/plymouth: mello-splash.png (background and logo,
the same picture the app shows first, SlintDisplay.show_splash), the loading
bar's track and fill (bar-track.png, bar-fill.png) and mello.script, which
places the bar exactly where the app's first frame has it. Power-on goes
logo -> logo -> Mello without the screen jumping in between.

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
from mello.ui.bitmaps import Bitmaps, boot_bar, BOOT_BAR_GAP  # noqa: E402

BASE = (0x0d, 0x0d, 0x0d)
GLOW = (0x23, 0x19, 0x2b)
GLOW_X, GLOW_W = 570, 150
HERE = Path(__file__).resolve().parent
OUT = HERE / 'mello-splash.png'
SCRIPT_TEMPLATE = HERE / 'mello.script.in'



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


def bar_position() -> tuple:
    """Top-left corner of the bar in the boot screen (1280 x 720): where the
    app puts it (show_splash), turned the same way as the picture."""
    logo_w = Bitmaps(ICONS_DIR).size(('logo', 320))[0]
    bar = Bitmaps(ICONS_DIR).image(('bootbar', 1000))
    panel = Image.new('L', (SCREEN_WIDTH, SCREEN_HEIGHT), 0)
    x = (SCREEN_WIDTH - logo_w) // 2 - BOOT_BAR_GAP - bar.width
    panel.paste(255, (x, (SCREEN_HEIGHT - bar.height) // 2, x + bar.width, (SCREEN_HEIGHT + bar.height) // 2))
    left, top, _, _ = panel.rotate(90, expand=True).getbbox()
    return left, top


def boot_picture() -> Image.Image:
    """Plymouth knows the panel is mounted sideways (rotation=90 in config.txt)
    and draws in 1280 x 720 itself, so it gets the picture the right way up."""
    return draw().rotate(90, expand=True)


def script() -> str:
    x, y = bar_position()
    return SCRIPT_TEMPLATE.read_text().replace('@BAR_X@', str(x)).replace('@BAR_Y@', str(y))


if __name__ == '__main__':
    boot_picture().save(OUT, optimize=True)
    boot_bar(1, fill=False).save(HERE / 'bar-track.png', optimize=True)
    boot_bar(1, track=False).save(HERE / 'bar-fill.png', optimize=True)
    (HERE / 'mello.script').write_text(script())
    print(f'Wrote the boot screen into {HERE}')
