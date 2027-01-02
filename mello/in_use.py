"""
In use - lets the update see whether somebody is using the speaker.

An update restarts Mello and Spotify's player, which stops the music. Most
speakers are unplugged at night, so their update runs right after they are
switched on: exactly when a child has just put a story on. While music plays
or the screen is touched the app therefore rewrites a small file, and
pi/wait-until-quiet.sh holds the update until that stops for a few minutes.

It lives in XDG_RUNTIME_DIR: in memory (no wear on the SD card), gone after
a reboot.
"""
import logging
import os
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FILE_NAME = 'mello-in-use'
MARK_EVERY = 20.0     # seconds; well within the script's quiet time
TOUCH_COUNTS = 60.0   # a touch this recent: somebody stands at the speaker

_last_mark = float('-inf')


def _path() -> Optional[Path]:
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    return Path(runtime) / FILE_NAME if runtime else None


def mark(now: Optional[float] = None):
    """The speaker is in use. Cheap to call every frame."""
    global _last_mark
    now = time.monotonic() if now is None else now
    if now - _last_mark < MARK_EVERY:
        return
    _last_mark = now
    path = _path()
    if path is None:
        return
    try:
        # The script looks for different contents, not at the time: the
        # clock of a speaker that was just switched on still jumps.
        path.write_text(f'{now:.0f}\n')
    except OSError as e:
        logger.debug(f'Could not write {path}: {e}')
