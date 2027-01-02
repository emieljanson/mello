"""
Runs pi/auto-update.sh against a throwaway git "GitHub" and fake systemd, to
check which version a speaker ends up on: beta vs stable channel, never going
backwards, and rolling back an update whose services do not stay up.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'pi' / 'auto-update.sh'
TARGET_SCRIPT = ROOT / 'pi' / 'update-target.sh'

pytestmark = pytest.mark.skipif(
    shutil.which('flock') is None, reason='auto-update.sh needs flock (Linux)')

# systemd stand-in: services "crash" while the checked-out code has a CRASH file.
SYSTEMCTL = '''#!/bin/bash
case "$1" in
  is-active) [ -f "$HOME/mello/CRASH" ] && exit 3; exit 0 ;;
  show)
    n=$(cat "$HOME/nrestarts" 2>/dev/null || echo 0)
    if [ -f "$HOME/mello/CRASH" ]; then n=$((n + 1)); echo "$n" > "$HOME/nrestarts"; fi
    echo "$n" ;;
  restart)
    # The app cannot draw its screen while the code has a NOSCREEN file.
    if [ -f "$HOME/mello/NOSCREEN" ]; then echo "libinput.so.10 missing" > "$HOME/.mello-screen-error"; fi
    exit 0 ;;
  *) exit 0 ;;
esac
'''
# Only systemctl goes through (to the fake one); everything else run with
# sudo (unit files, boot splash) is skipped so the test never touches the host.
SUDO = '''#!/bin/bash
if [ "$1" = systemctl ]; then exec "$@"; fi
if [ "$1" = tee ]; then cat > /dev/null; echo "$2" >> "$HOME/units"; fi
exit 0
'''


class Speaker:
    def __init__(self, tmp_path):
        self.home = tmp_path / 'home'
        self.home.mkdir()
        bin_dir = tmp_path / 'bin'
        bin_dir.mkdir()
        for name, body in (('systemctl', SYSTEMCTL), ('sudo', SUDO), ('sleep', '#!/bin/bash\n')):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        self.env = {
            **os.environ,
            'HOME': str(self.home),
            'USER': 'berry',
            'PATH': f'{bin_dir}:{os.environ["PATH"]}',
            'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
            'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t',
            'GIT_CONFIG_GLOBAL': '/dev/null',
        }
        # "GitHub": the URL must look like emieljanson/mello for the script.
        self.origin = tmp_path / 'emieljanson' / 'mello.git'
        self.work = tmp_path / 'dev'
        self.git('init', '-q', '-b', 'main', str(self.work), cwd=tmp_path)
        (self.work / 'pi').mkdir()
        shutil.copy(TARGET_SCRIPT, self.work / 'pi' / 'update-target.sh')
        self.first = self.commit('first', push=False)
        self.git('clone', '-q', '--bare', str(self.work), str(self.origin), cwd=tmp_path)
        self.git('remote', 'add', 'origin', str(self.origin))
        self.git('clone', '-q', str(self.origin), str(self.home / 'mello'), cwd=tmp_path)

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.work, env=self.env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, name, crash=False, push=True):
        (self.work / f'{name}.txt').write_text(name)
        crash_file = self.work / 'CRASH'
        if crash:
            crash_file.write_text('boom')
        elif crash_file.exists():
            crash_file.unlink()
        self.git('add', '-A')
        self.git('commit', '-q', '-m', name)
        if push:
            self.git('push', '-q', 'origin', 'main')
        return self.git('rev-parse', 'HEAD')

    def release(self, tag, commit):
        self.git('tag', tag, commit)
        self.git('push', '-q', 'origin', tag)

    def set_channel(self, channel):
        (self.home / 'mello' / '.env').write_text(f'MELLO_UPDATE_CHANNEL={channel}\n')

    def update(self):
        result = subprocess.run(['bash', str(SCRIPT)], env=self.env,
                                capture_output=True, text=True)
        return result.returncode, result.stdout + result.stderr

    def check(self):
        """What "Check for updates" in the settings menu sees."""
        return subprocess.run(['bash', str(self.home / 'mello' / 'pi' / 'update-target.sh')],
                              env=self.env, capture_output=True, text=True,
                              check=True).stdout.split()

    @property
    def version(self):
        return self.git('rev-parse', 'HEAD', cwd=self.home / 'mello')


@pytest.fixture
def speaker(tmp_path):
    return Speaker(tmp_path)


def test_stable_follows_main_until_the_first_release(speaker):
    newest = speaker.commit('second')
    assert speaker.update()[0] == 0
    assert speaker.version == newest


def test_stable_goes_to_the_newest_release_not_main(speaker):
    second = speaker.commit('second')
    third = speaker.commit('third')
    speaker.commit('fourth')
    speaker.release('v2026.11.1', second)
    speaker.release('v2026.11.2', third)
    assert speaker.update()[0] == 0
    assert speaker.version == third


def test_beta_follows_main_even_with_releases(speaker):
    second = speaker.commit('second')
    newest = speaker.commit('third')
    speaker.release('v2026.11.1', second)
    speaker.set_channel('beta')
    assert speaker.update()[0] == 0
    assert speaker.version == newest


def test_stable_never_goes_back_to_an_older_release(speaker):
    newest = speaker.commit('second')
    speaker.update()                      # still follows main: no release yet
    assert speaker.version == newest
    speaker.release('v2026.11.1', speaker.first)
    code, out = speaker.update()
    assert code == 0
    assert speaker.version == newest
    assert 'older than the running code' in out


def test_broken_update_is_rolled_back_and_not_retried(speaker):
    speaker.set_channel('beta')
    good = speaker.version
    bad = speaker.commit('broken', crash=True)

    code, out = speaker.update()
    assert code == 1
    assert 'ROLLBACK' in out and 'Rollback complete' in out
    assert speaker.version == good
    assert (speaker.home / '.mello-bad-update').read_text().strip() == bad

    code, out = speaker.update()          # next night: same broken version
    assert code == 0
    assert speaker.version == good
    assert 'failed its health check before' in out

    fixed = speaker.commit('fixed')       # the fix is merged
    code, out = speaker.update()
    assert code == 0, out
    assert speaker.version == fixed
    assert not (speaker.home / '.mello-bad-update').exists()


def test_check_for_updates_agrees_with_the_nightly_update(speaker):
    assert speaker.check()[:3] == ['current', 'stable', 'origin/main']
    second = speaker.commit('second')
    speaker.commit('third')
    speaker.release('v2026.11.1', second)
    assert speaker.check() == ['update', 'stable', 'v2026.11.1', second]
    speaker.set_channel('beta')
    assert speaker.check()[:3] == ['update', 'beta', 'origin/main']


def test_only_exactly_beta_is_the_beta_channel(speaker):
    (speaker.home / 'mello' / '.env').write_text('MELLO_UPDATE_CHANNEL=beta-canary\n')
    assert speaker.check()[1] == 'stable'
    (speaker.home / 'mello' / '.env').write_text('MELLO_UPDATE_CHANNEL="beta"\n')
    assert speaker.check()[1] == 'beta'


def test_newest_release_wins_among_many(speaker):
    for day in range(1, 29):
        speaker.release(f'v2026.10.{day}', speaker.first)
    newest = speaker.commit('second')
    speaker.release('v2026.11.1', newest)
    assert speaker.check() == ['update', 'stable', 'v2026.11.1', newest]


def _status(speaker):
    text = (speaker.home / '.mello-update-status').read_text()
    return dict(line.split('=', 1) for line in text.splitlines())


def test_every_run_says_how_it_ended(speaker):
    speaker.commit('second')
    assert speaker.update()[0] == 0
    status = _status(speaker)
    assert status['result'] == 'ok' and status['last_ok'] == status['time']


def test_unreachable_github_is_written_down_and_keeps_last_ok(speaker):
    assert speaker.update()[0] == 0
    last_ok = _status(speaker)['last_ok']
    speaker.git('remote', 'set-url', 'origin', str(speaker.origin) + '-gone',
                cwd=speaker.home / 'mello')
    code, out = speaker.update()
    assert code == 0
    assert 'GitHub not reachable' in out
    status = _status(speaker)
    assert status['result'] == 'no-internet'
    assert 'git fetch' in status['message']
    assert status['last_ok'] == last_ok


def test_rollback_is_written_down(speaker):
    speaker.set_channel('beta')
    speaker.commit('broken', crash=True)
    assert speaker.update()[0] == 1
    status = _status(speaker)
    assert status['result'] == 'failed'
    assert 'rolled back' in status['message']


def _drop_librespot(speaker):
    """The version that removes go-librespot says so with pi/needs-soloist."""
    (speaker.work / 'pi' / 'needs-soloist').write_text('')
    return speaker.commit('no-librespot')


def test_librespot_speaker_stays_on_the_last_version_with_librespot(speaker):
    speaker.set_channel('beta')
    last = speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    speaker.commit('after')
    assert speaker.check() == ['update', 'beta', 'last-librespot-version', last]
    assert speaker.update()[0] == 0
    assert speaker.version == last
    assert speaker.check()[0] == 'current'
    assert speaker.update()[0] == 0          # next night: still there
    assert speaker.version == last


def test_speaker_moves_on_once_it_has_soloist(speaker):
    speaker.set_channel('beta')
    speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    newest = speaker.commit('after')
    speaker.update()
    (speaker.home / 'mello' / '.env').write_text(
        'MELLO_UPDATE_CHANNEL=beta\nMELLO_SPOTIFY_ENGINE=soloist\n')
    assert speaker.check() == ['update', 'beta', 'origin/main', newest]
    assert speaker.update()[0] == 0
    assert speaker.version == newest


def test_the_gate_holds_even_if_needs_soloist_is_edited_later(speaker):
    speaker.set_channel('beta')
    last = speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    (speaker.work / 'pi' / 'needs-soloist').write_text('edited')
    speaker.commit('edit')
    assert speaker.check()[3] == last


def test_gate_lands_on_main_when_removal_is_merged_with_a_merge_commit(speaker):
    speaker.set_channel('beta')
    speaker.git('checkout', '-q', '-b', 'remove-librespot')
    (speaker.work / 'pi' / 'needs-soloist').write_text('')
    speaker.commit('no-librespot', push=False)
    speaker.git('checkout', '-q', 'main')
    last = speaker.commit('meanwhile-on-main', push=False)
    speaker.git('merge', '-q', '--no-ff', '-m', 'Merge', 'remove-librespot')
    speaker.git('push', '-q', 'origin', 'main')
    assert speaker.check()[3] == last


def test_engine_must_be_exactly_soloist(speaker):
    speaker.set_channel('beta')
    last = speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    (speaker.home / 'mello' / '.env').write_text(
        'MELLO_UPDATE_CHANNEL=beta\nMELLO_SPOTIFY_ENGINE=soloist-disabled\n')
    assert speaker.check()[3] == last


def test_check_leaves_a_note_for_the_menu_while_updates_wait_for_soloist(speaker):
    speaker.set_channel('beta')
    speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    note = speaker.home / '.mello-needs-soloist'
    speaker.check()
    assert note.exists()
    (speaker.home / 'mello' / '.env').write_text(
        'MELLO_UPDATE_CHANNEL=beta\nMELLO_SPOTIFY_ENGINE=soloist\n')
    speaker.check()
    assert not note.exists()


# --- finishing what an earlier run left undone (the "libinput10 missing" report) ---

MIGRATE_STUB = """#!/bin/bash
echo run >> "$HOME/migrate-runs"
[ -f "$HOME/migrate-fail" ] && exit 1
exit 0
"""


def _add_migrate(speaker, name='with-migrate'):
    (speaker.work / 'pi' / 'migrate.sh').write_text(MIGRATE_STUB)
    return speaker.commit(name)


def _runs(speaker):
    runs = speaker.home / 'migrate-runs'
    return len(runs.read_text().split()) if runs.exists() else 0


def test_failed_migration_runs_again_without_a_new_version(speaker):
    speaker.set_channel('beta')
    (speaker.home / 'migrate-fail').write_text('')
    (speaker.work / 'pi' / 'systemd').mkdir()
    (speaker.work / 'pi' / 'systemd' / 'mello-update.service.template').write_text('User=__USER__')
    newest = _add_migrate(speaker)
    code, out = speaker.update()
    (speaker.home / 'units').unlink()            # as if it stopped before installing them
    assert code == 0, out                        # the update itself goes on
    assert speaker.version == newest and _runs(speaker) == 1
    assert not (speaker.home / '.mello-migrated').exists()

    (speaker.home / 'migrate-fail').unlink()     # say apt works again
    code, out = speaker.update()                 # next night: nothing new
    assert code == 0, out
    assert 'Catch-up' in out and _runs(speaker) == 2
    # the update that stopped halfway had not installed its units either
    assert '/etc/systemd/system/mello-update.service' in (speaker.home / 'units').read_text()
    assert (speaker.home / '.mello-migrated').read_text().strip() == newest

    speaker.update()                             # done: not again
    assert _runs(speaker) == 2


def test_screen_error_is_repaired_without_a_new_version(speaker):
    speaker.set_channel('beta')
    _add_migrate(speaker)
    speaker.update()
    assert _runs(speaker) == 1
    (speaker.home / '.mello-screen-error').write_text('libinput.so.10 missing')
    code, out = speaker.update()
    assert code == 0, out
    assert 'Repair' in out and _runs(speaker) == 2
    assert 'Repair: restarting the app' in out


def test_update_that_cannot_draw_the_screen_is_rolled_back(speaker):
    speaker.set_channel('beta')
    good = speaker.version
    (speaker.work / 'NOSCREEN').write_text('')
    speaker.commit('no-screen')
    code, out = speaker.update()
    assert code == 1
    assert 'cannot draw the screen' in out and 'ROLLBACK' in out
    assert speaker.version == good


def test_speaker_with_a_soloist_key_but_no_engine_setting_moves_on(speaker):
    # A reinstall kept ~/soloist (key and program) but wrote a new .env.
    speaker.set_channel('beta')
    speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    newest = speaker.commit('after')
    soloist = speaker.home / 'soloist'
    soloist.mkdir()
    (soloist / 'key').write_text('k' * 37 + '\n')
    (soloist / 'soloist').write_text('#!/bin/bash\n')
    (soloist / 'soloist').chmod(0o755)
    assert speaker.check() == ['update', 'beta', 'origin/main', newest]
    assert 'MELLO_SPOTIFY_ENGINE=soloist' in (speaker.home / 'mello' / '.env').read_text().splitlines()
    assert 'MELLO_UPDATE_CHANNEL=beta' in (speaker.home / 'mello' / '.env').read_text().splitlines()


def test_a_soloist_key_without_the_program_still_waits(speaker):
    speaker.set_channel('beta')
    last = speaker.commit('last-with-librespot')
    _drop_librespot(speaker)
    speaker.commit('after')
    (speaker.home / 'soloist').mkdir()
    (speaker.home / 'soloist' / 'key').write_text('k' * 37 + '\n')
    assert speaker.check()[3] == last


def test_failed_catch_up_is_written_down(speaker):
    speaker.set_channel('beta')
    _add_migrate(speaker)
    speaker.update()
    (speaker.home / '.mello-screen-error').write_text('libinput.so.10 missing')
    (speaker.home / 'migrate-fail').write_text('')
    code, out = speaker.update()
    assert code == 0, out
    assert _runs(speaker) == 2                   # it did run the migrations again
    status = dict(l.split('=', 1) for l in (speaker.home / '.mello-update-status').read_text().splitlines())
    assert status['result'] == 'failed' and 'migration failed' in status['message']
