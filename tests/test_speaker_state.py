"""What the log and the health reports say about how a speaker is doing."""
from types import SimpleNamespace

from mello import speaker_state
from mello.speaker_state import code_changed, power_state, update_state

NOW = 1_800_000_000.0


def _answer(monkeypatch, returncode=0, stdout=''):
    monkeypatch.setattr(speaker_state.subprocess, 'run',
                        lambda *_a, **_k: SimpleNamespace(returncode=returncode, stdout=stdout))


def test_updates_that_work(tmp_path):
    path = tmp_path / 'status'
    path.write_text(f'time={NOW}\nresult=ok\nmessage=\nlast_ok={NOW - 43200}\n')
    assert update_state(path, tmp_path / 'no', NOW) == {
        'update_result': 'ok', 'update_waits_for_soloist': False, 'days_since_update_ok': 0.5}


def test_updates_that_never_worked(tmp_path):
    path = tmp_path / 'status'
    path.write_text(f'time={NOW}\nresult=failed\nmessage=x\nlast_ok=\n')
    (tmp_path / 'needs').touch()
    assert update_state(path, tmp_path / 'needs', NOW) == {
        'update_result': 'failed', 'update_waits_for_soloist': True}
    assert update_state(tmp_path / 'missing', tmp_path / 'no', NOW)['update_result'] == 'never ran'


def test_code_that_is_not_what_its_version_says(monkeypatch):
    for returncode, expected in ((0, False), (1, True), (128, None)):
        _answer(monkeypatch, returncode)
        assert code_changed() is expected


def test_too_little_power(monkeypatch):
    _answer(monkeypatch, stdout='throttled=0x50000\n')
    assert power_state() == {'low_power_now': False, 'low_power_since_boot': True}
    _answer(monkeypatch, stdout='')
    assert power_state() == {}


def test_a_missing_program_is_no_problem(monkeypatch):
    def missing(*_a, **_k):
        raise FileNotFoundError('vcgencmd')
    monkeypatch.setattr(speaker_state.subprocess, 'run', missing)
    assert power_state() == {} and code_changed() is None
