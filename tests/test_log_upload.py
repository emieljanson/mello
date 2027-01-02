"""
Sharing the log: only when switched on, nothing from before, nothing lost.
"""
import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from mello.config import ICONS_DIR
from mello.managers import log_upload, setup_menu
from mello.managers.log_upload import LogUploader, parse, payload
from mello.managers.settings import Settings
from mello.managers.setup_menu import SetupMenu
from mello.models import MenuState
from mello.ui import Bitmaps, Renderer
from tests.test_screen import ctx


def line(text, level='INFO'):
    return f'2027-01-02 08:00:00 [{level}] mello.app: {text}\n'


class Speaker:
    def __init__(self, tmp_path, monkeypatch):
        self.log = tmp_path / 'mello.log'
        self.log.write_text(line('before'))
        self.on, self.status, self.offline, self.requests = True, 200, False, []
        monkeypatch.setattr(log_upload, 'requests', SimpleNamespace(post=self.post))
        self.uploader = self.restart()

    def restart(self):
        self.uploader = LogUploader(self.log, 'https://ph.example/', 'phc_x',
                                    is_enabled=lambda: self.on, resource=lambda: {'device_id': 'd'})
        return self.uploader

    def post(self, url, json, headers, timeout):
        if self.offline:
            raise OSError('no network')
        self.requests.append((url, json, headers))
        return SimpleNamespace(ok=self.status < 400, status_code=self.status)

    def write(self, text):
        with open(self.log, 'a') as f:
            f.write(text)

    @property
    def sent(self):
        return [r['body']['stringValue'] for _, body, _ in self.requests
                for r in body['resourceLogs'][0]['scopeLogs'][0]['logRecords']]


@pytest.fixture
def speaker(tmp_path, monkeypatch):
    return Speaker(tmp_path, monkeypatch)


def test_nothing_is_sent_while_off(speaker):
    speaker.on = False
    speaker.write(line('secret'))
    speaker.uploader.send_new()
    assert speaker.requests == []


def test_only_what_comes_after_switching_on(speaker):
    speaker.uploader.send_new()
    speaker.write(line('one') + line('two'))
    speaker.uploader.send_new()
    speaker.uploader.send_new()
    assert speaker.sent == ['one', 'two']
    url, _, headers = speaker.requests[0]
    assert url == 'https://ph.example/i/v1/logs' and headers['Authorization'] == 'Bearer phc_x'


def test_what_was_written_while_off_stays_on_the_speaker(speaker):
    speaker.uploader.send_new()
    speaker.on = False
    speaker.uploader.send_new()
    speaker.write(line('while off'))
    speaker.on = True
    speaker.uploader.send_new()
    speaker.write(line('on again'))
    speaker.uploader.send_new()
    assert speaker.sent == ['on again']


def test_offline_and_a_crash_lose_nothing(speaker):
    speaker.uploader.send_new()
    speaker.offline = True
    speaker.write(line('while offline'))
    with pytest.raises(OSError):
        speaker.uploader.send_new()
    speaker.offline = False
    speaker.restart().send_new()
    assert speaker.sent == ['while offline']


def test_rotating_the_log_loses_nothing(tmp_path, speaker):
    speaker.uploader.send_new()
    handler = RotatingFileHandler(speaker.log, maxBytes=200, backupCount=10)
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s',
                                           datefmt='%Y-%m-%d %H:%M:%S'))
    for i in range(20):
        handler.handle(logging.LogRecord('mello', logging.INFO, 'x', 1, f'n{i}', (), None))
        if i == 7:
            speaker.uploader.send_new()
    handler.close()
    assert len(list(tmp_path.glob('mello.log.*'))) > 2
    speaker.uploader.send_new()
    assert speaker.sent == [f'n{i}' for i in range(20)]


def test_a_large_backlog_goes_in_parts(speaker, monkeypatch):
    monkeypatch.setattr(log_upload, 'BATCH_BYTES', 300)
    speaker.uploader.send_new()
    speaker.write(''.join(line(f'n{i}') for i in range(30)))
    speaker.uploader.send_new()
    assert len(speaker.requests) >= 5 and speaker.sent == [f'n{i}' for i in range(30)]


def test_a_half_written_line_waits(speaker):
    speaker.uploader.send_new()
    speaker.write(line('whole') + '2027-01-02 08:00:01 [INFO] mello.a')
    speaker.uploader.send_new()
    speaker.write('pp: half\n')
    speaker.uploader.send_new()
    assert speaker.sent == ['whole', 'half']


@pytest.mark.parametrize('status, tries', [(503, 2), (401, 2), (429, 2), (413, 1), (400, 1)])
def test_only_what_can_still_work_is_tried_again(speaker, status, tries):
    speaker.uploader.send_new()
    speaker.status = status
    speaker.write(line('x'))
    speaker.uploader.send_new()
    speaker.uploader.send_new()
    assert len(speaker.requests) == tries


def test_a_runaway_log_stops_at_the_daily_limit(speaker, monkeypatch):
    monkeypatch.setattr(log_upload, 'MAX_BYTES_PER_DAY', 200)
    monkeypatch.setattr(log_upload, 'BATCH_BYTES', 100)
    speaker.uploader.send_new()
    speaker.write(line('x') * 50)
    speaker.uploader.send_new()
    assert 0 < len(speaker.sent) < 10


def test_the_daily_limit_survives_a_restart_and_ends_the_next_day(speaker, monkeypatch):
    monkeypatch.setattr(log_upload, 'MAX_BYTES_PER_DAY', 100)
    speaker.uploader.send_new()
    speaker.write(line('é' * 20))
    speaker.uploader.send_new()
    speaker.write(line('too much'))
    speaker.restart().send_new()
    assert speaker.sent == ['é' * 20]
    monkeypatch.setattr(log_upload.time, 'strftime', lambda _f: '2027-01-03')
    speaker.write(line('next day'))
    speaker.restart().send_new()
    assert speaker.sent[1:] == ['next day']


