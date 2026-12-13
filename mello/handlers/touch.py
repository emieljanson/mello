"""
Touch Handler - Swipe gestures for carousel navigation.
"""
import time
import logging
from typing import Tuple, Optional

from ..config import SWIPE_THRESHOLD, SWIPE_VELOCITY, LONG_PRESS_TIME, SWIPE_VELOCITY_WINDOW, SWIPE_MAX_VELOCITY

logger = logging.getLogger(__name__)


class TouchHandler:
    """Handle swipe gestures for carousel navigation."""

    # Movement threshold to consider it a swipe (not a long press)
    SWIPE_MOVEMENT_THRESHOLD = 15

    def __init__(self, long_press_time: float = None):
        self.start_x = 0
        self.start_y = 0
        self.start_time = 0
        self.dragging = False
        self.drag_offset = 0  # Current drag offset in pixels
        self.long_press_fired = False  # Track if long press was triggered
        self.is_swiping = False  # Track if user started swiping (moved beyond threshold)
        self.long_press_time = long_press_time if long_press_time is not None else LONG_PRESS_TIME
        # (time, y) of the finger since touch down, to measure how fast it
        # moved just before it let go.
        self._samples = []
    
    def on_down(self, pos: Tuple[int, int], at: Optional[float] = None):
        """Called on touch/mouse down; `at` is when it happened (time.time())."""
        self.start_x = pos[0]
        self.start_y = pos[1]
        self.start_time = at if at is not None else time.time()
        self.dragging = True
        self.drag_offset = 0
        self.long_press_fired = False
        self.is_swiping = False
        self._samples = [(self.start_time, pos[1])]
        logger.debug(f'Touch down at ({pos[0]}, {pos[1]})')
    
    def on_move(self, pos: Tuple[int, int], at: Optional[float] = None) -> float:
        """Called on touch/mouse move; `at` is when it happened. Returns drag offset.
        
        Portrait mode: drag along Y axis (user's horizontal).
        """
        if not self.dragging:
            return 0
        self._add_sample(at if at is not None else time.time(), pos[1])
        # Portrait mode: use Y axis for carousel swipe (user's horizontal)
        self.drag_offset = pos[1] - self.start_y
        
        # Once user moves beyond threshold, mark as swiping (prevents long press)
        if not self.is_swiping and abs(self.drag_offset) > self.SWIPE_MOVEMENT_THRESHOLD:
            self.is_swiping = True
            logger.debug(f'Swipe started, offset={self.drag_offset}px')
        
        return self.drag_offset
    
    def _add_sample(self, t: float, y: int):
        self._samples.append((t, y))
        # Keep only what the release speed can need.
        cutoff = t - 4 * SWIPE_VELOCITY_WINDOW
        while len(self._samples) > 2 and self._samples[1][0] < cutoff:
            self._samples.pop(0)

    def _release_velocity(self) -> float:
        """How fast the finger moved just before it let go, in px/ms.

        Measured over about the last SWIPE_VELOCITY_WINDOW seconds, not from
        touch down: a swipe that starts slowly and ends with a flick is a
        flick, and a finger that stopped before letting go has no speed.
        """
        t_last, y_last = self._samples[-1]
        ref_t, ref_y = self._samples[0]
        later = None
        for t, y in reversed(self._samples[:-1]):
            if t_last - t >= SWIPE_VELOCITY_WINDOW:
                ref_t, ref_y = t, y
                if later is not None and later[0] > t:
                    # Where the finger was exactly one window ago.
                    at = t_last - SWIPE_VELOCITY_WINDOW
                    ref_y = y + (later[1] - y) * (at - t) / (later[0] - t)
                    ref_t = at
                break
            later = (t, y)
        dt_ms = max(10.0, (t_last - ref_t) * 1000)
        velocity = (y_last - ref_y) / dt_ms
        return max(-SWIPE_MAX_VELOCITY, min(SWIPE_MAX_VELOCITY, velocity))

    def check_long_press(self) -> bool:
        """Check if long press threshold reached. Returns True once."""
        if not self.dragging or self.long_press_fired:
            return False
        
        # Never trigger long press if user has started swiping
        if self.is_swiping:
            return False
        
        if time.time() - self.start_time >= self.long_press_time:
            self.long_press_fired = True
            logger.debug(f'Long press triggered at ({self.start_x}, {self.start_y})')
            return True
        
        return False
    
    def on_up(self, pos: Tuple[int, int], at: Optional[float] = None) -> Tuple[Optional[str], float]:
        """
        Called on touch/mouse up.
        
        Portrait mode: swipes along Y axis (user's horizontal).
        
        Returns:
            (action, velocity) where action is 'left', 'right', 'tap', or None.
            Velocity is in pixels/ms (positive = right, negative = left).
        """
        if not self.dragging:
            return ('tap', 0)
        
        self.dragging = False
        dx = pos[0] - self.start_x
        dy = pos[1] - self.start_y
        up_time = at if at is not None else time.time()
        # Measured between the moments the finger touched and let go, not
        # when the main loop got to them: when idle it looks only every 0.2 s.
        dt = (up_time - self.start_time) * 1000  # ms
        self._add_sample(up_time, pos[1])

        # If long-press already fired, suppress tap/swipe action on release.
        if self.long_press_fired:
            self.drag_offset = 0
            logger.debug('Touch up: long press release, suppress tap action')
            return (None, 0)
        
        # Portrait mode: ignore if mostly perpendicular to carousel direction
        # Carousel is along Y, so ignore swipes that are mostly along X
        if abs(dx) > abs(dy) * 1.5:
            self.drag_offset = 0
            logger.debug(f'Touch up: perpendicular swipe ignored, dx={dx}')
            return ('tap', 0)
        
        # Portrait mode: velocity along Y axis, at the moment of release
        velocity = self._release_velocity()
        
        # Check for swipe (using Y axis distance). A quick flick counts too,
        # but only once the finger really moved: a tap's jitter of a few
        # pixels in a few ms would otherwise look fast.
        if abs(dy) >= SWIPE_THRESHOLD or (
                abs(dy) > self.SWIPE_MOVEMENT_THRESHOLD and abs(velocity) >= SWIPE_VELOCITY):
            self.drag_offset = 0
            # Note: 'left'/'right' refer to user's view direction
            action = 'right' if dy > 0 else 'left'
            logger.debug(f'Touch up: swipe {action}, dy={dy}px, velocity={velocity:.2f}px/ms, dt={dt:.0f}ms')
            return (action, velocity)
        
        self.drag_offset = 0
        logger.debug(f'Touch up: tap at ({pos[0]}, {pos[1]}), dt={dt:.0f}ms')
        return ('tap', 0)
