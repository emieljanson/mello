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
    app._requested_focus_since = time.time() - 20
    _report_status(app, _status('spotify:track:new', buffering=True))
    app._update_focus_playback(item)
    app._show_toast.assert_not_called()
    app._requested_focus_since = time.time() - 41
    app._update_focus_playback(item)
    app._show_toast.assert_called_once()


def test_nothing_happening_still_fails_after_12_seconds(playback_app):
    app = playback_app
    item = app.catalog_manager.items[0]
    app._requested_focus_uri = item.uri
    app._requested_focus_epoch = app._focus_epoch
    app._requested_focus_since = time.time() - 13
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
    api._direct.update(index=2, left=TRACKS[1])        # next was sent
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
    direct = api._direct
    direct.update(index=2, left=TRACKS[1])             # next was sent, no answer yet
    status = PlayerStatus.from_dict(api.status())
    assert (status.track_uri, status.playing) == (TRACKS[2], False)
    daemon.item, daemon.status = TRACKS[2], 'playing'
    api._handle_event(daemon.snapshot())
    assert PlayerStatus.from_dict(api.status()).playing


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
