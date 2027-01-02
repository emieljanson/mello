"""
Error reports: what they contain, and that nothing goes out without a yes.
"""
import json
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from mello import crash_log
from mello.app import Mello
from mello.app_parts import diagnostics
from mello.config import ICONS_DIR
from mello.managers import analytics, setup_menu
from mello.managers.settings import Settings
from mello.managers.setup_menu import SetupMenu
from mello.models import MenuState
from mello.problem_log import MAX_PROBLEMS, TRAIL_LENGTH, ProblemLog
from mello.ui import Bitmaps, Renderer
from tests.test_screen import ctx

SECRET = 'Juna Slaapliedjes'


@pytest.fixture
def log():
    handler = ProblemLog()
    logger = logging.getLogger('mello.test_problem_log')
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    yield logger, handler
    logger.removeHandler(handler)


def _break(text):
    raise ValueError(text)


def test_a_report_never_contains_log_text_or_error_text(log):
    logger, handler = log
    logger.info(f'Playing {SECRET}')
    try:
        _break(SECRET)
    except ValueError as e:
        logger.warning(f'Could not play {SECRET}: {e}', exc_info=True)
    problem, = handler.take()
    assert SECRET not in json.dumps(problem)
    assert str(Path.home()) not in json.dumps(problem)
    assert problem['error_type'] == 'ValueError'
    assert problem['level'] == 'WARNING'
    assert problem['place'].startswith('test_problem_log.py:')
    assert len(problem['stack']) == 2
    assert len(problem['trail']) == 1


def test_mellos_own_code_is_named_with_its_folder(log):
    logger, handler = log
    from mello import problem_log
    path = str(Path(problem_log.__file__).parent / 'managers' / 'bluetooth.py')
    logger.handle(logger.makeRecord(logger.name, logging.ERROR, path, 120, SECRET, (), None))
    assert handler.take()[0]['place'] == 'managers/bluetooth.py:120'


def test_the_same_problem_is_counted_and_taken_once(log):
    logger, handler = log
    for _ in range(50):
        logger.warning('again')
    problem, = handler.take()
    assert problem['count'] == 50
    assert not handler.pending and handler.take() == []


def test_a_report_stays_small(log):
    logger, handler = log
    for line in range(MAX_PROBLEMS * 3):
        logger.handle(logger.makeRecord(logger.name, logging.ERROR, 'x.py', line, 'x', (), None))
    problems = handler.take()
    assert len(problems) == MAX_PROBLEMS
    assert max(len(p['trail']) for p in problems) <= TRAIL_LENGTH


def test_trouble_with_sending_is_not_a_problem_to_send():
    handler = ProblemLog()
    for name in ('posthog', 'mello.managers.analytics'):
        handler.handle(logging.LogRecord(name, logging.WARNING, 'a.py', 1, 'x', (), None))
    assert not handler.pending


# -- consent ---------------------------------------------------------------

def _app(settings):
    app = Mello.__new__(Mello)
    sent = []
    app.tracker = SimpleNamespace(on_problems=sent.extend, flush=lambda timeout=None: None)
    app.settings = settings
    app.problem_log = ProblemLog()
    app.problem_log.handle(logging.LogRecord('mello', logging.ERROR, 'a.py', 1, 'x', (), None))
    return app, sent


@pytest.mark.parametrize('stored, goes_out', [
    ({}, False),
    ({'error_reports': False}, False),
    ({'error_reports': True}, True),
    ({'error_reports': 'yes'}, False),
    ({'error_reports': True, 'share_usage_data': False}, False),
])
def test_only_sent_after_a_yes(tmp_path, stored, goes_out):
    path = tmp_path / 'settings.json'
    path.write_text(json.dumps(stored))
    app, sent = _app(Settings(path))
    app._send_problem_report()
    assert bool(sent) is goes_out
    assert not app.problem_log.pending


def test_no_question_when_usage_data_is_off(tmp_path):
    path = tmp_path / 'settings.json'
    path.write_text(json.dumps({'share_usage_data': False}))
    assert not _menu(Settings(path)).show_report_question()


