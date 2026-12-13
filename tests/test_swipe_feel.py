"""
How a swipe on the carousel lands: one cover per swipe unless flicked hard,
speed measured at release, and a glide that starts at the finger's speed.
"""
from types import SimpleNamespace

import pytest

from mello.app_parts.touch_input import TouchInputMixin
from mello.handlers.touch import TouchHandler
from mello.managers.carousel import SmoothCarousel

PITCH = 430  # COVER_SIZE + COVER_SPACING


def swipe(points, x=300):
    """points: [(seconds, y), ...] from touch down to touch up."""
    h = TouchHandler()
    (t0, y0), *rest = points
    h.on_down((x, y0), at=t0)
    for t, y in rest[:-1]:
        h.on_move((x, y), at=t)
    t, y = rest[-1]
    return h.on_up((x, y), at=t)


def flick(distance, duration, steps=10, hold=0.0):
    pts = [(i * duration / steps, 600 + distance * i / steps) for i in range(steps + 1)]
    if hold:
        pts.append((duration + hold, 600 + distance))
    return pts


def land(position, velocity, start=5, count=20):
    app = SimpleNamespace(selected_index=start, display_items=[object()] * count)
    return TouchInputMixin._swipe_target(app, position, velocity)


class TestReleaseVelocity:
    def test_slow_drag_ending_in_flick_is_fast(self):
        # 100 px over 0.5 s, then 150 px in the last 0.06 s.
        pts = flick(100, 0.5) + [(0.53, 775), (0.56, 850)]
        _, v = swipe(pts)
        assert v > 1.8           # the average over the whole swipe is 0.45

    def test_finger_stopped_before_release_has_no_speed(self):
        action, v = swipe(flick(300, 0.15, hold=0.3))
        assert action == 'right'
        assert abs(v) < 0.1

    def test_tap_jitter_is_not_a_swipe(self):
        action, _ = swipe([(0, 600), (0.005, 604), (0.01, 608)])
        assert action == 'tap'

    def test_direction_sign(self):
        _, v = swipe(flick(-250, 0.15))
        assert v < 0


class TestWhereASwipeLands:
    @pytest.fixture(autouse=True)
    def default_tuning(self, monkeypatch):
        # The defaults, whatever MELLO_FLING_* says on this machine.
        import mello.app_parts.touch_input as ti
        monkeypatch.setattr(ti, 'SWIPE_FLING_VELOCITY', 3.5)
        monkeypatch.setattr(ti, 'SWIPE_FLING_ITEMS', 1.0)

    def test_gentle_short_swipe_moves_one(self):
        # 150 px released at 0.5 px/ms used to spring back.
        assert land(5 - 150 / PITCH, 0.5) == 4
        assert land(5 + 150 / PITCH, -0.5) == 6

    def test_normal_flick_moves_exactly_one(self):
        # 250 px at 3 px/ms used to jump two.
        assert land(5 + 250 / PITCH, -3.0) == 6

    def test_long_slow_drag_moves_one(self):
        # 400 px at 1.3 px/ms used to jump two.
        assert land(5 + 400 / PITCH, -1.3) == 6

    def test_dragging_past_covers_lands_where_dragged(self):
        assert land(5 + 1.6, -0.5) == 7

    def test_hard_flick_glides_further_the_harder(self):
        soft, hard = land(5.5, -5.5), land(5.5, -8.0)
        assert 6 < soft < hard <= 10

    def test_jump_is_capped(self):
        assert land(5.5, -10.0) <= 10

    def test_flick_back_lands_on_nearest(self):
        assert land(5 + 0.3, 1.0) == 5
        assert land(5 + 0.7, 1.0) == 6

    def test_short_drag_let_go_still_springs_back(self):
        assert land(5 + 60 / PITCH, 0.0) == 5

    def test_clamped_to_ends(self):
        assert land(0.2, 3.0, start=0) == 0
        assert land(19.2, -9.0, start=19) == 19


class TestGlide:
    def test_starts_at_finger_speed_and_never_overshoots(self):
        c = SmoothCarousel()
        c.max_index = 10
        c.scroll_x = 5.4
        c.set_target(6, velocity=4.0)
        prev = c.scroll_x
        c.update(0.01)
        assert 0.03 < c.scroll_x - prev < 0.05      # ~4 covers/s
        for _ in range(200):
            c.update(0.016)
            assert c.scroll_x <= 6.0
        assert c.settled and c.scroll_x == 6.0

    def test_speed_capped_so_it_cannot_overshoot(self):
        c = SmoothCarousel()
        c.max_index = 10
        c.scroll_x = 5.9
        c.set_target(6, velocity=50.0)
        assert c.velocity <= c.SPRING_OMEGA * 0.1 + 1e-9

    def test_one_cover_glide_settles_quickly(self):
        c = SmoothCarousel()
        c.max_index = 10
        c.scroll_x = 5.4
        c.set_target(6, velocity=6.0)
        t = 0.0
        while not c.settled and t < 2:
            c.update(1 / 60)
            t += 1 / 60
        assert t < 0.5

    def test_plain_target_keeps_the_old_ease(self):
        c = SmoothCarousel()
        c.max_index = 10
        c.scroll_x = 5.4
        c.set_target(6, velocity=3.0)
        c.set_target(7)
        assert c.velocity is None


def test_tap_during_glide_stops_it():
    c = SmoothCarousel()
    c.max_index = 10
    c.scroll_x = 5.4
    c.set_target(6, velocity=5.0)
    c.update(0.016)
    # what _handle_touch_up does when the finger comes down and taps
    c.scroll_x = 6.0
    c.velocity = None
    for _ in range(60):
        c.update(0.016)
        assert c.scroll_x <= 6.0


def test_bad_fling_env_values_fall_back(monkeypatch):
    from mello import config
    monkeypatch.setenv('X_FLING', 'nan')
    assert config._env_number('X_FLING', 1.0, 0.0, 5.0) == 1.0
    monkeypatch.setenv('X_FLING', 'oops')
    assert config._env_number('X_FLING', 1.0, 0.0, 5.0) == 1.0
    monkeypatch.setenv('X_FLING', 'inf')
    assert config._env_number('X_FLING', 1.0, 0.0, 5.0) == 5.0
