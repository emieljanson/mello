import sys
import types
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from mello.app import Mello
from mello.models import NowPlaying


@pytest.fixture(autouse=True)
def _soloist_set_up(monkeypatch):
    monkeypatch.setattr('mello.app_parts.spotify_sync.SPOTIFY_ENGINE', 'soloist')


def _make_app():
    app = Mello.__new__(Mello)
    app.mock_mode = False
    app._status_failure_started_at = 100.0
    app._last_engine_restart_at = 0.0
    app._connection_fail_count = 20
    app._show_toast = MagicMock()
    app._poll_wake_event = MagicMock()
    app.tracker = MagicMock()
    return app


def _make_refresh_app():
    app = _make_app()
    app.api = MagicMock()
    app.api.status.return_value = None
    app.api.is_connected.return_value = True
    app._connected_lock = MagicMock()
    app._now_playing_lock = MagicMock()
    app._now_playing = NowPlaying()
    app._connected = True
    app._connection_grace_threshold = 3
    app._status_unknown = False
    app._last_status_unknown_log = 0.0
    return app


@patch('mello.app_parts.spotify_sync.subprocess.run')
@patch('mello.app_parts.spotify_sync.time')
def test_reachable_but_unusable_status_restarts_after_sustained_failure(
    mock_time,
    mock_run,
):
    app = _make_refresh_app()
    app._status_failure_started_at = 0.0
    mock_time.monotonic.side_effect = [100.0, 161.0]
    mock_run.return_value = MagicMock(returncode=0, stderr='')

    app._refresh_status()
    app._refresh_status()

    mock_run.assert_called_once_with(
        ['sudo', 'systemctl', 'restart', 'mello-soloist'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_sustained_status_failure_restarts_the_engine(mock_run):
    app = _make_app()
    mock_run.return_value = MagicMock(returncode=0, stderr='')

    app._maybe_restart_engine(now=161.0)

    mock_run.assert_called_once_with(
        ['sudo', 'systemctl', 'restart', 'mello-soloist'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )
    app._show_toast.assert_called_once_with('Spotify herstellen...')
    app._poll_wake_event.set.assert_called_once()
    assert app._last_engine_restart_at == 161.0


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_short_status_failure_does_not_restart_librespot(mock_run):
    app = _make_app()

    app._maybe_restart_engine(now=159.0)

    mock_run.assert_not_called()
    app._show_toast.assert_not_called()


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_restart_cooldown_prevents_restart_loop(mock_run):
    app = _make_app()
    app._last_engine_restart_at = 150.0

    app._maybe_restart_engine(now=200.0)

    mock_run.assert_not_called()
    app._show_toast.assert_not_called()


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_failed_restart_obeys_cooldown_without_waking_poll(mock_run):
    app = _make_app()
    mock_run.return_value = MagicMock(returncode=1, stderr='permission denied')

    app._maybe_restart_engine(now=161.0)
    app._maybe_restart_engine(now=200.0)

    assert mock_run.call_count == 1
    app._poll_wake_event.set.assert_not_called()
    assert app._connection_fail_count == 20


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_timed_out_restart_obeys_cooldown(mock_run):
    app = _make_app()
    mock_run.side_effect = subprocess.TimeoutExpired('systemctl', 10)

    app._maybe_restart_engine(now=161.0)
    app._maybe_restart_engine(now=200.0)

    assert mock_run.call_count == 1
    app._poll_wake_event.set.assert_not_called()


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_restart_becomes_eligible_when_cooldown_expires(mock_run):
    app = _make_app()
    app._last_engine_restart_at = 150.0
    mock_run.return_value = MagicMock(returncode=0, stderr='')

    app._maybe_restart_engine(now=450.0)

    mock_run.assert_called_once()


@patch('mello.app_parts.spotify_sync.subprocess.run')
def test_a_mello_without_a_key_has_no_engine_to_restart(mock_run, monkeypatch):
    monkeypatch.setattr('mello.app_parts.spotify_sync.SPOTIFY_ENGINE', 'none')
    app = _make_app()
    app._maybe_restart_engine(now=1000.0)
    mock_run.assert_not_called()
