"""
Read the screen's libraries from the SD card early in the boot.

Drawing with the graphics chip needs Mesa, which pulls in LLVM: together
~185 MB of libraries. On a Pi 3 the first start after power-on spends ~15 s
just reading the parts it needs from the SD card, while the screen stays on
the boot logo. The app itself can only start once the system is up (login
session, ~30 s after power-on), so pi/systemd/mello-preload.service runs this
right at the start of the boot instead: by the time the app needs them, the
libraries are in memory and the first frame follows within seconds.

Loading a library is enough to bring in the pages it uses; nothing here draws
or opens the screen.
"""
import ctypes
import glob
import logging
import sys
import time

logger = logging.getLogger('mello.preload')

# Mesa's driver (EGL/GBM load it when the window opens) and what it links to.
DRIVER_GLOBS = (
    '/usr/lib/*-linux-gnu/libgallium-*.so',
    '/usr/lib/*-linux-gnu/libEGL_mesa.so.0',
    '/usr/lib/*-linux-gnu/libgbm.so.1',
)


def preload() -> float:
    started = time.monotonic()
    try:
        import slint  # noqa: F401  (37 MB, plus Python itself)
    except Exception as e:
        logger.warning(f'slint: {e}')
    for pattern in DRIVER_GLOBS:
        for path in sorted(glob.glob(pattern)):
            try:
                ctypes.CDLL(path)
            except OSError as e:
                logger.warning(f'{path}: {e}')
    return time.monotonic() - started


def main():
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format='%(message)s')
    took = preload()
    logger.info(f'Screen libraries read in {took:.1f}s')


if __name__ == '__main__':
    main()
