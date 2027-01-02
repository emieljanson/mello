"""
The saved place per album (progress.json) must survive concurrent writers
and a damaged file.
"""
import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import mello.api.catalog as catalog_module
from mello.api.catalog import CatalogManager


def manager(tmp_path):
    return CatalogManager(
        tmp_path / 'catalog.json', tmp_path / 'images',
        progress_path=tmp_path / 'progress.json',
        get_progress_expiry=lambda: 96,
    )


def test_simultaneous_saves_for_different_albums_all_survive(tmp_path):
    catalog = manager(tmp_path)
    albums = [f'spotify:album:{n}' for n in range(12)]
    start = threading.Barrier(len(albums))

    def save(uri):
        start.wait()
        for position in range(0, 20000, 1000):
            catalog.save_progress(uri, 'spotify:track:t', position, 'Track', 'Artist')

    threads = [threading.Thread(target=save, args=(uri,)) for uri in albums]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    saved = json.loads((tmp_path / 'progress.json').read_text())
    assert sorted(saved) == sorted(albums)
    assert all(entry['position'] == 19000 for entry in saved.values())


def test_corrupt_progress_file_is_kept_aside_not_silently_replaced(tmp_path):
    catalog = manager(tmp_path)
    (tmp_path / 'progress.json').write_text('{"spotify:album:a": {"uri": "spotify:tr')

    catalog.save_progress('spotify:album:b', 'spotify:track:t', 5000, 'Track', 'Artist')

    assert 'spotify:album:b' in json.loads((tmp_path / 'progress.json').read_text())
    assert (tmp_path / 'progress.json.corrupt').exists()


@pytest.fixture
def clock(monkeypatch):
    """The catalog's clock, moved by hand."""
    class Clock:
        now = 1000.0
        time = staticmethod(catalog_module.time.time)

        def monotonic(self):
            return self.now

    fake = Clock()
    monkeypatch.setattr(catalog_module, 'time', fake)
    return fake


SONG = 'spotify:track:t'


def _save(catalog, clock, positions, every=10.0, track=SONG):
    """Save these positions (in seconds), one each `every` seconds."""
    result = None
    for position in positions:
        clock.now += every
        result = catalog.save_progress(SONG, track, position * 1000, 'Track', 'Artist')
    return result


def _place(catalog):
    return catalog.get_progress(SONG)['position'] // 1000


def test_a_song_that_started_again_is_resumed_in_its_second_round(tmp_path, clock):
    """Seen on 2 January: paused at 0:20, but 4:11 of 4:17 stayed saved."""
    catalog = manager(tmp_path)
    _save(catalog, clock, [231, 241, 251, 3, 13])
    _save(catalog, clock, [20], every=7)               # paused
    assert _place(catalog) == 20


def test_previous_goes_back_to_the_start_and_that_is_remembered(tmp_path, clock):
    """Seen on 31 December: nothing was saved until it was past the old place."""
    catalog = manager(tmp_path)
    assert _save(catalog, clock, [79, 9]) is False
    assert _save(catalog, clock, [19]) is True
    assert _place(catalog) == 19


@pytest.mark.parametrize('positions, every', [
    ([0, 0, 0, 0], 10.0),                              # stale: does not move
    ([0, 1, 2], 1.0),                                  # taps while it loads, before the seek
    ([0, 40], 1.0),                                    # jumps: not listened to
    ([0, 10], 90.0),                                   # the first one is long ago
])
def test_a_lower_position_nobody_listened_at_is_not_saved(tmp_path, clock, positions, every):
    catalog = manager(tmp_path)
    _save(catalog, clock, [90])
    assert _save(catalog, clock, positions, every=every) is False
    assert _place(catalog) == 90


def test_lower_positions_of_two_tracks_are_not_taken_together(tmp_path, clock):
    catalog = manager(tmp_path)
    _save(catalog, clock, [90])
    _save(catalog, clock, [0])
    clock.now += 10
    catalog.save_progress('spotify:album:b', 'spotify:track:b', 90000, 'B', '')
    catalog.save_progress('spotify:album:b', 'spotify:track:b', 10000, 'B', '')
    assert _save(catalog, clock, [10], every=0) is False
    assert _place(catalog) == 90
