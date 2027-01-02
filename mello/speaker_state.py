"""How this speaker is doing, for the log and the health reports.

Things that explain odd behaviour but cause no error themselves: updates that
do not arrive, code that is not what its version says, too little power.
"""
import subprocess
import time
from pathlib import Path
from typing import Optional

from .update_status import NEEDS_SOLOIST_FILE, STATUS_FILE, _read, needs_soloist

_REPO_DIR = Path(__file__).resolve().parent.parent


def _run(*command: str, ok=(0,)) -> Optional[subprocess.CompletedProcess]:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, cwd=_REPO_DIR)
    except (OSError, subprocess.SubprocessError):
        return None
    return result if result.returncode in ok else None


def update_state(path: Path = STATUS_FILE, needs_file: Path = NEEDS_SOLOIST_FILE,
                 now: Optional[float] = None) -> dict:
    """How the last update run ended, and how long ago one last worked."""
    state = {'update_result': 'never ran', 'update_waits_for_soloist': needs_soloist(needs_file)}
    try:
        fields = _read(path)
    except OSError:
        return state
    state['update_result'] = fields.get('result') or 'unknown'
    try:
        now = time.time() if now is None else now
        state['days_since_update_ok'] = round((now - float(fields['last_ok'])) / 86400, 1)
    except (KeyError, ValueError):
        pass                             # it never worked
    return state


def code_changed() -> Optional[bool]:
    """True when the code differs from the version it says it is."""
    result = _run('git', 'diff', '--quiet', 'HEAD', ok=(0, 1))
    return None if result is None else result.returncode == 1


def power_state() -> dict:
    """Whether the Pi got too little power, now and since it was switched on."""
    result = _run('vcgencmd', 'get_throttled')
    try:
        bits = int(result.stdout.strip().split('=')[1], 16)
    except (AttributeError, IndexError, ValueError):
        return {}
    return {'low_power_now': bool(bits & 0x1), 'low_power_since_boot': bool(bits & 0x10000)}


def speaker_state() -> dict:
    state = {**update_state(), **power_state()}
    changed = code_changed()
    if changed is not None:
        state['code_changed'] = changed
    return state
