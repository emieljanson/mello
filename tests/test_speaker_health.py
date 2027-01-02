"""Speaker health reaches analytics, so one release can be compared with the next."""
import threading
import time
from types import SimpleNamespace

import pytest

from mello import crash_log
from mello.app import Mello, HEALTH_REPORT_EVERY
from mello.managers import analytics as analytics_module
from mello.models import NowPlaying
from mello.managers.wifi_keeper import WifiKeeper, OFFLINE_GRACE, signal_dbm


class _FakePosthog:
    def __init__(self, *args, **kwargs):
        self.events = []

    def capture(self, event, distinct_id=None, properties=None):
        self.events.append((event, properties or {}))

    def shutdown(self):
        return None


@pytest.fixture
def tracker(monkeypatch):
    monkeypatch.setattr(analytics_module, "HAS_POSTHOG", True)
    monkeypatch.setattr(analytics_module, "Posthog", _FakePosthog, raising=False)
    return analytics_module.UsageTracker(
        api_key="k", app_version="main@abc1234", engine="soloist", ui="slint")


def names(tracker):
    return [e for e, _ in tracker._posthog.events]


def last(tracker, event):
    return [p for e, p in tracker._posthog.events if e == event][-1]


# -- every event says which release it came from --------------------------

def test_every_event_carries_version_engine_and_ui(tracker):
    tracker.on_watchdog_tripped(61.4)
    props = last(tracker, "watchdog_tripped")
    assert props["app_version"] == "main@abc1234"
    assert props["engine"] == "soloist"
    assert props["ui"] == "slint"
    assert props["stall_seconds"] == 61


def test_app_started_sets_version_on_the_speaker(tracker):
    tracker.on_app_started(catalog_size=3)
    props = last(tracker, "app_started")
    assert props["$set"]["app_version"] == "main@abc1234"
    assert props["previous_run"] == "clean"
    assert names(tracker) == ["app_started"]


def test_disabled_tracker_sends_nothing():
    tracker = analytics_module.UsageTracker(api_key="")
    tracker.on_engine_restarted(70, ok=True)
    tracker.on_wifi_restored(30, 1)
    tracker.on_bluetooth_disconnected(10, False, False)
    tracker.on_health({})


# -- crashes ------------------------------------------------------------

def test_crash_of_the_previous_run_is_sent_at_start(tracker):
    tracker.on_app_started(previous_run={"ended": "app_crashed", "froze": True, "dump": "hang"})
    assert names(tracker) == ["app_started", "unclean_shutdown", "main_loop_froze"]
    assert last(tracker, "unclean_shutdown")["cause"] == "app_crashed"
    assert last(tracker, "main_loop_froze")["cause"] == "hang"


def test_power_loss_is_told_apart_from_a_crash(tracker):
    tracker.on_app_started(previous_run={"ended": "power_lost", "froze": False})
    assert last(tracker, "unclean_shutdown")["cause"] == "power_lost"
    assert "main_loop_froze" not in names(tracker)


@pytest.fixture
def clear_thread_listener():
    yield
    crash_log.on_thread_error = None


def test_crash_log_says_how_the_previous_run_ended(tmp_path):
    assert crash_log.report_previous_run(tmp_path)["ended"] == "clean"
    crash_log.mark_clean_exit(tmp_path)
    assert crash_log.report_previous_run(tmp_path)["ended"] == "clean"
    # not stopped cleanly, no reboot since: the app died
    assert crash_log.report_previous_run(tmp_path, boot_time=lambda: 0.0)["ended"] == "app_crashed"
    # booted after the run started: the plug was pulled
    result = crash_log.report_previous_run(tmp_path, boot_time=lambda: time.time() + 5)
    assert result["ended"] == "power_lost"


def test_crash_log_tells_a_hang_from_a_hard_crash(tmp_path):
    crash = tmp_path / "crash.log"
    crash.write_text("--- Mello started x\nTimeout (0:00:30)!\nThread 0x1 (most recent call first):\n")
    result = crash_log.report_previous_run(tmp_path)
    assert result["froze"] is True and result["dump"] == "hang"
    crash.write_text("--- Mello started x\nFatal Python error: Segmentation fault\n")
    assert crash_log.report_previous_run(tmp_path)["dump"] == "fatal"
    crash.write_text("--- Mello started x\n")
    assert crash_log.report_previous_run(tmp_path)["froze"] is False


