"""
Problem log - turns warnings and errors in the log into a report that is safe
to send, so problems on speakers nobody can look at still get found and fixed.

The log itself never leaves the speaker: its lines contain song names, WiFi
and Bluetooth names and addresses. What is kept here is only WHERE in Mello's
code something was logged (file and line), how often, the type of the error,
and the places the code passed just before it. With the version that is sent
along, that is enough to find the line in the source code.

Never add a message, an error text or a variable to a report.
"""
import logging
import os
import traceback
from collections import deque
from typing import List

TRAIL_LENGTH = 20    # steps before a problem that are kept
MAX_PROBLEMS = 30    # different problems per report; a speaker gone haywire stays cheap
MAX_FRAMES = 6
_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
# Problems with sending must not make more to send.
_IGNORED = ('posthog', 'mello.managers.analytics')


def _place(path: str, line: int) -> str:
    """'managers/bluetooth.py:120'; only the file name outside Mello's code,
    because a full path contains the user name."""
    path = os.path.abspath(path)
    if path.startswith(_PACKAGE_DIR + os.sep):
        path = os.path.relpath(path, _PACKAGE_DIR)
    else:
        path = os.path.basename(path)
    return f'{path}:{line}'


class ProblemLog(logging.Handler):
    """Log handler that counts warnings and errors by place in the code."""

    def __init__(self):
        super().__init__(logging.INFO)
        self._trail = deque(maxlen=TRAIL_LENGTH)
        self._problems = {}

    @property
    def pending(self) -> bool:
        return bool(self._problems)

    # logging calls emit() with the handler's lock held, from any thread.
    def emit(self, record: logging.LogRecord):
        try:
            if record.name.startswith(_IGNORED):
                return
            place = _place(record.pathname, record.lineno)
            if record.levelno >= logging.WARNING:
                self._count(record, place)
            self._trail.append(place)
        except Exception:
            pass   # never let reporting break what was being logged

    def _count(self, record: logging.LogRecord, place: str):
        error, frames = '', []
        if record.exc_info and record.exc_info[0]:
            error = record.exc_info[0].__name__
            frames = self._frames(record.exc_info[2])
        key = (place, record.levelno, error, frames[-1] if frames else '')
        problem = self._problems.get(key)
        if problem:
            problem['count'] += 1
        elif len(self._problems) < MAX_PROBLEMS:
            self._problems[key] = {
                'place': place,
                'level': record.levelname,
                'error_type': error,
                'stack': frames,
                'trail': list(self._trail),
                'count': 1,
            }

    @staticmethod
    def _frames(tb) -> List[str]:
        return [_place(frame.f_code.co_filename, line)
                for frame, line in traceback.walk_tb(tb)][-MAX_FRAMES:]

    def take(self) -> List[dict]:
        """The problems since the last call."""
        with self.lock:
            problems, self._problems = self._problems, {}
        return list(problems.values())