def test_trying_while_offline_does_not_use_up_the_day(speaker, monkeypatch):
    monkeypatch.setattr(log_upload, 'MAX_BYTES_PER_DAY', 100)
    speaker.uploader.send_new()
    speaker.write(line('kept'))
    speaker.offline = True
    for _ in range(5):
        with pytest.raises(OSError):
            speaker.uploader.send_new()
    speaker.offline = False
    speaker.uploader.send_new()
    assert speaker.sent == ['kept']


def test_the_start_is_marked_at_the_tap(speaker):
    speaker.uploader.check_now()
    speaker.write(line('right after the tap'))
    speaker.uploader.send_new()
    assert speaker.sent == ['right after the tap']


def test_off_and_on_during_an_upload_keeps_the_time_between_private(speaker):
    speaker.uploader.check_now()
    speaker.write(line('first'))
    post = speaker.post

    def post_while_toggling(*args, **kwargs):
        speaker.on = False
        speaker.uploader.check_now()
        speaker.write(line('while off'))
        speaker.on = True
        speaker.uploader.check_now()
        return post(*args, **kwargs)

    log_upload.requests.post = post_while_toggling
    speaker.uploader.send_new()
    log_upload.requests.post = post
    speaker.write(line('on again'))
    speaker.uploader.send_new()
    assert speaker.sent == ['first', 'on again']


def test_a_traceback_stays_with_its_line_and_order_is_kept():
    records = parse(line('broke', 'ERROR') + 'Traceback:\n  File "x"\n' + line('next'))
    assert [r['message'] for r in records] == ['broke\nTraceback:\n  File "x"', 'next']
    first, second = payload(records, {})['resourceLogs'][0]['scopeLogs'][0]['logRecords']
    assert first['severityText'] == 'ERROR' and first['severityNumber'] == 17
    assert int(first['timeUnixNano']) < int(second['timeUnixNano'])


@pytest.mark.parametrize('text', ['psk=hunter22', '"password": "hunter22"',
                                  'Authorization: Bearer hunter22', 'api_key = hunter22',
                                  'psk="my hunter22"', "password: 'my, hunter22'"])
def test_secrets_in_error_texts_are_blanked(text):
    assert 'hunter22' not in parse(line(text))[0]['message']


@pytest.mark.parametrize('text, sent', [
    ('started (ap 02:00:5e:10:20:30, freq 2447.0)', 'started (ap **:20:30, freq 2447.0)'),
    ('Failed: /org/bluez/hci0/dev_02_00_5E_10_20_30', 'Failed: /org/bluez/hci0/dev_**:20_30'),
    ('woke at 12:30:45', 'woke at 12:30:45'),
])
def test_hardware_addresses_are_shortened(text, sent):
    assert parse(line(text))[0]['message'] == sent


# -- the switch --------------------------------------------------------------

def _menu(settings, changed=lambda: None):
    menu = SetupMenu(catalog_manager=None, settings=settings, on_toast=lambda _m: None,
                     on_invalidate=lambda: None, on_library_cleared=lambda: None,
                     on_share_logs_changed=changed)
    menu.state = MenuState.MAIN
    return menu


def _rects(menu):
    renderer = Renderer(Bitmaps(ICONS_DIR))
    renderer.draw(ctx(menu_state=menu.state))
    return renderer.menu_button_rects


@pytest.mark.parametrize('button, share', [('share_yes', True), ('share_no', False)])
def test_switching_on_has_to_be_held(tmp_path, monkeypatch, button, share):
    clock, changed = [1000.0], []
    monkeypatch.setattr(setup_menu.time, 'time', lambda: clock[0])
    path = tmp_path / 's.json'
    assert Settings(path).share_logs is False
    menu = _menu(Settings(path), lambda: changed.append(1))
    rects = {'share_logs': _rects(menu)['share_logs']}
    menu.handle_tap(rects['share_logs'].center, rects)
    assert menu.state == MenuState.SHARE_LOGS and not menu.settings.share_logs

    rects = _rects(menu)
    pos = rects[button].center
    menu.handle_press(pos, rects)
    clock[0] += 0.5
    menu.handle_release()
    menu.handle_tap(pos, rects)
    menu.update()
    assert menu.state == MenuState.SHARE_LOGS          # a tap is no answer

    menu.handle_press(pos, rects)
    clock[0] += setup_menu.PROMPT_HOLD_SECONDS
    menu.update()
    assert menu.state == MenuState.MAIN and changed
    assert Settings(path).share_logs is share


def test_switching_off_is_one_tap(tmp_path):
    settings = Settings(tmp_path / 's.json')
    settings.set_share_logs(True)
    menu = _menu(settings)
    rects = {'share_logs': _rects(menu)['share_logs']}
    menu.handle_tap(rects['share_logs'].center, rects)
    assert settings.share_logs is False and menu.state == MenuState.MAIN


def test_nobody_answers(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(setup_menu.time, 'time', lambda: clock[0])
    menu = _menu(Settings(tmp_path / 's.json'))
    menu._show_share_logs()
    clock[0] += setup_menu._SHARE_LOGS_TIMEOUT + 1
    menu.update()
    assert menu.state == MenuState.CLOSED and not menu.settings.share_logs


def test_anything_but_a_real_yes_is_off(tmp_path):
    path = tmp_path / 's.json'
    path.write_text(json.dumps({'share_logs': 'yes'}))
    assert Settings(path).share_logs is False
