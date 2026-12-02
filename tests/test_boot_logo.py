"""The boot logo stays up until the app has drawn (mello/ui/boot_logo.py)."""
import subprocess

from mello.ui import boot_logo


def _record(monkeypatch, tmp_path, running=True):
    pid = tmp_path / 'pid'
    if running:
        pid.write_text('123')
    monkeypatch.setattr(boot_logo, 'PLYMOUTH_PID', pid)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, '', '')
    monkeypatch.setattr(boot_logo.subprocess, 'run', fake_run)
    return calls


def test_plymouth_lets_go_of_the_screen_but_keeps_the_logo(monkeypatch, tmp_path):
    calls = _record(monkeypatch, tmp_path)
    boot_logo.let_go()
    boot_logo.finish()
    assert calls == [
        ['sudo', '-n', '/usr/bin/plymouth', 'deactivate'],
        ['sudo', '-n', '/usr/bin/plymouth', 'quit', '--retain-splash'],
    ]


def test_screen_error_gets_the_console_back(monkeypatch, tmp_path):
    calls = _record(monkeypatch, tmp_path)
    boot_logo.finish(keep_picture=False)
    assert calls == [['sudo', '-n', '/usr/bin/plymouth', 'quit']]


def test_app_restart_without_plymouth_does_nothing(monkeypatch, tmp_path):
    calls = _record(monkeypatch, tmp_path, running=False)
    boot_logo.let_go()
    boot_logo.finish()
    assert calls == []


def test_a_failing_plymouth_never_stops_the_app(monkeypatch, tmp_path):
    _record(monkeypatch, tmp_path)

    def broken(cmd, **kwargs):
        raise OSError('no sudo')
    monkeypatch.setattr(boot_logo.subprocess, 'run', broken)
    boot_logo.let_go()   # logs, does not raise


def test_screen_libraries_load_only_while_the_boot_screen_shows(monkeypatch, tmp_path):
    loaded = []
    monkeypatch.setattr(boot_logo.ctypes, 'CDLL', lambda path: loaded.append(path))
    monkeypatch.setattr(boot_logo.glob, 'glob', lambda pattern: [pattern])
    _record(monkeypatch, tmp_path, running=False)
    boot_logo.load_screen_libraries()
    assert loaded == []
    _record(monkeypatch, tmp_path, running=True)
    boot_logo.load_screen_libraries()
    assert len(loaded) == len(boot_logo.SCREEN_LIBRARIES)


def test_boot_bar_is_turned_like_the_rest_of_the_screen():
    from mello.config import ICONS_DIR
    from mello.ui.bitmaps import Bitmaps, BOOT_BAR_WIDTH, BOOT_BAR_HEIGHT
    bar = Bitmaps(ICONS_DIR).image(('bootbar', 950))
    assert bar.size == (BOOT_BAR_HEIGHT, BOOT_BAR_WIDTH)
