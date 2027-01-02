"""
Log upload - sends Mello's own log to PostHog, for speakers whose owner
switched on "Share logs" in the settings menu. Off unless someone did.

It reads the log file rather than catching lines as they are written. A
speaker that lost its WiFi, crashed or was unplugged then sends what is
missing later, and those are the moments that matter most. Where it got to is
kept in log-upload.json next to the log.

The log names music, WiFi networks and Bluetooth devices. Only what is
written after switching on is sent, never what was there before.
"""
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from ..utils import LazyModule

requests = LazyModule('requests')
logger = logging.getLogger(__name__)

SEND_EVERY = 300          # seconds
BATCH_BYTES = 256 * 1024  # log read per request
# A speaker that logs without end must not use up the owner's internet or the
# free PostHog allowance (10 GB a month for all speakers together).
MAX_BYTES_PER_DAY = 20 * 1024 * 1024

_LINE = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[(\w+)\] ([\w.]+): (.*)$')
_SEVERITY = {'DEBUG': 5, 'INFO': 9, 'WARNING': 13, 'ERROR': 17, 'CRITICAL': 21}
# Hardware addresses: a router's can be looked up to find out where a home is.
# The last two parts are enough to tell devices apart.
_ADDRESS = re.compile(r'(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}([:_-])){4}(?=[0-9A-Fa-f]{2}\1[0-9A-Fa-f]{2}(?![0-9A-Fa-f]))')
# Mello logs no secrets; this is for error texts of other programs.
_SECRET = re.compile(
    r'(?i)((?:password|passwd|psk|secret|token|api[_-]?key|authorization)["\']?\s*[:=]\s*)'
    r'(?:bearer\s+)?(?:"[^"]*"|\'[^\']*\'|["\']?[^\s"\',]+)')


def parse(text: str) -> List[dict]:
    """Log lines as records; a traceback stays with the line it belongs to."""
    records: List[dict] = []
    for line in text.splitlines():
        match = _LINE.match(line)
        if match:
            when, level, name, message = match.groups()
            try:
                at = time.mktime(time.strptime(when, '%Y-%m-%d %H:%M:%S'))
            except (ValueError, OverflowError):
                at = time.time()
            records.append({'at': at, 'level': level, 'logger': name, 'message': message})
        elif records:
            records[-1]['message'] += '\n' + line
        elif line.strip():
            records.append({'at': time.time(), 'level': 'INFO', 'logger': 'mello', 'message': line})
    for record in records:
        record['message'] = _ADDRESS.sub('**:', _SECRET.sub(r'\1***', record['message']))
    return records


def payload(records: List[dict], resource: dict) -> dict:
    """An OpenTelemetry logs request (OTLP over HTTP, as JSON)."""
    def attributes(values: dict) -> list:
        return [{'key': k, 'value': {'stringValue': str(v)}} for k, v in values.items() if v]

    return {'resourceLogs': [{
        'resource': {'attributes': attributes(resource)},
        'scopeLogs': [{'scope': {'name': 'mello'}, 'logRecords': [{
            # Lines of the same second keep their order through the nanoseconds.
            'timeUnixNano': str(int(r['at']) * 10**9 + i * 1000),
            'severityNumber': _SEVERITY.get(r['level'], 9),
            'severityText': r['level'],
            'body': {'stringValue': r['message']},
            'attributes': attributes({'logger': r['logger']}),
        } for i, r in enumerate(records)]}],
    }]}


