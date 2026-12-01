"""
From the boot logo to the app without a black screen in between.

Plymouth shows the Mello logo from ~3 s after power-on (the same picture the
app starts with, pi/plymouth/make-splash.py). Quitting it the usual way, when
the system is up, blacks the screen: the kernel puts its empty text console
back the moment Plymouth lets go of the display, and on a Pi 3 the app needs
another ~40 s before it draws (its graphics libraries come off a slow SD
card). So Plymouth stays until the app takes over:

1. load_screen_libraries() first: the graphics libraries come off the card
   while Plymouth still draws (its loading bar keeps moving);
2. let_go() just before the app opens the display: Plymouth gives up control
   but keeps its picture on the screen;
3. finish() once the app has drawn its own (identical) start screen.

The boot quits nothing itself (pi/migrate.sh 025 turns plymouth-quit into a
no-op). The plymouth command needs root: pi/setup.sh allows exactly these
calls without a password.
"""
import ctypes
import glob
import logging
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)

PLYMOUTH_PID = Path('/run/plymouth/pid')
PLYMOUTH = '/usr/bin/plymouth'


def showing() -> bool:
    """Plymouth is still running (only right after power-on)."""
    return PLYMOUTH_PID.exists()


# Mesa's driver (EGL/GBM load it when the window opens) and what it pulls in
# (LLVM): ~185 MB of which the first window reads ~20 s worth on a Pi 3.
SCREEN_LIBRARIES = (
    '/usr/lib/*-linux-gnu/libgallium-*.so',
    '/usr/lib/*-linux-gnu/libEGL_mesa.so.0',
    '/usr/lib/*-linux-gnu/libgbm.so.1',
)


def load_screen_libraries():
    """Load the graphics libraries now, while Plymouth still owns the screen
    and its loading bar moves. Opening the window afterwards takes ~1 s. Only
    right after power-on: later they are in memory anyway."""
    if not showing():
        return
    started = time.monotonic()
    for pattern in SCREEN_LIBRARIES:
        for path in sorted(glob.glob(pattern)):
            try:
                ctypes.CDLL(path)
            except OSError as e:
                logger.warning(f'Boot logo: could not load {path}: {e}')
    logger.info(f'Boot logo: screen libraries loaded in {time.monotonic() - started:.1f}s')


def let_go():
    """Plymouth stops using the display but leaves the logo on it."""
    _plymouth('deactivate')


def finish(keep_picture: bool = True):
    """Plymouth quits. Without keep_picture the kernel console comes back
    (for the screen error, which is written into that console's buffer)."""
    _plymouth('quit', *(['--retain-splash'] if keep_picture else []))


def _plymouth(*args: str):
    if not showing():
        return
    command = ['sudo', '-n', PLYMOUTH, *args]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning(f'Boot logo: plymouth {" ".join(args)} failed: {e}')
        return
    if result.returncode == 0:
        logger.info(f'Boot logo: plymouth {" ".join(args)}')
    else:
        logger.warning(f'Boot logo: plymouth {" ".join(args)} exited {result.returncode}: '
                       f'{(result.stderr or result.stdout).strip()[:200]}')
