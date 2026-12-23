"""
Track Cover - the cover of the song that plays, for playlists.

A playlist keeps one fixed cover, so a child who can not read yet finds it
again. While it plays, its big cover shows the album cover of the current
song instead; paused, or swiped away, the fixed one is back.

The picture lives in memory only: a playlist can have hundreds of songs, and
saving a cover for each would fill and wear the SD card.
"""
import logging
import threading
import time
from io import BytesIO
from typing import NamedTuple, Optional

from PIL import Image

from ..api.catalog import apply_dimming, turned_cover
from ..config import COVER_SIZE
from ..models import NowPlaying
from ..utils import LazyModule, run_async

# Only for downloading covers, in the background (see LazyModule).
requests = LazyModule('requests')

logger = logging.getLogger(__name__)

RETRY_AFTER = 15.0   # seconds before a failed download is tried again


class TrackCover(NamedTuple):
    """The current song's cover, ready for the screen."""
    context_uri: str
    url: str
    full: Image.Image
    dim: Image.Image   # while loading


class TrackCoverManager:
    """Keeps the cover of the song a playlist is playing. Called every frame."""

    def __init__(self, on_ready=lambda: None):
        self._on_ready = on_ready
        self._context_uri: Optional[str] = None
        self._wanted_url: Optional[str] = None
        self._retry_at = 0.0
        self._cover: Optional[TrackCover] = None
        # A download may finish just as the song changes.
        self._lock = threading.Lock()

    def update(self, now_playing: NowPlaying, pausing: bool = False) -> Optional[TrackCover]:
        """The cover to show now, or None for the playlist's own cover."""
        with self._lock:
            return self._update(now_playing, pausing)

    def _update(self, now_playing: NowPlaying, pausing: bool) -> Optional[TrackCover]:
        context_uri = now_playing.context_uri
        if not context_uri or 'playlist' not in context_uri:
            return None
        if now_playing.paused or now_playing.stopped or pausing:
            return None

        if context_uri != self._context_uri:
            # Its own cover stays, dimmed, until the new playlist really plays.
            if not now_playing.playing:
                return None
            self._context_uri = context_uri
            self._wanted_url = None
            self._cover = None

        url = now_playing.track_cover
        if not url and now_playing.playing and now_playing.track_uri:
            # A song without a cover (a local file, for example).
            self._wanted_url = None
            self._cover = None
            return None
        if url and url.startswith('http'):
            failed = self._retry_at and time.monotonic() >= self._retry_at
            if url != self._wanted_url or failed:
                self._wanted_url = url
                self._retry_at = 0.0
                if self._cover is None or self._cover.url != url:
                    run_async(self._fetch, context_uri, url)

        # Between two songs the previous cover stays until the new one is in.
        cover = self._cover
        return cover if cover and cover.context_uri == context_uri else None

    def _is_wanted(self, context_uri: str, url: str) -> bool:
        return (context_uri, url) == (self._context_uri, self._wanted_url)

    def _fetch(self, context_uri: str, url: str):
        """Download and prepare a cover (background thread)."""
        with self._lock:
            if not self._is_wanted(context_uri, url):
                return   # skipped on already
        started = time.monotonic()
        try:
            response = requests.get(url, timeout=5)
            response.raise_for_status()
            full = turned_cover(Image.open(BytesIO(response.content)), COVER_SIZE)
            cover = TrackCover(context_uri, url, full, apply_dimming(full))
        except Exception as e:
            logger.warning(f'Track cover failed, showing the playlist cover: {e}')
            with self._lock:
                if self._is_wanted(context_uri, url):
                    self._cover = None   # not the previous song's cover
                    self._retry_at = time.monotonic() + RETRY_AFTER
            return
        with self._lock:
            if not self._is_wanted(context_uri, url):
                return
            self._cover = cover
        logger.info(f'Track cover ready in {(time.monotonic() - started) * 1000:.0f} ms')
        self._on_ready()