def test_problems_go_out_after_five_minutes_then_hourly(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(diagnostics.time, 'monotonic', lambda: clock[0])
    app, sent = _app(Settings(tmp_path / 's.json'))
    app.settings.set_error_reports(True)
    app._next_problem_report = clock[0] + diagnostics.PROBLEM_REPORT_FIRST

    def problem_at(seconds):
        clock[0] = 1000.0 + seconds
        app.problem_log.handle(logging.LogRecord('mello', logging.ERROR, 'a.py', 1, 'x', (), None))
        app._report_problems_if_due()
        return sum(p['count'] for p in sent)

    app.problem_log.take()
    assert problem_at(299) == 0
    assert problem_at(300) == 2
    assert problem_at(300 + 3599) == 2
    assert problem_at(300 + 3600) == 4


def test_a_crash_while_posthog_is_still_starting_is_sent(monkeypatch):
    got = []

    class SlowPosthog:
        def __init__(self, *a, **k):
            time.sleep(0.5)

        def capture(self, event, **k):
            got.append(event)

        def shutdown(self):
            got.append('shutdown')

    monkeypatch.setattr(analytics, 'HAS_POSTHOG', True)
    monkeypatch.setattr(analytics, 'FLUSH_TIMEOUT', 0.1)
    monkeypatch.setattr(analytics, 'Posthog', None)
    monkeypatch.setitem(sys.modules, 'posthog', SimpleNamespace(Posthog=SlowPosthog))
    tracker = analytics.UsageTracker(api_key='k')
    tracker.on_problems([{'place': 'a.py:1'}])
    tracker.flush(5)
    assert got == ['problem', 'shutdown']


def test_a_crash_is_reported_before_mello_stops(tmp_path, monkeypatch):
    settings = Settings(tmp_path / 's.json')
    settings.set_error_reports(True)
    app, sent = _app(settings)
    app.problem_log.take()
    monkeypatch.setattr(crash_log, 'on_crash', app._send_crash_report)
    crash_log.logger.addHandler(app.problem_log)
    try:
        _break(SECRET)
    except ValueError:
        crash_log._log_uncaught(*sys.exc_info())
    finally:
        crash_log.logger.removeHandler(app.problem_log)
    assert sent[0]['level'] == 'CRITICAL' and sent[0]['error_type'] == 'ValueError'
    assert SECRET not in json.dumps(sent)


def _menu(settings):
    return SetupMenu(catalog_manager=None, settings=settings, on_toast=lambda _m: None,
                     on_invalidate=lambda: None, on_library_cleared=lambda: None)


@pytest.mark.parametrize('button, answer', [('report_yes', True), ('report_no', False)])
def test_the_answer_has_to_be_held_and_is_asked_once(tmp_path, monkeypatch, button, answer):
    clock = [1000.0]
    monkeypatch.setattr(setup_menu.time, 'time', lambda: clock[0])
    path = tmp_path / 's.json'
    menu = _menu(Settings(path))
    assert menu.show_report_question()
    renderer = Renderer(Bitmaps(ICONS_DIR))
    renderer.draw(ctx(menu_state=menu.state))
    rects = renderer.menu_button_rects
    pos = rects[button].center

    menu.handle_press(pos, rects)
    clock[0] += 0.5
    menu.update()
    menu.handle_release()
    menu.handle_tap(pos, rects)
    menu.update()
    assert menu.state == MenuState.REPORT_QUESTION      # a tap is no answer

    menu.handle_press(pos, rects)
    clock[0] += setup_menu.PROMPT_HOLD_SECONDS
    menu.update()
    assert menu.state == MenuState.CLOSED
    assert Settings(path).error_reports is answer
    assert not _menu(Settings(path)).show_report_question()


def test_nobody_there_means_no_answer(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(setup_menu.time, 'time', lambda: clock[0])
    settings = Settings(tmp_path / 's.json')
    menu = _menu(settings)
    menu.show_report_question()
    clock[0] += setup_menu._REPORT_QUESTION_TIMEOUT + 1
    menu.update()
    assert menu.state == MenuState.CLOSED
    assert settings.error_reports_question_due and not settings.error_reports


def test_settings_button_explains_first_when_never_answered(tmp_path):
    settings = Settings(tmp_path / 's.json')
    menu = _menu(settings)
    menu.state = MenuState.MAIN
    rects = {'error_reports': SimpleNamespace(collidepoint=lambda *_: True)}
    menu.handle_tap((1, 1), rects)
    assert menu.state == MenuState.REPORT_QUESTION and not settings.error_reports


def test_a_warning_and_an_error_are_kept_apart(log):
    logger, handler = log
    for level in (logging.WARNING, logging.ERROR):
        logger.handle(logger.makeRecord(logger.name, level, 'x.py', 1, 'x', (), None))
    assert [p['level'] for p in handler.take()] == ['WARNING', 'ERROR']


def test_settings_button_turns_it_off_again(tmp_path):
    settings = Settings(tmp_path / 's.json')
    settings.set_error_reports(True)
    menu = _menu(settings)
    menu.state = MenuState.MAIN
    renderer = Renderer(Bitmaps(ICONS_DIR))
    renderer.draw(ctx(menu_state=MenuState.MAIN, error_reports=True))
    rects = {'error_reports': renderer.menu_button_rects['error_reports']}
    menu.handle_tap(rects['error_reports'].center, rects)
    assert settings.error_reports is False
    renderer.draw(ctx(menu_state=MenuState.MAIN, error_reports=None))
    assert 'error_reports' not in renderer.menu_button_rects
