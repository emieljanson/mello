"""A song that is still loading is not a paused one.

Seen on the daily speaker (2026-12-26): after "next" the new song took 3-17 s
to load. The button showed "play" meanwhile, and tapping it started the
playlist at its saved place: back to the song before.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

import pytest

from mello.api.catalog import CatalogManager
from mello.models import NowPlaying, PlayerStatus
from test_app_focus_sync import playback_app, _report_status  # noqa: F401 (fixture)
from test_direct_play import ALBUM, PLAYLIST, TRACKS, setup
from test_soloist_api import entity, playback_state


def _status(track, **state):
    return {'stopped': False, 'paused': False, 'buffering': False, 'repeat_context': True,
            'context_uri': 'spotify:album:a', 'track': {'uri': track, 'name': track}, **state}


def _with_catalog(app, tmp_path):
    catalog = CatalogManager(tmp_path / 'catalog.json', tmp_path / 'images')
    app.playback.catalog_manager = catalog
    return catalog


def test_tap_while_the_next_song_loads_pauses_and_stays_on_it(playback_app, tmp_path):
    app = playback_app
    catalog = _with_catalog(app, tmp_path)
    catalog.save_progress('spotify:album:a', 'spotify:track:old', 1000, 'Old', '')
    _report_status(app, _status('spotify:track:new', buffering=True))
    assert app.now_playing.buffering

    app._toggle_play()
    assert app.api.plays == []                         # not started again
    assert app.playback.pause_intent_active
    assert catalog.get_progress('spotify:album:a')['uri'] == 'spotify:track:new'

    app._toggle_play()                                 # again, before Spotify confirmed the pause
    assert app.api.plays == ['spotify:album:a']
    assert catalog.get_progress('spotify:album:a')['uri'] == 'spotify:track:new'


def test_swiping_away_while_a_song_loads_stops_it(playback_app):
    app = playback_app
    paused = []
    app.api.pause = lambda: paused.append(1)
    app.catalog_manager.items[0].uri = 'spotify:album:a'
    _report_status(app, _status('spotify:track:new', buffering=True))
    app._snap_to(1)
    assert paused == [1]
    app.volume.mute.assert_called()


def test_buffering_is_neither_paused_nor_stopped():
    assert NowPlaying(stopped=False, context_uri='x').buffering
    assert not NowPlaying(stopped=False, paused=True, context_uri='x').buffering
    assert not NowPlaying(stopped=False, playing=True, context_uri='x').buffering
    assert not NowPlaying().buffering


def test_a_slow_start_is_not_called_failed(playback_app):
    app = playback_app
    item = app.catalog_manager.items[0]
    app._requested_focus_uri = item.uri
    app._requested_focus_epoch = app._focus_epoch
    app._requested_focus_since = time.monotonic() - 20
    _report_status(app, _status('spotify:track:new', buffering=True))
    app._update_focus_playback(item)
    app._show_toast.assert_not_called()
    app._requested_focus_since = time.monotonic() - 41
    app._update_focus_playback(item)
    app._show_toast.assert_called_once()


def test_nothing_happening_still_fails_after_12_seconds(playback_app):
    app = playback_app
    item = app.catalog_manager.items[0]
    app._requested_focus_uri = item.uri
    app._requested_focus_epoch = app._focus_epoch
    app._requested_focus_since = time.monotonic() - 13
    _report_status(app, {'stopped': True, 'track': None})
    app._update_focus_playback(item)
    app._show_toast.assert_called_once()


def _direct():
    api, daemon, store = setup()
    store.put(ALBUM, TRACKS, names={t: f'Name {t}' for t in TRACKS})
    api.play(ALBUM, skip_to_uri=TRACKS[1])
    assert api.status()['context_uri'] == ALBUM
    return api, daemon, store


def test_the_track_asked_for_is_known_before_spotify_names_it():
    api, daemon, _ = _direct()
    with api._state_lock:
        api._step_to_unlocked(2)                       # next was sent
    event = playback_state(status='buffering', position_ms=0, repeat='track')
    event['context'] = entity(TRACKS[2], 'Ctx')
    event['item'] = None
    api._handle_event(event)
    status = PlayerStatus.from_dict(api.status())
    assert (status.context_uri, status.track_uri, status.track_name) == (ALBUM, TRACKS[2], f'Name {TRACKS[2]}')
    assert not status.playing


def test_right_after_next_the_old_track_is_no_longer_reported():
    """Pausing in that moment saved the old track as the place to go on from."""
    api, daemon, _ = _direct()
    with api._state_lock:
        api._step_to_unlocked(2)                       # next was sent, no answer yet
    api._handle_event(daemon.snapshot())               # late news about the old track
    status = PlayerStatus.from_dict(api.status())
    assert (status.track_uri, status.playing) == (TRACKS[2], False)
    daemon.item, daemon.status = TRACKS[2], 'playing'
    api._handle_event(daemon.snapshot())
    assert PlayerStatus.from_dict(api.status()).playing


def test_pausing_right_after_next_goes_on_with_the_next_track():
    """Tapped within the 0.35 s that quick taps are counted in."""
    api, daemon, _ = _direct()
    api.next()
    api.abort_play()
    api.pause()
    status = PlayerStatus.from_dict(api.status())
    assert (status.track_uri, status.paused) == (TRACKS[2], True)
    api.resume()
    assert daemon.item == TRACKS[2]


def test_leaving_an_album_never_shows_its_track_as_something_new():
    """The app took it for a new single and added its cover to the row."""
    api, daemon, _ = _direct()
    seen = []
    api.on_update = lambda: seen.append((api.status() or {}).get('context_uri'))
    with api._state_lock:
        api._end_direct_unlocked()                     # what play() does first
    api._handle_event(daemon.snapshot())               # Spotify is still on the old track
    assert seen and set(seen) == {ALBUM}
    assert api.context_uri == ALBUM
    api.play(PLAYLIST)
    assert api.status()['context_uri'] == PLAYLIST


def test_that_track_picked_by_itself_is_shown_by_itself():
    api, daemon, _ = _direct()
    api.play(TRACKS[1])
    assert api.status()['context_uri'] == TRACKS[1]


def test_title_of_a_loading_song():
    from mello.models import CatalogItem
    from mello.ui.renderer import Renderer
    item = CatalogItem(id='1', uri='x', name='Het Klokhuis',
                       current_track={'uri': 'old', 'name': 'Old episode'})

    def title(**np):
        return Renderer._get_track_key(item, NowPlaying(stopped=False, context_uri='x', **np), False, None, None, False)
    assert title(track_uri='new', track_name='New episode') == ('New episode', '')
    assert title(track_uri='new') == ('Het Klokhuis', '')      # name not known yet
    assert title() == ('Old episode', '')                      # which one is not known


def _skips(app, monkeypatch):
    """Next/previous reach the player at once, and are written down."""
    import mello.app_parts.focus_playback as module
    monkeypatch.setattr(module, 'run_async', lambda fn, *args: fn(*args))
    sent = []
    app.api.next = lambda: sent.append('next') or True
    app.api.prev = lambda: sent.append('prev') or True
    app.api.resume = lambda: sent.append('resume') or True
    app.catalog_manager.items[0].uri = 'spotify:album:a'
    return sent


def test_next_after_pause_is_heard(playback_app, monkeypatch):
    """The next song played, but the speaker stayed muted until two more taps."""
    app = playback_app
    sent = _skips(app, monkeypatch)
    _report_status(app, _status('spotify:track:1'))
    app._toggle_play()
    _report_status(app, _status('spotify:track:1', paused=True))
    app.api.next = lambda: _report_status(app, _status('spotify:track:2')) or sent.append('next') or True
    app._skip_track(app.api.next)
    assert sent == ['next']
    assert not app._manual_pause_lock and not app.playback.pause_intent_active
    app.volume.unmute.reset_mock()
    app._sync_to_playing()
    app.volume.unmute.assert_called()


def test_previous_after_pause_plays_when_it_only_goes_back_to_the_start(playback_app, monkeypatch):
    app = playback_app
    sent = _skips(app, monkeypatch)
    _report_status(app, _status('spotify:track:1', paused=True))
    app._skip_track(app.api.prev)
    assert sent == ['prev', 'resume']


def test_next_while_the_album_starts_is_not_lost(playback_app, monkeypatch):
    app = playback_app
    sent = _skips(app, monkeypatch)
    item = app.catalog_manager.items[0]
    app.playback._playing_uri = item.uri                # the start is on its way
    app._skip_track(app.api.next)
    app._skip_track(app.api.next)
    _report_status(app, _status('spotify:track:1', buffering=True))
    app._send_waiting_skips(item)
    assert sent == []
    app.playback._playing_uri = None
    _report_status(app, _status('spotify:track:1'))
    app._send_waiting_skips(item)
    app._send_waiting_skips(item)
    assert sent == ['next', 'next']


def test_next_while_starting_is_dropped_after_a_swipe(playback_app, monkeypatch):
    app = playback_app
    sent = _skips(app, monkeypatch)
    app.playback._playing_uri = app.catalog_manager.items[0].uri
    app._skip_track(app.api.next)
    app._send_waiting_skips(app.catalog_manager.items[1])
    assert app._waiting_skips is None and sent == []


def test_next_after_pausing_an_album_that_was_still_starting_starts_it(playback_app, monkeypatch):
    app = playback_app
    sent = _skips(app, monkeypatch)
    app._manual_pause_lock = True
    _report_status(app, {'stopped': False, 'paused': True, 'context_uri': None, 'track': None})
    app._skip_track(app.api.next)
    assert app.api.plays == ['spotify:album:a'] and sent == []
    _report_status(app, _status('spotify:track:1'))
    app._send_waiting_skips(app.catalog_manager.items[0])
    assert sent == ['next']


def test_waiting_next_is_dropped_when_spotify_moves_to_another_device(playback_app, monkeypatch):
    app = playback_app
    _skips(app, monkeypatch)
    app.playback._playing_uri = app.catalog_manager.items[0].uri
    app._skip_track(app.api.next)
    assert app._waiting_skips
    app._on_spotify_inactive()
    app._apply_spotify_inactive()
    assert app._waiting_skips is None


def test_the_old_song_is_silent_as_soon_as_next_is_tapped(playback_app, monkeypatch):
    """It sounded on for 0.8 s under the new title."""
    app = playback_app
    _skips(app, monkeypatch)
    _report_status(app, _status('spotify:track:1'))
    app._sync_to_playing()
    app.volume.mute.assert_not_called()
    app._skip_track(app.api.next)
    _report_status(app, _status('spotify:track:2', buffering=True))
    app.volume.unmute.reset_mock()
    app._sync_to_playing()
    app.volume.mute.assert_called_once()
    app.volume.unmute.assert_not_called()
    _report_status(app, _status('spotify:track:2'))
    app._sync_to_playing()
    app.volume.unmute.assert_called()


def test_a_song_change_nobody_tapped_for_is_not_muted(playback_app):
    """Audiobook parts follow each other without a gap."""
    app = playback_app
    app.catalog_manager.items[0].uri = 'spotify:album:a'
    _report_status(app, _status('spotify:track:2', buffering=True))
    app._sync_to_playing()
    app.volume.mute.assert_not_called()


def test_next_counts_as_loading_until_the_new_song_is_there():
    api, daemon, _ = _direct()
    api.next()
    status = PlayerStatus.from_dict(api.status())
    assert (status.track_uri, status.playing) == (TRACKS[2], False)
    api.prev()                                         # back again before it was sent
    status = PlayerStatus.from_dict(api.status())
    assert (status.track_uri, status.playing) == (TRACKS[1], True)


def test_next_at_the_last_known_episode_moves_on_one_not_two():
    """A show that Spotify starts past the last known episode skipped one."""
    import mello.api.soloist as module
    from test_direct_play import EPISODES, SHOW, wait_until
    api, daemon, store = setup(show_starts_at=3)       # Spotify starts at episode 4
    store.put(SHOW, EPISODES[:3], complete=False)
    api._play_direct(SHOW, EPISODES[:3], 2, False, api._play_epoch, False)
    assert api.next() is True
    assert wait_until(lambda: SHOW in daemon.plays and daemon.item == EPISODES[3])
    time.sleep(module._STEP_SETTLE_S + 0.3)
    assert daemon.item == EPISODES[3]


def test_an_episode_the_show_no_longer_lists_is_followed_by_one_not_two(monkeypatch):
    """Het Klokhuis, 26 December: Spotify started at #4, Mello skipped on to #5."""
    from test_direct_play import EPISODES, SHOW, wait_until
    gone = 'spotify:episode:gone'
    api, daemon, store = setup(show_starts_at=3)
    api._play_direct(SHOW, [gone], 0, False, api._play_epoch, False)
    api.next()
    assert wait_until(lambda: daemon.item == EPISODES[3])
    time.sleep(0.4)
    assert daemon.item == EPISODES[3]
    assert 'skip_next' not in [m['command'] for m in api.sent]


