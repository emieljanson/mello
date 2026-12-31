"""An album is played to its end, also when a track does not come.

A user's audiobook stopped after four chapters. Whatever goes wrong with one
track (not available, lost from Spotify's queue, no internet for a moment),
the album goes on, and no chapter is passed over because of the internet.
"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from mello.api import soloist as soloist_module
from mello.api.play_orders import PlayOrders
from test_direct_play import ALBUM, DURATION, Daemon, wait_until
from test_soloist_api import connected_api, entity, playback_state

CHAPTERS = [f'spotify:track:c{n}' for n in range(1, 13)]
SUGGESTION = 'spotify:track:suggestion'


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, value in {'_STEP_SETTLE_S': 0.02, '_LEARN_WAIT': 1.0, '_QUEUE_RETRY_S': 0.02, '_QUEUE_SETTLE_S': 0.4, '_NEXT_GRACE_S': 0.15,
                        '_DIRECT_TIMEOUT': 0.15, '_RESCUE_WAITS': (0.1,) * 8}.items():
        monkeypatch.setattr(soloist_module, name, value)


class FaultyDaemon(Daemon):
    """Spotify on a bad day."""

    def __init__(self, **kwargs):
        super().__init__(contexts={ALBUM: CHAPTERS}, **kwargs)
        self.unavailable = set()     # not on this account or in this country
        self.says_no = True          # refuses those, or says nothing at all
        self.offline = False         # takes commands, plays nothing new
        self.queue_gets_lost = False
        self.after_the_end = 'nothing'

    def __call__(self, message):
        if message['command'] == 'play' and 'uri' in message:
            gone = message['uri'] in self.unavailable
            if gone and self.says_no:
                self.api._handle_event({'type': 'error', 'message': 'not_available'})
                return False
            if gone or self.offline:
                self.api._handle_event({'type': 'command_result', 'command': 'play'})
                return False
        return super().__call__(message)

    def end_of_track(self):
        if self.repeat == 'track':
            return super().end_of_track()
        self.queue = [] if self.queue_gets_lost or self.offline else [
            u for u in self.queue if u not in self.unavailable]
        if self.queue:
            return super().end_of_track()
        if self.after_the_end == 'suggestions':
            self.context, self.item, self.position = 'spotify:station:x', SUGGESTION, 1000
        else:
            self.position, self.status = DURATION, self.after_the_end.replace('nothing', 'idle')
        self.api._handle_event(self.snapshot())
        self.status = 'playing'

    def play_to_the_end(self):
        """The current chapter reaches its last moments and ends."""
        self.position = DURATION - 1500
        self.api._handle_event(self.snapshot())
        assert wait_until(lambda: self.queue)
        self.end_of_track()


def start(at=0, **kwargs):
    daemon = FaultyDaemon(**kwargs)
    store = PlayOrders(None)
    store.put(ALBUM, CHAPTERS)
    api = connected_api(reply=daemon, play_orders=store)
    daemon.api = api
    assert api.play(ALBUM, skip_to_uri=CHAPTERS[at]) is True
    return api, daemon


def on(daemon, index, timeout=3.0):
    assert wait_until(lambda: daemon.item == CHAPTERS[index] and not daemon.api._direct['rescuing'], timeout), \
        f'on {daemon.item}, not on {CHAPTERS[index]}'


@pytest.mark.parametrize('after', ['nothing', 'paused', 'suggestions'])
def test_a_chapter_lost_from_the_queue_plays_after_all(after):
    api, daemon = start(at=3)
    daemon.queue_gets_lost, daemon.after_the_end = True, after
    daemon.play_to_the_end()
    on(daemon, 4)
    assert api.context_uri == ALBUM


@pytest.mark.parametrize('says_no', [True, False])
@pytest.mark.parametrize('after', ['nothing', 'suggestions'])
def test_a_chapter_that_is_not_available_is_passed_over(says_no, after):
    api, daemon = start(at=3)
    daemon.unavailable, daemon.says_no, daemon.after_the_end = {CHAPTERS[4], CHAPTERS[5]}, says_no, after
    daemon.play_to_the_end()
    on(daemon, 6)
    daemon.play_to_the_end()
    on(daemon, 7)


def test_no_internet_passes_over_no_chapter():
    api, daemon = start(at=3)
    daemon.offline = True
    daemon.play_to_the_end()
    assert wait_until(lambda: api.status().get('buffering'))
    assert api.status()['context_uri'] == ALBUM        # loading, not gone
    time.sleep(0.8)
    daemon.offline = False
    on(daemon, 4)


def test_a_whole_album_with_every_kind_of_trouble():
    api, daemon = start()
    daemon.unavailable = {CHAPTERS[4]}
    heard = [CHAPTERS[0]]
    while daemon.item != CHAPTERS[-1]:
        before = daemon.item
        daemon.queue_gets_lost = len(heard) % 3 == 0
        daemon.after_the_end = ['nothing', 'suggestions'][len(heard) % 2]
        daemon.play_to_the_end()
        assert wait_until(lambda: daemon.item not in (before, SUGGESTION)
                          and not api._direct['rescuing'], 3), f'stuck after {before}'
        heard.append(daemon.item)
    assert heard == [c for c in CHAPTERS if c != CHAPTERS[4]]


def test_paused_at_the_very_end_stays_paused_and_play_goes_on():
    api, daemon = start(at=3)
    daemon.queue_gets_lost, daemon.after_the_end = True, 'paused'
    daemon.position = DURATION - 1500
    api._handle_event(daemon.snapshot())
    assert wait_until(lambda: daemon.queue)
    api.pause()
    daemon.end_of_track()
    time.sleep(0.5)
    assert daemon.item == CHAPTERS[3]
    api.resume()
    on(daemon, 4)


def test_gives_up_without_internet_and_play_tries_again():
    api, daemon = start(at=3)
    daemon.offline = True
    daemon.play_to_the_end()
    assert wait_until(lambda: api._direct['gave_up'], 8)
    assert not api.status().get('buffering')
    daemon.offline = False
    api.resume()
    on(daemon, 4)


def test_something_picked_in_the_spotify_app_half_way_is_left_alone():
    api, daemon = start(at=3)
    other = playback_state(repeat='off')
    other['context'] = entity('spotify:album:other', 'x')
    other['item'] = entity('spotify:track:x', 'x', playback={'duration_ms': DURATION})
    daemon.plays.clear()
    api._handle_event(other)
    time.sleep(0.5)
    assert daemon.plays == [] and api.context_uri == 'spotify:album:other'


def test_another_album_right_at_the_end_of_a_chapter_wins():
    api, daemon = start(at=3)
    daemon.contexts['spotify:album:b'] = ['spotify:track:b1', 'spotify:track:b2']
    daemon.offline = True
    daemon.play_to_the_end()
    time.sleep(0.3)                                    # trying to get chapter 5 going
    api.abort_play()
    daemon.offline = False
    api.play('spotify:album:b')
    time.sleep(0.8)
    assert daemon.item == 'spotify:track:b1'


@pytest.mark.parametrize('taps', [1, -1])
def test_next_gets_past_a_chapter_that_is_not_available(taps):
    api, daemon = start(at=5)
    daemon.unavailable = {CHAPTERS[5 + taps]}
    if taps > 0:
        api.next()
    else:
        api.prev()                                     # within 3 s: the one before
    on(daemon, 5 + 2 * taps)


def test_wrong_saved_order_is_read_again_while_the_album_plays():
    """Started from the Spotify app the album plays on past what was saved."""
    daemon = FaultyDaemon()
    store = PlayOrders(None)
    store.put(ALBUM, [CHAPTERS[4], *CHAPTERS[1:4]])
    api = connected_api(reply=daemon, play_orders=store)
    daemon.api = api
    daemon.context, daemon.item, daemon.repeat = ALBUM, CHAPTERS[6], 'context'
    api._handle_event(daemon.snapshot())
    assert wait_until(lambda: sorted(store.get(ALBUM)) == sorted(CHAPTERS))


def test_a_song_queued_in_the_spotify_app_does_not_spoil_the_saved_order():
    daemon = FaultyDaemon()
    store = PlayOrders(None)
    store.put(ALBUM, CHAPTERS)
    api = connected_api(reply=daemon, play_orders=store)
    daemon.api = api
    daemon.context, daemon.item, daemon.repeat = ALBUM, SUGGESTION, 'context'
    daemon.tracks = lambda: [SUGGESTION] if daemon.item == SUGGESTION else CHAPTERS
    api._upcoming_items = lambda: [(u, u) for u in CHAPTERS * 3]
    api._handle_event(daemon.snapshot())
    time.sleep(1.5)
    assert store.get(ALBUM) == CHAPTERS