class LogUploader:
    def __init__(self, log_file: Path, host: str, api_key: str,
                 is_enabled: Callable[[], bool], resource: Callable[[], dict]):
        self._log = Path(log_file)
        self._state_file = self._log.with_name('log-upload.json')
        self._url = host.rstrip('/') + '/i/v1/logs'
        self._api_key = api_key
        self._is_enabled = is_enabled
        self._resource = resource
        self._wake = threading.Event()
        self._stopped = False
        # Switching off or on ends a run: what was still being sent then must not
        # move the starting point of the next one.
        self._lock = threading.Lock()
        self._run_id = 0
        self._day = ''
        self._sent_today = 0
        self._failing = False            # said once, not every 5 minutes all night

    def start(self):
        if self._api_key:
            threading.Thread(target=self._run, daemon=True, name='log-upload').start()

    def stop(self):
        self._stopped = True
        self._wake.set()

    def check_now(self):
        """The setting changed: mark where sending starts, or stop sending."""
        with self._lock:
            self._run_id += 1
            try:
                if self._is_enabled():
                    self._write(self._end())
                else:
                    self._state_file.unlink(missing_ok=True)
            except OSError as e:
                logger.warning(f'Log upload: could not mark the start: {type(e).__name__}')
        self._wake.set()

    def _run(self):
        while not self._stopped:
            try:
                self.send_new()
                self._failing = False
            except Exception as e:
                if not self._failing:
                    logger.info(f'Log upload failed, trying again later: {type(e).__name__}')
                self._failing = True
            self._wake.wait(SEND_EVERY)
            self._wake.clear()

    def send_new(self):
        """Send everything written since the last time."""
        with self._lock:
            run = self._run_id
            if not self._is_enabled():
                self._state_file.unlink(missing_ok=True)
                return
            position = self._load()
            if position is None:
                self._write(self._end())     # no starting point: from here
                return
        while not self._stopped and self._is_enabled():
            text, after = self._read(position)
            if after == position:
                return
            size = len(text.encode('utf-8'))
            if text and not self._over_limit(size):
                if not self._send(text):
                    return               # the same part again next time
                self._sent_today += size
            with self._lock:
                if run != self._run_id:
                    return
                self._write(after)
            position = after

    # -- where we are: (inode, offset), because rotating renames the file ----

    def _load(self) -> Optional[Tuple[int, int]]:
        try:
            data = json.loads(self._state_file.read_text())
            # Kept over a restart, or a Mello that keeps crashing has no limit.
            self._day = str(data.get('day', self._day))
            self._sent_today = int(data.get('sent_today', self._sent_today))
            return int(data['inode']), int(data['offset'])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write(self, position: Tuple[int, int]):
        tmp = self._state_file.with_suffix('.tmp')
        tmp.write_text(json.dumps({
            'inode': position[0], 'offset': position[1],
            'day': self._day, 'sent_today': self._sent_today}))
        os.replace(tmp, self._state_file)

    def _end(self) -> Tuple[int, int]:
        stat = self._log.stat()
        return stat.st_ino, stat.st_size

    def _files(self) -> List[Path]:
        """The log files, oldest first."""
        old = [p for p in self._log.parent.glob(self._log.name + '.*') if p.suffix[1:].isdigit()]
        return sorted(old, key=lambda p: -int(p.suffix[1:])) + [self._log]

    def _read(self, position: Tuple[int, int]) -> Tuple[str, Tuple[int, int]]:
        """(text, position after it); only whole lines."""
        files = [(p, p.stat()) for p in self._files() if p.exists()]
        index = next((i for i, (_, s) in enumerate(files) if s.st_ino == position[0]), None)
        if index is None:                # rotated away long ago: oldest there is
            index, position = 0, (files[0][1].st_ino, 0)
        path, stat = files[index]
        offset = position[1] if position[1] <= stat.st_size else 0
        with open(path, 'rb') as f:
            if os.fstat(f.fileno()).st_ino != position[0]:
                return '', position      # rotated just now: next time
            f.seek(offset)
            data = f.read(BATCH_BYTES)
        last = index == len(files) - 1
        if not data:
            return '', position if last else (files[index + 1][1].st_ino, 0)
        if len(data) == BATCH_BYTES or last:
            cut = data.rfind(b'\n') + 1
            if cut:
                data = data[:cut]
            elif len(data) < BATCH_BYTES:
                return '', position      # a line that is still being written
        return data.decode('utf-8', 'replace'), (position[0], offset + len(data))

    def _over_limit(self, size: int) -> bool:
        today = time.strftime('%Y-%m-%d')
        if today != self._day:
            self._day, self._sent_today = today, 0
        if self._sent_today > MAX_BYTES_PER_DAY:
            return True
        if self._sent_today + size > MAX_BYTES_PER_DAY:
            logger.warning('Log upload: too much log today, the rest is not sent')
            self._sent_today = MAX_BYTES_PER_DAY + 1     # full until tomorrow
            return True
        return False

    def _send(self, text: str) -> bool:
        """True when this part is done with (also when it was refused for good)."""
        response = requests.post(
            self._url, json=payload(parse(text), self._resource()),
            headers={'Authorization': f'Bearer {self._api_key}'}, timeout=20)
        if response.ok:
            return True
        logger.info(f'Log upload: PostHog answered {response.status_code}')
        # Too large or not understood: sending it again will not help.
        return response.status_code in (400, 413, 422)