def test_a_show_goes_round_after_its_last_episode():
    from test_direct_play import EPISODES, SHOW, wait_until
    api, daemon, store = setup()
    store.put(SHOW, EPISODES, complete=False)
    api._play_direct(SHOW, EPISODES, 5, False, api._play_epoch, False)
    api.next()
    assert wait_until(lambda: daemon.plays[-1] == EPISODES[0])


@pytest.mark.parametrize('starts_at', [0, 5])
def test_the_last_episode_is_not_played_again_to_find_the_end(starts_at, monkeypatch):
    """Het Klokhuis, 1 January: 12 s, and the episode that had ended came back."""
    import mello.api.soloist as module
    from test_direct_play import SHOW, wait_until
    monkeypatch.setattr(module, '_QUEUE_RETRY_S', 0.02)
    monkeypatch.setattr(module, '_QUEUE_SETTLE_S', 0.4)
    episodes = [f'spotify:episode:k{n}' for n in range(29)]
    api, daemon, store = setup(contexts={SHOW: episodes}, show_starts_at=starts_at)
    daemon.refuse = {'set_repeat_context'}             # the queue stops at the last episode
    store.put(SHOW, episodes, complete=False)
    api._play_direct(SHOW, episodes, 28, False, api._play_epoch, False)
    api.next()
    assert wait_until(lambda: daemon.plays[-1] == episodes[0])
    time.sleep(0.2)
    assert daemon.item == episodes[0]
    assert daemon.plays == [episodes[28], SHOW, episodes[0]]
    assert 'skip_next' not in [m['command'] for m in api.sent]


def test_a_full_queue_does_not_say_where_a_show_ends():
    from mello.api.soloist import _show_ends_with
    from test_direct_play import ALBUM, SHOW
    queue = [f'spotify:episode:k{n}' for n in range(81)]
    assert _show_ends_with(SHOW, queue[28], queue[:29])
    assert not _show_ends_with(SHOW, queue[27], queue[:29])   # something follows it
    assert not _show_ends_with(SHOW, queue[80], queue)        # as long as a queue gets
    assert not _show_ends_with(SHOW, queue[10], queue[:11])   # may be a first step
    assert not _show_ends_with(ALBUM, queue[28], queue[:29])
    assert not _show_ends_with(SHOW, queue[28], [])


def test_the_wifi_is_needed_while_a_song_is_picked_or_loads(playback_app):
    app = playback_app
    app._last_touch_at = float('-inf')
    _report_status(app, _status('spotify:track:1'))
    assert not app._is_picking_or_loading()
    _report_status(app, _status('spotify:track:2', buffering=True))
    assert app._is_picking_or_loading()
    _report_status(app, _status('spotify:track:2'))
    app._last_touch_at = time.monotonic()
    assert app._is_picking_or_loading()
