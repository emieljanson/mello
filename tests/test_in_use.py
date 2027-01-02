"""An update waits until nobody listens (mello/in_use.py, pi/wait-until-quiet.sh)."""
import os
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mello import in_use
from mello.app import Mello
from mello.models import NowPlaying

SCRIPT = Path(__file__).resolve().parents[1] / 'pi' / 'wait-until-quiet.sh'


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    monkeypatch.setattr(in_use, '_last_mark', float('-inf'))
    return tmp_path


# -- the app says so -------------------------------------------------------

def _app(now_playing, touched_ago, pending=False):
    return SimpleNamespace(now_playing=now_playing, playback=SimpleNamespace(has_pending_play=pending),
                           _last_touch_at=time.monotonic() - touched_ago)


@pytest.mark.parametrize('now_playing, touched_ago, expected', [
    (NowPlaying(playing=True, stopped=False), 9999, True),
    (NowPlaying(stopped=False, context_uri='spotify:album:a'), 9999, True),   # loading
    (NowPlaying(), 5, True),
    (NowPlaying(), 9999, False),
    (NowPlaying(paused=True, stopped=False, context_uri='spotify:album:a'), 9999, False),
])
def test_in_use_while_playing_loading_or_just_touched(runtime, now_playing, touched_ago, expected):
    Mello._note_in_use(_app(now_playing, touched_ago))
    assert (runtime / in_use.FILE_NAME).exists() is expected


def test_in_use_while_an_album_is_being_started(runtime):
    Mello._note_in_use(_app(NowPlaying(), 9999, pending=True))
    assert (runtime / in_use.FILE_NAME).exists()


def test_the_touch_that_wakes_the_screen_counts(runtime):
    app = MagicMock()
    Mello._wake_from_sleep(app, 'evdev_touch')
    assert (runtime / in_use.FILE_NAME).exists()


def test_the_file_changes_now_and_then_not_every_frame(runtime):
    path = runtime / in_use.FILE_NAME
    in_use.mark(now=100.0)
    first = path.read_text()
    in_use.mark(now=101.0)
    assert path.read_text() == first
    in_use.mark(now=100.0 + in_use.MARK_EVERY)
    assert path.read_text() != first


def test_no_runtime_dir_is_no_problem(monkeypatch):
    monkeypatch.setattr(in_use, '_last_mark', float('-inf'))
    monkeypatch.delenv('XDG_RUNTIME_DIR', raising=False)
    in_use.mark()
    monkeypatch.setattr(in_use, '_last_mark', float('-inf'))
    monkeypatch.setenv('XDG_RUNTIME_DIR', '/does/not/exist')
    in_use.mark()


# -- the update waits for it -----------------------------------------------

def _start(tmp_path, quiet=2, max_wait=30):
    return subprocess.Popen(
        ['bash', str(SCRIPT)], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, 'HOME': str(tmp_path), 'XDG_RUNTIME_DIR': str(tmp_path),
             'MELLO_QUIET_FOR': str(quiet), 'MELLO_QUIET_MAX_WAIT': str(max_wait),
             'MELLO_QUIET_CHECK_EVERY': '0.2'})


def _keep_playing(path, seconds):
    def run():
        end, n = time.monotonic() + seconds, 0
        while time.monotonic() < end:
            n += 1
            path.write_text(f'{n}\n')
            time.sleep(0.3)
    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_quiet_speaker_updates_soon(tmp_path):
    (tmp_path / in_use.FILE_NAME).write_text('old\n')   # played before, not any more
    started = time.monotonic()
    waiting = _start(tmp_path)
    out, _ = waiting.communicate(timeout=20)
    assert waiting.returncode == 0
    assert time.monotonic() - started < 6
    assert out == ''
    assert not (tmp_path / '.mello-update-cut-short').exists()


def test_update_waits_for_the_music_to_stop(tmp_path):
    started = time.monotonic()
    player = _keep_playing(tmp_path / in_use.FILE_NAME, 5)
    waiting = _start(tmp_path)
    out, _ = waiting.communicate(timeout=30)
    player.join()
    assert waiting.returncode == 0
    assert time.monotonic() - started >= 5.9
    assert out.count('the update waits') == 1


def test_update_does_not_wait_forever(tmp_path):
    player = _keep_playing(tmp_path / in_use.FILE_NAME, 8)
    waiting = _start(tmp_path, quiet=5, max_wait=3)
    out, _ = waiting.communicate(timeout=20)
    assert waiting.returncode == 0 and 'updating anyway' in out
    assert player.is_alive()
    player.join()


def test_speaker_that_is_always_unplugged_first_still_updates(tmp_path):
    for _ in range(3):
        waiting = _start(tmp_path, quiet=30)
        time.sleep(0.6)
        waiting.kill()    # unplugged
        waiting.communicate()
    started = time.monotonic()
    out, _ = _start(tmp_path, quiet=30).communicate(timeout=10)
    assert time.monotonic() - started < 3 and 'Not waiting' in out
    # and the next one waits again
    assert not (tmp_path / '.mello-update-cut-short').exists()


def test_broken_counter_does_not_stop_the_update(tmp_path):
    (tmp_path / '.mello-update-cut-short').write_text('x1\n')
    waiting = _start(tmp_path, quiet=1)
    waiting.communicate(timeout=20)
    assert waiting.returncode == 0
