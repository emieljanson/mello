"""
A playing playlist shows the cover of the current song.

Paused, on another playlist, or without a cover, the playlist's own fixed
cover is back: that is how a child who can not read finds the playlist.
"""
import sys
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))

from mello.config import COVER_SIZE, ICONS_DIR
from mello.managers import track_cover
from mello.managers.track_cover import TrackCover, TrackCoverManager
from mello.models import CatalogItem, NowPlaying
from mello.ui import Bitmaps, Renderer, RenderContext

LIST = 'spotify:playlist:a'


def song(url, context=LIST, **kw):
    state = dict(playing=True, paused=False, stopped=False)
    state.update(kw)
    return NowPlaying(context_uri=context, track_uri='spotify:track:x', track_cover=url, **state)


@pytest.fixture
def net(monkeypatch):
    """Downloads wait in net.jobs until net.run()."""
    class Net:
        def __init__(self):
            self.jobs, self.urls, self.broken = [], [], False

        def get(self, url, timeout):
            self.urls.append(url)
            if self.broken:
                raise OSError('no wifi')
            out = BytesIO()
            Image.new('RGB', (64, 64), 'red').save(out, 'JPEG')
            return type('R', (), {'content': out.getvalue(), 'raise_for_status': lambda s: None})()

        def run(self):
            jobs, self.jobs = self.jobs, []
            for fn, args in jobs:
                fn(*args)
    n = Net()
    monkeypatch.setattr(track_cover, 'requests', n)
    monkeypatch.setattr(track_cover, 'run_async', lambda fn, *a: n.jobs.append((fn, a)))
    return n


def test_playing_playlist_shows_the_song_and_pause_brings_its_own_cover_back(net):
    covers = TrackCoverManager()
    assert covers.update(song('http://1')) is None        # still downloading
    net.run()
    cover = covers.update(song('http://1'))
    assert cover.url == 'http://1' and cover.full.size == (COVER_SIZE, COVER_SIZE)
    assert covers.update(song('http://1'), pausing=True) is None          # at the press
    assert covers.update(song('http://1', playing=False, paused=True)) is None
    assert covers.update(song('http://1')) is cover       # resumed: at once
    assert net.urls == ['http://1']


def test_between_songs_the_previous_cover_stays(net):
    covers = TrackCoverManager()
    covers.update(song('http://1')); net.run()
    buffering = song('http://2', playing=False)
    assert covers.update(buffering).url == 'http://1'
    assert covers.update(song(None, playing=False)).url == 'http://1'
    net.run()
    assert covers.update(song('http://2')).url == 'http://2'


def test_songs_skipped_past_are_not_downloaded(net):
    covers = TrackCoverManager()
    for i in range(5):
        covers.update(song(f'http://{i}'))
    net.run()
    assert net.urls == ['http://4']
    assert covers.update(song('http://4')).url == 'http://4'


def test_albums_keep_their_own_cover(net):
    covers = TrackCoverManager()
    assert covers.update(song('http://1', context='spotify:album:a')) is None
    assert not net.jobs


def test_another_playlist_never_shows_the_previous_ones_song(net):
    covers = TrackCoverManager()
    covers.update(song('http://1')); net.run()
    covers.update(song('http://1b'))                      # still downloading at the switch
    other = 'spotify:playlist:b'
    assert covers.update(song(None, context=other, playing=False)) is None
    assert covers.update(song('http://2', context=other)) is None
    net.run()
    assert net.urls == ['http://1', 'http://2']           # the old one was dropped
    cover = covers.update(song('http://2', context=other))
    assert (cover.context_uri, cover.url) == (other, 'http://2')


def test_a_song_without_a_cover_shows_the_playlist_cover(net):
    covers = TrackCoverManager()
    covers.update(song('http://1')); net.run()
    assert covers.update(song(None)) is None
    covers.update(song('http://1')); net.run()
    assert covers.update(song('http://1')).url == 'http://1'


def test_failed_download_shows_the_playlist_cover_and_is_retried(net, monkeypatch):
    covers = TrackCoverManager()
    covers.update(song('http://1')); net.run()
    net.broken = True
    covers.update(song('http://2')); net.run()
    assert covers.update(song('http://2')) is None and not net.jobs
    net.broken = False
    later = track_cover.time.monotonic() + track_cover.RETRY_AFTER + 1
    monkeypatch.setattr(track_cover.time, 'monotonic', lambda: later)
    covers.update(song('http://2')); net.run()
    assert covers.update(song('http://2')).url == 'http://2'


def test_renderer_puts_it_on_the_right_playlist():
    items = [CatalogItem(id=str(i), uri=f'spotify:playlist:{i}', name='x') for i in range(3)]
    image = Image.new('RGBA', (COVER_SIZE, COVER_SIZE))
    renderer = Renderer(Bitmaps(ICONS_DIR))

    def frame(uri):
        renderer.draw(RenderContext(
            items=items, selected_index=0, now_playing=NowPlaying(), scroll_x=0.0, drag_offset=0,
            dragging=False, is_sleeping=False, volume_index=1, delete_mode_id=None, pressed_button=None,
            is_loading=False, is_playing=True, track_cover=TrackCover(uri, 'http://1', image, image)))
        return renderer.carousel_frame['track_cover']
    assert frame('spotify:playlist:1')[0] == 1
    assert frame('spotify:playlist:deleted') is None