def test_a_slow_stop_is_not_reported_as_a_frozen_speaker(tmp_path, tracker):
    """Seen on .203 (2026-11-18): offline, stopping waited 4 s on analytics,
    the stop dump fired, and the next start sent main_loop_froze/hang."""
    crash = tmp_path / "crash.log"
    crash.write_text("--- Mello started x\nTimeout (0:00:03)!\nThread 0x1 (most recent call first):\n")
    result = crash_log.report_previous_run(tmp_path)
    assert result["froze"] is False and result["slow_stop"] is True
    tracker.on_app_started(previous_run=result)
    assert "main_loop_froze" not in names(tracker)
    assert "slow_stop" in names(tracker)


def test_stopping_does_not_wait_on_analytics_that_cannot_send(monkeypatch, tracker):
    release = threading.Event()
    monkeypatch.setattr(tracker._posthog, "shutdown", lambda: release.wait(10))
    monkeypatch.setattr(analytics_module, "FLUSH_TIMEOUT", 0.2)
    started = time.monotonic()
    tracker.on_shutdown()
    release.set()
    assert time.monotonic() - started < 1.0


def test_thread_that_dies_is_reported(clear_thread_listener):
    seen = []
    crash_log.on_thread_error = lambda name, kind: seen.append((name, kind))

    def boom():
        raise ValueError("x")

    saved = threading.excepthook
    threading.excepthook = crash_log._log_uncaught_in_thread
    try:
        t = threading.Thread(target=boom, name="status-poll")
        t.start()
        t.join()
    finally:
        threading.excepthook = saved
    assert seen == [("status-poll", "ValueError")]


# -- WiFi ---------------------------------------------------------------

def test_wifi_drop_is_reported_when_the_speaker_is_back():
    world = SimpleNamespace(now=1000.0, online=True, busy=False)
    restored = []

    def join():
        world.online = True
        return ''

    keeper = WifiKeeper(
        is_online=lambda: world.online, is_busy=lambda: world.busy,
        saved=lambda: ['Home'], join=join, clock=lambda: world.now,
        link_summary=lambda: 'ap aa:bb, signal -71 dBm, freq 2412',
        on_restored=lambda *a: restored.append(a),
    )
    world.online = False
    keeper.check()
    world.now += OFFLINE_GRACE + 1
    keeper.check()          # Mello steps in and rejoins
    world.now += 15
    keeper.check()
    assert restored == [(OFFLINE_GRACE + 16, 1, -71)]

    # a short drop NetworkManager fixed by itself
    world.online = False
    keeper.check()
    world.now += 5
    world.online = True
    keeper.check()
    assert restored[-1] == (5, 0, -71)


def test_going_offline_for_wifi_setup_is_not_a_drop():
    world = SimpleNamespace(now=1000.0, online=False, busy=True)
    restored = []
    keeper = WifiKeeper(
        is_online=lambda: world.online, is_busy=lambda: world.busy,
        saved=lambda: ['Home'], join=lambda: 'no', clock=lambda: world.now,
        link_summary=lambda: 'not connected',
        on_restored=lambda *a: restored.append(a),
    )
    keeper.check()
    world.now += 60
    world.online, world.busy = True, False
    keeper.check()
    assert restored == []


def test_signal_is_read_from_the_link_line():
    assert signal_dbm('ap aa:bb, signal -60 dBm, freq 2412') == -60
    assert signal_dbm('not connected') is None


# -- Bluetooth and the health snapshot, seen from the app ------------------

def _app(tracker):
    app = Mello.__new__(Mello)
    app.tracker = tracker
    app.bluetooth = SimpleNamespace(connected_device=None)
    app.setup_menu = SimpleNamespace(is_open=False)
    app._now_playing_lock = threading.Lock()
    app._now_playing = SimpleNamespace(playing=True)
    app._next_health_report = time.monotonic() + HEALTH_REPORT_EVERY
    app._next_state_report = time.monotonic() + HEALTH_REPORT_EVERY
    app._next_state_event = 0.0
    app.settings = SimpleNamespace(auto_pause_minutes=30)
    app.catalog_manager = SimpleNamespace(items=[1, 2])
    return app


def test_headphone_coming_and_going_is_reported(tracker):
    app = _app(tracker)
    app._report_health_changes()
    assert names(tracker) == []
    app.bluetooth.connected_device = SimpleNamespace(mac="AA")
    app._report_health_changes()
    app._report_health_changes()
    assert names(tracker) == ["bluetooth_connected"]
    app.bluetooth.connected_device = None
    app._report_health_changes()
    props = last(tracker, "bluetooth_disconnected")
    assert props["while_playing"] is True
    assert props["from_menu"] is False


def test_health_snapshot_is_sent_every_few_hours(tracker, monkeypatch):
    sent = []
    monkeypatch.setattr("mello.app_parts.diagnostics.run_async", lambda fn: sent.append(fn))
    app = _app(tracker)
    app._report_health_changes()
    assert sent == []
    app._next_health_report = 0
    app._report_health_changes()
    assert len(sent) == 1
    sent[0]()
    assert "app_uptime_hours" in last(tracker, "device_health")


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(analytics_module.time, 'monotonic', lambda: now[0])
    return now


def test_speaker_state_is_logged_every_hour_and_sent_every_six(tracker, clock, monkeypatch, caplog):
    monkeypatch.setattr("mello.app_parts.diagnostics.run_async", lambda fn: fn())
    monkeypatch.setattr("mello.app_parts.diagnostics.speaker_state", lambda: {'update_result': 'ok'})
    caplog.set_level('INFO')
    app = _app(tracker)
    app._next_health_report = float('inf')
    app._next_state_report = clock[0] + 60
    app._report_health_changes()
    assert "SPEAKER" not in caplog.text
    clock[0] += 60
    for _ in range(7 * 60):              # every minute for just under 7 hours
        app._report_health_changes()
        clock[0] += 60
    assert caplog.text.count("SPEAKER | update_result=ok") == 7
    assert "items=2" in caplog.text
    assert names(tracker) == ["speaker_state"] * 2
    assert last(tracker, "speaker_state")["update_result"] == "ok"


# -- loading is not pausing -------------------------------------------------

def _play(tracker, clock, *steps):
    for seconds, state, track in steps:
        tracker.update(NowPlaying(playing=state == 'playing', paused=state == 'paused', stopped=False,
                                  context_uri='spotify:album:a', track_name=track))
        clock[0] += seconds


def test_a_song_that_loads_does_not_end_the_session(tracker, clock):
    _play(tracker, clock, (100, 'playing', 'a'), (1, 'loading', 'b'), (50, 'playing', 'b'), (1, 'paused', 'b'))
    assert names(tracker) == ['session_start', 'session_end']
    assert last(tracker, 'session_end')['duration_seconds'] == 151


def test_long_silence_while_listening_is_reported(tracker, clock):
    _play(tracker, clock, (100, 'playing', 'a'), (8, 'loading', 'b'), (1, 'playing', 'b'))
    props = last(tracker, 'playback_waited')
    assert (props['seconds'], props['music_came'], props['while_listening']) == (8.0, True, True)


def test_music_that_never_came_is_reported(tracker, clock):
    _play(tracker, clock, (1, 'paused', 'a'), (12, 'loading', 'a'), (1, 'paused', 'a'))
    props = last(tracker, 'playback_waited')
    assert (props['seconds'], props['music_came'], props['while_listening']) == (12.0, False, False)


def test_silence_is_in_the_log_also_without_analytics(clock, caplog):
    _play(analytics_module.UsageTracker(api_key=''), clock, (5, 'loading', 'a'), (1, 'playing', 'a'))
    assert 'SILENCE | 5.0s of loading, then music' in caplog.text


# -- which speakers could lose Pygame --------------------------------------

def test_every_event_says_the_cpu_architecture(tracker, monkeypatch):
    monkeypatch.setattr(analytics_module, "pi_model", lambda: "Raspberry Pi 3 Model B")
    tracker.on_app_started()
    props = last(tracker, "app_started")
    assert props["arch"]
    assert props["$set"]["arch"] == props["arch"]
    assert props["$set"]["pi_model"] == "Raspberry Pi 3 Model B"


def test_slint_that_cannot_load_is_reported(tracker, monkeypatch):
    """Without Slint there is no Mello screen: main shows a message and reports why."""
    import mello.main as main_module
    from mello.app import ScreenUnavailable
    import mello.managers as managers

    sent = []
    monkeypatch.setattr(managers, "Settings", lambda: SimpleNamespace(share_usage_data=True))
    monkeypatch.setattr(managers, "UsageTracker", lambda **kw: tracker)
    monkeypatch.setattr(tracker, "flush", lambda: sent.append("flushed"))
    error = ScreenUnavailable("no wheel for armv7l")
    error.__cause__ = ImportError("no wheel for armv7l")
    main_module._report_screen_error(main_module.logging.getLogger("t"), error)
    props = last(tracker, "slint_fallback")
    assert "armv7l" in props["error"] and props["error"].startswith("ImportError")
    assert props["fallback"] == "screen_message"
    assert sent == ["flushed"]
    long_path = '/root/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/winit-0.30.13/src/x.rs:1'
    main_module._report_screen_error(main_module.logging.getLogger("t"),
                                     ScreenUnavailable(f"os error at {long_path}: no seat"))
    assert last(tracker, "slint_fallback")["error"].endswith("os error at winit-0.30.13/src/x.rs:1: no seat")


# -- the same song over and over ------------------------------------------

def _play_through(tracker, uri, times, context='spotify:album:a', duration=60_000):
    for _ in range(times):
        for position in (500, 20_000, 40_000, duration - 800):
            tracker.update(NowPlaying(playing=True, stopped=False, context_uri=context, track_uri=uri,
                                      track_name=uri, position=position, duration=duration))


def test_song_three_times_in_a_row_is_reported_once(tracker):
    tracker.tracks_known = lambda uri: 12
    _play_through(tracker, 't1', 2)
    assert 'song_repeated' not in names(tracker)
    _play_through(tracker, 't1', 4)
    assert names(tracker).count('song_repeated') == 1
    assert last(tracker, 'song_repeated')['tracks_known'] == 12
    assert last(tracker, 'song_repeated')['content_type'] == 'album'


def test_album_going_round_and_going_back_are_no_repeats(tracker):
    for _ in range(4):
        _play_through(tracker, 't1', 1)
        _play_through(tracker, 't2', 1)
    for _ in range(5):   # back to the start halfway: the child wants it again
        for position in (500, 30_000):
            tracker.update(NowPlaying(playing=True, stopped=False, context_uri='spotify:album:a',
                                      track_uri='t3', position=position, duration=60_000))
    assert 'song_repeated' not in names(tracker)


def test_repeat_survives_loading_between_plays(tracker):
    for _ in range(3):
        _play_through(tracker, 't1', 1)
        tracker.update(NowPlaying(stopped=False, context_uri='spotify:album:a', track_uri='t1'))
    assert last(tracker, 'song_repeated')['tracks_known'] is None


def test_tracks_known_comes_from_the_saved_order():
    from mello.api.play_orders import PlayOrders
    orders = PlayOrders()
    orders.put('spotify:album:a', ['spotify:track:1', 'spotify:track:2'])
    app = SimpleNamespace(api=SimpleNamespace(play_orders=orders))
    assert Mello._tracks_known(app, 'spotify:album:a') == 2
    assert Mello._tracks_known(app, 'spotify:album:b') is None
    assert Mello._tracks_known(SimpleNamespace(api=object()), 'spotify:album:a') is None


def test_played_again_after_a_pause_is_no_repeat(tracker):
    for _ in range(4):
        _play_through(tracker, 't1', 1)
        tracker.update(NowPlaying(paused=True, stopped=False, context_uri='spotify:album:a', track_uri='t1'))
    assert 'song_repeated' not in names(tracker)


def test_repeated_episode_says_it_is_a_show(tracker):
    _play_through(tracker, 'e1', 3, context='spotify:show:s')
    assert last(tracker, 'song_repeated')['content_type'] == 'show'
