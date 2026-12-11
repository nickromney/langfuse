import datetime
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
RELEASE = './scripts/release.sh'
TAG = './scripts/release_tag.sh'
PIN = './bin/pin.sh'
CHART = 'chart/langfuse-stack/Chart.yaml'
RECORD = 'scripts/lib/version_of_record.py'
BAD_VERSIONS = ('', 'main', '1.2', '1.2.3.4', 'v1.2.3', '01.2.3', '1.02.3', '1.2.03', '1.2.3-rc1', '1.2.x', ' 1.2.3')
DIGEST = 'sha256:' + 'a' * 64


def clean_env(**extra):
    """The caller's environment, without the git state a hook exports and without the user's git configuration."""
    local = subprocess.run(['git', 'rev-parse', '--local-env-vars'], text=True, capture_output=True, check=True).stdout.split()
    env = {key: value for key, value in os.environ.items() if key not in local and key not in ('MAKEFLAGS', 'MFLAGS', 'MAKELEVEL')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
    env.update(extra)
    return env


def run(*args, cwd, ok=True, env=None):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, env=env or clean_env())
    if ok and result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return result


def stub(directory, name, body):
    """Put an executable shell script called NAME in DIRECTORY."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(f'#!/bin/sh\n{body}\n')
    path.chmod(0o755)
    return path


class Fixture(unittest.TestCase):
    """A throwaway git repository at 0.1.0 that holds copies of the release scripts."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = pathlib.Path(self.temp.name).resolve()
        self.repo = self.base / 'repo'
        for name in ('scripts/release.sh', 'scripts/release_tag.sh', RECORD, 'bin/pin.sh', CHART, 'VERSION'):
            dest = self.repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, dest)
        # The fixture always starts at 0.1.0, whatever this repository has released.
        (self.repo / 'VERSION').write_text('0.1.0\n')
        chart = self.repo / CHART
        chart.write_text(re.sub(r'(?m)^version: .*$', 'version: 0.1.0', chart.read_text()))
        (self.repo / 'CHANGELOG.md').write_text('# Changes\n\n## [Unreleased]\n\n- New feature\n\n## [0.1.0] - 2026-01-01\n\n- First\n')
        self.git('init', '-b', 'main')
        for key, value in [('user.name', 'Test'), ('user.email', 'test@example.test'), ('commit.gpgsign', 'false'), ('tag.gpgsign', 'false')]:
            self.git('config', key, value)
        self.commit('initial')

    def git(self, *args, ok=True):
        return run('git', *args, cwd=self.repo, ok=ok).stdout.strip()

    def commit(self, message):
        self.git('add', '.')
        self.git('commit', '-m', message)

    def state(self):
        """Everything a script could change: commits, branches, tags and the working tree."""
        return self.git('for-each-ref'), self.git('rev-parse', 'HEAD'), self.git('status', '--porcelain')

    def refused(self, *command, message, env=None, unchanged=True):
        """Run a command that must fail with MESSAGE and leave the repository alone."""
        before = unchanged and self.state()
        result = run(*command, cwd=self.repo, ok=False, env=env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(unchanged and self.state(), before)
        return result


class ReleaseTests(Fixture):
    env = clean_env(SKIP_CHECKS='1')

    def release(self, *args, ok=True, env=None):
        return run(RELEASE, *args, cwd=self.repo, ok=ok, env=env or self.env)

    def test_release_and_tag(self):
        repo = self.repo
        self.refused(RELEASE, '--execute', '0.2.0', message='branch other than main', env=self.env)
        self.git('checkout', '-b', 'release')
        before = self.state()
        self.assertIn('Plan: ', self.release('--dry-run', '0.2.0').stdout)
        self.assertEqual(self.state(), before)
        (repo / 'dirty').write_text('dirty')
        self.refused(RELEASE, '--execute', '0.2.0', message='Working tree is dirty', env=self.env)
        (repo / 'dirty').unlink()
        self.release('--execute', '0.2.0')
        self.assertEqual((repo / 'VERSION').read_text(), '0.2.0\n')
        # A chart release leaves the Langfuse version alone.
        self.assertEqual((repo / CHART).read_text(), re.sub(r'(?m)^version: .*$', 'version: 0.2.0', (ROOT / CHART).read_text()))
        today = datetime.date.today().isoformat()
        self.assertEqual((repo / 'CHANGELOG.md').read_text(), f'# Changes\n\n## [Unreleased]\n\n## [0.2.0] - {today}\n\n- New feature\n\n## [0.1.0] - 2026-01-01\n\n- First\n')
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'chore(release): bump version to 0.2.0')
        self.assertEqual(self.git('show', '--format=', '--name-only', 'HEAD').split(), ['CHANGELOG.md', 'VERSION', CHART])
        self.assertEqual(self.git('rev-list', '--count', 'main..HEAD'), '1')
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.refused(TAG, '--execute', '0.2.0', message='Wrong branch')
        self.git('checkout', 'main')
        self.git('merge', '--ff-only', 'release')
        self.refused(TAG, '--execute', '0.1.0', message='Version mismatch')
        before = self.state()
        dry = run(TAG, '--dry-run', '0.2.0', cwd=repo).stdout
        self.assertEqual(dry, 'Plan: create annotated tag v0.2.0\nnext: git push origin v0.2.0\n')
        self.assertEqual(run(TAG, '0.2.0', cwd=repo).stdout, dry)  # a dry run is the default
        self.assertEqual(self.state(), before)
        (repo / 'dirty').touch()
        self.refused(TAG, '--execute', '0.2.0', message='Working tree is dirty')
        (repo / 'dirty').unlink()
        self.assertEqual(run(TAG, '--execute', '0.2.0', cwd=repo).stdout, dry)
        self.assertEqual(self.git('cat-file', '-t', 'v0.2.0'), 'tag')
        self.assertIn('Release v0.2.0', self.git('cat-file', '-p', 'v0.2.0'))
        self.assertEqual(self.git('rev-parse', 'v0.2.0^{commit}'), self.git('rev-parse', 'main'))
        self.assertEqual(self.git('tag'), 'v0.2.0')
        self.refused(TAG, '--execute', '0.2.0', message='Tag already exists')
        self.refused(TAG, '--dry-run', '0.2.0', message='Tag already exists')

    def test_usage(self):
        self.git('checkout', '-b', 'release')
        before = self.state()
        for script in (RELEASE, TAG):
            for args in [()] + [('--execute', v) for v in BAD_VERSIONS] + [('--dry-run', 'main'), ('--execute',), ('--execute', '0.2.0', 'extra'), ('0.2.0', '--execute'), ('--force', '0.2.0')]:
                with self.subTest(script=script, args=args):
                    self.refused(script, *args, message='usage: ', env=self.env, unchanged=False)
        self.assertEqual(self.state(), before)

    def test_dry_run_is_the_default(self):
        self.git('checkout', '-b', 'release')
        before = self.state()
        self.assertEqual(self.release('0.2.0').stdout, self.release('--dry-run', '0.2.0').stdout)
        self.assertEqual(self.state(), before)

    def test_a_dry_run_applies_the_same_guards(self):
        self.refused(RELEASE, '--dry-run', '0.2.0', message='branch other than main', env=self.env)
        self.git('checkout', '-b', 'release')
        (self.repo / 'dirty').touch()
        self.refused(RELEASE, '--dry-run', '0.2.0', message='Working tree is dirty', env=self.env)

    def test_detached_head_is_refused(self):
        self.git('checkout', '--detach')
        self.refused(RELEASE, '--execute', '0.2.0', message='Detached HEAD', env=self.env)
        self.refused(TAG, '--execute', '0.1.0', message='Wrong branch')

    def already_released(self, mode='--execute'):
        before = self.state()
        result = self.release(mode, '0.2.0')
        self.assertEqual(result.stdout, 'Release 0.2.0 already exists\n')
        self.assertEqual(self.state(), before)

    def test_a_release_is_prepared_once(self):
        self.git('checkout', '-b', 'release')
        self.release('--execute', '0.2.0')
        for mode in ('--execute', '--dry-run'):
            self.already_released(mode)
        # The release commit counts wherever it is, and whatever state this checkout is in.
        self.git('checkout', '-b', 'other', 'main')
        (self.repo / 'dirty').touch()
        self.already_released()
        self.git('checkout', 'main')
        self.already_released()

    def test_a_tag_alone_marks_the_release_as_made(self):
        self.git('checkout', '-b', 'release')
        self.git('tag', 'v0.2.0')
        self.already_released()
        # Another version's tag and commit do not.
        self.release('--execute', '0.2.1')
        self.assertEqual((self.repo / 'VERSION').read_text(), '0.2.1\n')
        self.release('--execute', '0.3.0')
        self.assertEqual((self.repo / 'VERSION').read_text(), '0.3.0\n')

    def test_a_release_is_found_in_a_long_history(self):
        # git log writes one commit at a time. A reader that stops at the first
        # match must not turn the writer's SIGPIPE into "no such release".
        self.git('checkout', '-b', 'release')
        self.release('--execute', '0.2.0')
        old = ''.join(f'commit refs/heads/old\ncommitter Test <test@example.test> {1000000000 + n} +0000\ndata 400\n{n:0400d}\n' for n in range(300))
        subprocess.run(['git', 'fast-import', '--quiet'], cwd=self.repo, input=old, text=True, check=True, env=clean_env())
        self.assertIn('chore(release): bump version to 0.2.0', self.git('log', '--all', '-2', '--format=%s').splitlines())
        for _ in range(5):
            self.already_released()

    def broken(self, message):
        self.commit('break')
        self.git('checkout', '-b', 'release')
        result = self.refused(RELEASE, '--execute', '0.2.0', message=message, env=self.env)
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'break')
        return result

    def test_a_refused_version_change_stops_the_release(self):
        # What is refused is VersionOfRecordTests' business; here, that release.sh stops on it.
        chart = self.repo / CHART
        chart.write_text(re.sub(r'(?m)^version: .*\n', '', chart.read_text()))
        self.broken('Chart version missing')

    def test_the_commit_holds_exactly_the_files_that_carry_the_version(self):
        self.git('checkout', '-b', 'release')
        self.release('--execute', '0.2.0')
        listed = run('python3', RECORD, 'files', cwd=self.repo).stdout.split()
        self.assertEqual(sorted(self.git('show', '--name-only', '--format=').split()), sorted(listed))
        self.assertEqual(run('python3', RECORD, 'read', cwd=self.repo).stdout, '0.2.0\n')

    def test_release_needs_the_list_of_files(self):
        (self.repo / RECORD).write_text('')
        self.commit('no list')
        self.git('checkout', '-b', 'release')
        self.refused(RELEASE, '--execute', '0.2.0', message='Cannot list the files that carry the version', env=self.env)

    def checks(self, **extra):
        """Give the fixture a Makefile that logs each check target, then release."""
        log = self.base / 'checks.log'
        (self.repo / 'Makefile').write_text('lint test check-versions:\n\t@echo $@ >> "$(CHECK_LOG)"\n\t@test "$@" != "$(FAIL)"\n')
        self.commit('makefile')
        self.git('checkout', '-b', 'release')
        result = self.release('--execute', '0.2.0', ok=False, env=clean_env(CHECK_LOG=str(log), **extra))
        return result, log.read_text().split() if log.exists() else []

    def test_checks_run_before_the_commit(self):
        result, ran = self.checks()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ran, ['lint', 'test', 'check-versions'])
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'chore(release): bump version to 0.2.0')

    def test_a_failing_check_stops_the_commit(self):
        for failing in ('lint', 'test', 'check-versions'):
            with self.subTest(failing=failing):
                self.setUp()
                result, ran = self.checks(FAIL=failing)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(ran[-1], failing)
                self.assertEqual(self.git('log', '-1', '--format=%s'), 'makefile')
                self.assertEqual(self.git('tag'), '')

    def test_a_failed_release_leaves_the_tree_as_it_was(self):
        # All or nothing: whether a check or the commit fails, nothing of the release stays behind.
        for failure in ('check', 'commit'):
            with self.subTest(failure=failure):
                self.setUp()
                if failure == 'commit':
                    self.git('config', 'commit.gpgsign', 'true')
                    self.git('config', 'gpg.program', 'false')
                (self.repo / 'Makefile').write_text('lint test check-versions:\n\t@test "$@" != "$(FAIL)"\n')
                self.git('add', '.')
                self.git('-c', 'commit.gpgsign=false', 'commit', '-m', 'makefile')
                self.git('checkout', '-b', 'release')
                before = self.state()
                result = self.release('--execute', '0.2.0', ok=False, env=clean_env(FAIL='test' if failure == 'check' else ''))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.git('diff', '--cached', '--name-only'), '')
                self.assertEqual((self.repo / 'VERSION').read_text(), '0.1.0\n')
                self.assertIn('nothing was changed', result.stderr)
                # The same release then goes through once the cause is gone.
                self.git('config', 'commit.gpgsign', 'false')
                self.release('--execute', '0.2.0', env=clean_env())
                self.assertEqual(self.git('log', '-1', '--format=%s'), 'chore(release): bump version to 0.2.0')
                self.assertEqual(self.git('status', '--porcelain'), '')

    def test_skip_checks_runs_none(self):
        for value, expected in (('1', []), ('0', ['lint', 'test', 'check-versions']), ('true', ['lint', 'test', 'check-versions'])):
            with self.subTest(SKIP_CHECKS=value):
                self.setUp()
                result, ran = self.checks(SKIP_CHECKS=value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(ran, expected)

    def tag_ready(self):
        self.git('checkout', '-b', 'release')
        self.release('--execute', '0.2.0')
        self.git('checkout', 'main')
        self.git('merge', '--ff-only', 'release')

    def test_tag_needs_version_file_and_chart_to_agree(self):
        self.tag_ready()
        for name, text in (('VERSION', '0.2.1\n'), (CHART, (self.repo / CHART).read_text().replace('version: 0.2.0', 'version: 0.2.1'))):
            with self.subTest(changed=name):
                original = (self.repo / name).read_text()
                (self.repo / name).write_text(text)
                self.commit('drift in ' + name)
                for version in ('0.2.0', '0.2.1'):
                    self.refused(TAG, '--execute', version, message='Version mismatch')
                (self.repo / name).write_text(original)
                self.commit('restore ' + name)
        run(TAG, '--execute', '0.2.0', cwd=self.repo)

    def test_tag_branch_can_be_named(self):
        self.tag_ready()
        self.git('checkout', '-b', 'stable')
        self.refused(TAG, '--execute', '0.2.0', message='Wrong branch')
        self.git('checkout', 'main')
        self.refused(TAG, '--execute', '0.2.0', message='Wrong branch', env=clean_env(TAG_BRANCH='stable'))
        self.git('checkout', 'stable')
        run(TAG, '--execute', '0.2.0', cwd=self.repo, env=clean_env(TAG_BRANCH='stable'))
        self.assertEqual(self.git('tag'), 'v0.2.0')

    def test_scripts_never_push(self):
        # RELEASING.md: the tag is pushed by hand. A remote that records every push proves it.
        remote = self.base / 'remote.git'
        run('git', 'init', '--bare', '-b', 'main', str(remote), cwd=self.base)
        self.git('remote', 'add', 'origin', str(remote))
        self.tag_ready()
        run(TAG, '--execute', '0.2.0', cwd=self.repo)
        self.assertEqual(run('git', 'for-each-ref', cwd=remote).stdout, '')


class PinTests(Fixture):
    """bin/pin.sh. curl is always a stub, so no test can reach the network."""

    def setUp(self):
        super().setUp()
        self.git('tag', '-a', 'v0.1.0', '-m', 'Release')
        self.commit_id = self.git('rev-parse', 'HEAD')
        self.tgz = self.base / 'langfuse-stack-0.1.0.tgz'
        self.tgz.write_bytes(b'chart')
        self.sha = hashlib.sha256(b'chart').hexdigest()
        self.lock = self.base / 'langfuse-stack.lock'
        self.curl_log = self.base / 'curl.log'
        self.curl('exit 22')

    def curl(self, body):
        stub(self.base / 'bin', 'curl', f'echo "$@" >> "{self.curl_log}"\n{body}')

    def downloads(self):
        return self.curl_log.read_text().splitlines() if self.curl_log.exists() else []

    def pin(self, *args, ok=True):
        return run(PIN, *args, cwd=self.repo, ok=ok, env=clean_env(PATH=f'{self.base / "bin"}:{os.environ["PATH"]}'))

    def lock_text(self, version='0.1.0', commit=None, sha=None):
        return (f'chart langfuse-stack\nversion {version}\norigin github.com/nickromney/langfuse\nref v{version}\n'
                f'commit {commit or self.commit_id}\nsha256 langfuse-stack-{version}.tgz {sha or self.sha}\n')

    def write(self):
        self.pin('--execute', '--version', '0.1.0', '--tgz', str(self.tgz), str(self.lock))

    def drift(self, *args, reason):
        result = self.pin('--check', *args, str(self.lock), ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, f'DRIFT {self.lock}: {reason}\n')

    def fine(self, *args):
        self.assertEqual(self.pin('--check', *args, str(self.lock)).stdout, f'OK {self.lock}\n')

    def test_pin(self):
        plan = self.pin('--dry-run', '--version', '0.1.0', '--tgz', str(self.tgz), str(self.lock))
        self.assertEqual(plan.stdout, f'Plan: pin v0.1.0 ({self.commit_id}) in {self.lock}\n')
        self.assertFalse(self.lock.exists())
        self.assertEqual(self.pin('--version', '0.1.0', '--tgz', str(self.tgz), str(self.lock)).stdout, plan.stdout)
        self.assertFalse(self.lock.exists())
        self.write()
        # docs/consuming.md shows these six lines.
        self.assertEqual(self.lock.read_text(), self.lock_text())
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), ['bin', 'langfuse-stack-0.1.0.tgz', 'langfuse-stack.lock', 'repo'])
        self.fine('--tgz', str(self.tgz))
        self.fine()
        self.tgz.write_bytes(b'changed')
        self.drift('--tgz', str(self.tgz), reason='sha256 mismatch')
        self.drift('--tgz', str(self.base / 'missing.tgz'), reason='sha256 mismatch')
        self.fine()
        self.assertEqual(self.downloads(), [])

    def test_the_digest_can_be_given(self):
        self.pin('--execute', '--version', '0.1.0', '--sha256', 'b' * 64, str(self.lock))
        self.assertEqual(self.lock.read_text(), self.lock_text(sha='b' * 64))
        self.assertEqual(self.downloads(), [])

    def test_execute_downloads_the_published_digest(self):
        self.curl(f'echo "{self.sha}  langfuse-stack-0.1.0.tgz"')
        self.pin('--dry-run', '--version', '0.1.0', str(self.lock))
        self.assertEqual(self.downloads(), [])
        self.pin('--execute', '--version', '0.1.0', str(self.lock))
        self.assertEqual(self.lock.read_text(), self.lock_text())
        self.assertEqual(self.downloads(), ['-fsSL https://github.com/nickromney/langfuse/releases/download/v0.1.0/langfuse-stack-0.1.0.tgz.sha256'])

    def test_a_bad_download_writes_no_lock(self):
        for body in ('exit 22', f'echo "{self.sha}  langfuse-stack-0.1.1.tgz"', 'echo "nonsense  langfuse-stack-0.1.0.tgz"',
                     f'echo "{self.sha}"', f'echo "{self.sha}  langfuse-stack-0.1.0.tgz"; exit 22', 'true'):
            with self.subTest(curl=body):
                self.curl(body)
                self.assertNotEqual(self.pin('--execute', '--version', '0.1.0', str(self.lock), ok=False).returncode, 0)
                self.assertEqual([p.name for p in self.base.iterdir() if p.name.startswith('langfuse-stack.lock')], [])

    def test_pin_refusals(self):
        lock, tgz = str(self.lock), str(self.tgz)
        cases = [
            (('--execute', '--version', '0.1.0', '--sha256', 'b' * 63, lock), 'Invalid sha256'),
            (('--execute', '--version', '0.1.0', '--sha256', 'B' * 64, lock), 'Invalid sha256'),
            (('--dry-run', '--version', '0.1.0', '--sha256', 'b' * 65, lock), 'Invalid sha256'),
            (('--execute', '--version', '0.1.0', '--sha256', self.sha, '--tgz', tgz, lock), 'Choose --sha256 or --tgz'),
            (('--execute', '--version', '0.2.0', '--tgz', tgz, lock), 'Release tag missing'),
            (('--execute', '--version', '0.1.0', '--tgz', tgz), 'usage: '),
            (('--execute', '--version', '0.1.0', '--tgz', tgz, lock, lock + '2'), 'usage: '),
            (('--execute', '--tgz', tgz, lock), 'usage: '),
            (('--execute', '--tgz', tgz, lock, '--version'), 'Missing argument for --version'),
            (('--execute', '--version', '0.1.0', lock, '--sha256'), 'Missing argument for --sha256'),
            (('--execute', '--version', '0.1.0', lock, '--tgz'), 'Missing argument for --tgz'),
            (('--execute', '--version', '0.1.0', '--tgz', tgz, '--force', lock), 'Unknown option: --force'),
            (('--dry-run', '--version', '0.1.0', lock), None),
        ] + [(('--execute', '--version', v, '--tgz', tgz, lock), 'usage: ') for v in BAD_VERSIONS]
        for args, message in cases:
            with self.subTest(args=args):
                result = self.pin(*args, ok=False)
                self.assertEqual(result.returncode, 0 if message is None else 1, result.stderr)
                self.assertIn(message or '', result.stderr)
                self.assertFalse(self.lock.exists())
        self.assertEqual(self.pin('--execute', '--version', '0.1.0', str(self.lock), ok=False).returncode, 1)
        self.assertEqual(self.pin('--execute', '--version', '0.1.0', '--tgz', str(self.base / 'missing.tgz'), str(self.lock), ok=False).returncode, 1)
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), ['bin', 'curl.log', 'langfuse-stack-0.1.0.tgz', 'repo'])

    def test_a_lightweight_tag_can_be_pinned_to_its_commit(self):
        self.git('tag', 'v0.4.0')
        self.pin('--execute', '--version', '0.4.0', '--tgz', str(self.tgz), str(self.lock))
        self.assertEqual(self.lock.read_text(), self.lock_text(version='0.4.0'))

    def test_the_lock_records_the_commit_not_the_tag_object(self):
        self.write()
        self.assertNotEqual(self.git('rev-parse', 'v0.1.0'), self.commit_id)
        self.assertIn(f'\ncommit {self.commit_id}\n', self.lock.read_text())

    def test_check_reports_a_moved_or_missing_tag(self):
        self.write()
        (self.repo / 'later').touch()
        self.commit('later')
        self.fine()
        self.git('tag', '-f', '-a', 'v0.1.0', '-m', 'Moved')
        self.drift(reason='tag commit changed')
        self.drift('--tgz', str(self.tgz), reason='tag commit changed')
        self.git('tag', '-d', 'v0.1.0')
        self.drift(reason='tag missing')
        self.lock.unlink()
        self.drift(reason='lock missing')

    def test_check_rejects_a_malformed_lock(self):
        good = self.lock_text()
        lines = good.splitlines()
        bad = {
            'empty': '',
            'no version': good.replace('version 0.1.0\n', 'version\n'),
            'bad version': good.replace('version 0.1.0', 'version 0.1'),
            'two versions': good.replace('ref v0.1.0', 'version 0.1.0'),
            'short commit': good.replace(self.commit_id, self.commit_id[:39]),
            'commit not hex': good.replace(self.commit_id, 'g' * 40),
            'short digest': good.replace(self.sha, self.sha[:63]),
            'digest not hex': good.replace(self.sha, 'Z' * 64),
            'seven lines': good + 'extra line\n',
            'five lines': '\n'.join(lines[:3] + lines[4:]) + '\n',
            'duplicated line': good + lines[0] + '\n',
            'another chart': good.replace('chart langfuse-stack', 'chart other-stack'),
            'another origin': good.replace('origin github.com/nickromney/langfuse', 'origin github.com/evil/langfuse'),
            'ref for another version': good.replace('ref v0.1.0', 'ref v0.1.1'),
            'archive for another version': good.replace('langfuse-stack-0.1.0.tgz', 'langfuse-stack-0.1.1.tgz'),
            'missing chart line': good.replace('chart langfuse-stack\n', 'chart\n'),
            'missing origin line': good.replace('origin github.com/nickromney/langfuse\n', 'origin\n'),
            'missing ref line': good.replace('ref v0.1.0\n', 'ref\n'),
        }
        for name, text in bad.items():
            with self.subTest(lock=name):
                self.lock.write_text(text)
                self.drift(reason='invalid lock')
                self.drift('--tgz', str(self.tgz), reason='invalid lock')
        self.lock.write_text(good)
        self.fine('--tgz', str(self.tgz))

    def test_check_online_compares_the_published_digest(self):
        self.write()
        published = f'echo "{self.sha}  langfuse-stack-0.1.0.tgz"'
        self.curl(published)
        self.fine('--online')
        self.assertEqual(self.downloads(), ['-fsSL https://github.com/nickromney/langfuse/releases/download/v0.1.0/langfuse-stack-0.1.0.tgz.sha256'])
        for body in ('exit 22', published.replace(self.sha, 'c' * 64), published.replace('0.1.0', '0.1.1'), published + '; exit 22'):
            with self.subTest(curl=body):
                self.curl(body)
                self.drift('--online', reason='sha256 mismatch or download failed')
        # A local archive is checked in preference to the network.
        self.curl_log.unlink()
        self.fine('--online', '--tgz', str(self.tgz))
        self.assertEqual(self.downloads(), [])

    def test_check_reports_every_lock(self):
        self.write()
        other = self.base / 'other.lock'
        other.write_text(self.lock_text(sha='d' * 64))
        missing = self.base / 'missing.lock'
        for locks, code in (((self.lock, other, missing), 1), ((missing, self.lock), 1), ((other, self.lock), 1), ((self.lock, self.lock), 0)):
            with self.subTest(locks=[p.name for p in locks]):
                result = self.pin('--check', '--tgz', str(self.tgz), *map(str, locks), ok=False)
                expected = {self.lock: f'OK {self.lock}', other: f'DRIFT {other}: sha256 mismatch', missing: f'DRIFT {missing}: lock missing'}
                self.assertEqual(result.stdout.splitlines(), [expected[p] for p in locks])
                self.assertEqual(result.returncode, code)
        result = self.pin('--check', ok=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', 'No lock files\n'))

    def test_sibling_chart_dir(self):
        sibling = lambda: self.pin('--print-sibling-chart-dir').stdout
        chart = f'{self.repo}/chart/langfuse-stack\n'
        self.assertEqual(sibling(), chart + '0.1.0\n')
        self.assertTrue((self.repo / 'chart/langfuse-stack/Chart.yaml').is_file())
        (self.repo / 'untracked').touch()
        self.assertEqual(sibling(), chart + '0.1.0+dirty\n')
        (self.repo / 'untracked').unlink()
        (self.repo / 'VERSION').write_text('0.1.1\n')
        self.assertEqual(sibling(), chart + '0.1.1+dirty\n')
        self.commit('bump')
        # Clean, but not at the tag for VERSION.
        self.assertEqual(sibling(), chart + '0.1.1+dirty\n')
        self.git('tag', '-a', 'v0.1.1', '-m', 'Release')
        self.assertEqual(sibling(), chart + '0.1.1\n')
        (self.repo / 'later').touch()
        self.commit('past the tag')
        self.assertEqual(sibling(), chart + '0.1.1+dirty\n')
        # At a release tag, but not the one VERSION names.
        self.git('tag', '-a', 'v9.9.9', '-m', 'Release')
        self.assertEqual(sibling(), chart + '0.1.1+dirty\n')
        self.git('checkout', '--detach', 'v0.1.0')
        self.assertEqual(sibling(), chart + '0.1.0\n')
        self.assertEqual(self.downloads(), [])


class VersionOfRecordTests(unittest.TestCase):
    """scripts/lib/version_of_record.py: the files that carry the version, read and written in one place."""

    CHANGELOG = '# Changes\n\n## [Unreleased]\n\n- New feature\n\n## [0.1.0] - 2026-01-01\n\n- First\n'
    CHART_TEXT = 'apiVersion: v2\nname: langfuse-stack\nversion: 0.1.0\nappVersion: "4.5.6"\ndependencies:\n  - name: other\n    version: 9.9.9\n'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = pathlib.Path(temp.name)
        (self.tree / CHART).parent.mkdir(parents=True)
        self.write(VERSION='0.1.0\n', chart=self.CHART_TEXT, changelog=self.CHANGELOG)

    def write(self, **texts):
        for key, text in texts.items():
            (self.tree / {'VERSION': 'VERSION', 'chart': CHART, 'changelog': 'CHANGELOG.md'}[key]).write_text(text)

    def texts(self):
        return [(self.tree / name).read_text() for name in ('VERSION', CHART, 'CHANGELOG.md')]

    def record(self, *args):
        return run('python3', str(ROOT / RECORD), *args, cwd=self.tree, ok=False)

    def refused(self, *args, message):
        before = self.texts()
        result = self.record(*args)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', message + '\n'))
        self.assertEqual(self.texts(), before)

    def test_read_gives_the_version_both_files_agree_on(self):
        result = self.record('read')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '0.1.0\n', ''))

    def test_read_refuses_files_that_disagree(self):
        message = 'VERSION does not match Chart.yaml version'
        for change in ({'VERSION': '0.1.1\n'}, {'chart': self.CHART_TEXT.replace('version: 0.1.0', 'version: 0.1.1')},
                       {'chart': self.CHART_TEXT.replace('version: 0.1.0\n', '')}, {'chart': self.CHART_TEXT + 'version: 0.1.0\n'},
                       {'chart': self.CHART_TEXT.replace('version: 0.1.0', 'version: 0.1.0 # soon 0.2.0')},
                       {'VERSION': '0.1\n', 'chart': self.CHART_TEXT.replace('version: 0.1.0', 'version: 0.1')},
                       {'VERSION': '0.1.0 0.1.0\n'}, {'VERSION': ''}):
            with self.subTest(change=change):
                self.setUp()
                self.write(**change)
                self.refused('read', message=message)

    def test_read_fails_without_the_files(self):
        for name in ('VERSION', CHART):
            with self.subTest(missing=name):
                self.setUp()
                (self.tree / name).unlink()
                result = self.record('read')
                self.assertEqual((result.returncode, result.stdout), (1, ''))
                self.assertIn(name, result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_write_moves_every_file(self):
        result = self.record('write', '0.2.0')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        today = datetime.date.today().isoformat()
        self.assertEqual(self.texts(), ['0.2.0\n', self.CHART_TEXT.replace('version: 0.1.0', 'version: 0.2.0'),
                                        self.CHANGELOG.replace('## [Unreleased]\n', f'## [Unreleased]\n\n## [0.2.0] - {today}\n')])
        self.assertEqual(self.record('read').stdout, '0.2.0\n')

    def test_write_refuses_a_chart_without_exactly_one_version(self):
        for chart in (self.CHART_TEXT.replace('version: 0.1.0\n', ''), self.CHART_TEXT + 'version: 0.1.0\n'):
            with self.subTest(chart=chart):
                self.write(chart=chart)
                self.refused('write', '0.2.0', message='Chart version missing or repeated')

    def test_write_refuses_a_changelog_it_cannot_head(self):
        for changelog in ('# Changes\n\n## [0.1.0] - 2026-01-01\n', '# Changes\n\n## [Unreleased]\n\n- One\n\n## [Unreleased]\n\n- Two\n',
                          '# Changes\n\n## [Unreleased]\n\n- New\n\n## [0.2.0] - 2026-01-01\n'):
            with self.subTest(changelog=changelog):
                self.write(changelog=changelog)
                self.refused('write', '0.2.0', message='Invalid changelog headings')

    def test_only_the_exact_version_heading_blocks_a_write(self):
        self.write(changelog='# Changes\n\n## [Unreleased]\n\n- New\n\n## [0.2.01] - 2026-01-01\n\n- Mentions ## [0.2.0] in passing\n\n## [0x2y0] - 2026-01-01\n')
        self.assertEqual(self.record('write', '0.2.0').returncode, 0)
        self.assertIn('## [Unreleased]\n\n## [0.2.0] - ', self.texts()[2])

    def test_write_refuses_what_is_not_a_version(self):
        for version in BAD_VERSIONS:
            with self.subTest(version=version):
                self.refused('write', version, message='Not a version: ' + version)

    def test_files_lists_what_write_changes(self):
        before = dict(zip(('VERSION', CHART, 'CHANGELOG.md'), self.texts(), strict=True))
        result = self.record('files')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'VERSION\nchart/langfuse-stack/Chart.yaml\nCHANGELOG.md\n', ''))
        (self.tree / 'README.md').write_text('0.1.0\n')
        self.record('write', '0.2.0')
        changed = [name for name, text in before.items() if (self.tree / name).read_text() != text]
        self.assertEqual(changed, result.stdout.split())
        self.assertEqual((self.tree / 'README.md').read_text(), '0.1.0\n')

    def test_usage(self):
        for args in ((), ('write',), ('write', '0.2.0', '0.3.0'), ('read', 'x'), ('files', 'x'), ('bump', '0.2.0')):
            with self.subTest(args=args):
                self.refused(*args, message='usage: version_of_record.py read | write X.Y.Z | files')


def version_tree(root):
    """The smallest tree that check_versions.py accepts."""
    files = {
        'VERSION': '1.2.3\n',
        'chart/langfuse-stack/Chart.yaml': 'name: langfuse-stack\nversion: 1.2.3\nappVersion: "4.5.6"\n',
        'chart/langfuse-stack/values.yaml': f'commonLabels: {{}}\n\nimages:\n  web: docker.io/langfuse/langfuse:4.5.6@{DIGEST}\n  # A comment about images: these two carry the appVersion.\n  worker: docker.io/langfuse/langfuse-worker:4.5.6@{DIGEST}\n  webTls: docker.io/library/postgres:16.16-alpine@{DIGEST}\n\npublicUrl: http://localhost:3000\nother:\n  image: not-an-image\n',
        'deploy/kind/otel-collector.yaml': f'kind: Deployment\nspec:\n  containers:\n    - image: docker.io/otel/collector:0.1.0@{DIGEST}\n',
        'kind/cluster.yaml': f'nodes:\n  - role: control-plane\n    image: kindest/node:v1.36.4@{DIGEST}\n',
        'apps/demo/Dockerfile': f'FROM python:3.13.18-slim-bookworm@{DIGEST}\nUSER 1000:1000\n',
        'scripts/common.sh': 'CLUSTER_NAME=x\nMETRICS_SERVER_CHART_VERSION=3.13.1\n',
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return files


class VersionCheckTests(unittest.TestCase):
    """scripts/lib/check_versions.py, which is `make check-versions`."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = pathlib.Path(temp.name)
        self.files = version_tree(self.tree)

    def check(self, **changes):
        """Run the check after replacing text in the named files: {file stem: (old, new)}."""
        for name, text in self.files.items():
            for stem, (old, new) in changes.items():
                if pathlib.PurePath(name).stem.replace('-', '_') == stem:
                    self.assertIn(old, text)
                    text = text.replace(old, new)
            (self.tree / name).write_text(text)
        return run('python3', str(ROOT / 'scripts/lib/check_versions.py'), cwd=self.tree, ok=False)

    def test_accepts_exact_pins(self):
        result = self.check()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(result.stdout, 'Versions OK: chart 1.2.3, 6 pinned images, Langfuse 4.5.6, metrics-server chart 3.13.1\n')

    def test_this_repository_passes(self):
        result = run(str(ROOT / 'scripts/check-versions.sh'), cwd='/')
        version = (ROOT / 'VERSION').read_text().strip()
        self.assertRegex(result.stdout, rf'^Versions OK: chart {re.escape(version)}, 13 pinned images, Langfuse \d+\.\d+\.\d+, metrics-server chart [\d.]+\n$')

    def test_the_script_fails_when_the_check_does(self):
        for name in ('scripts/check-versions.sh', 'scripts/common.sh', 'scripts/lib/check_versions.py', RECORD):
            (self.tree / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.tree / name)
        self.assertEqual(run(str(self.tree / 'scripts/check-versions.sh'), cwd='/').returncode, 0)
        (self.tree / 'VERSION').write_text('1.2.4\n')
        result = run(str(self.tree / 'scripts/check-versions.sh'), cwd='/', ok=False)
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_version_must_equal_the_chart_version(self):
        for changes in ({'VERSION': ('1.2.3', '1.2.4')}, {'Chart': ('version: 1.2.3', 'version: 1.2.4')},
                        {'Chart': ('\nversion: 1.2.3', '')}, {'Chart': ('\nversion: 1.2.3', '\n  version: 1.2.3')}):
            with self.subTest(changes=changes):
                result = self.check(**changes)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', 'VERSION does not match Chart.yaml version\n'))

    def test_version_is_checked_before_the_pins(self):
        result = self.check(VERSION=('1.2.3', '9.9.9'), values=('images:', 'pictures:'))
        self.assertIn('VERSION does not match', result.stderr)

    def test_every_pin_needs_an_exact_tag_and_a_digest(self):
        places = {'values': 'docker.io/library/postgres:16.16-alpine', 'otel_collector': 'docker.io/otel/collector:0.1.0',
                  'cluster': 'kindest/node:v1.36.4', 'Dockerfile': 'python:3.13.18-slim-bookworm'}
        for stem, image in places.items():
            repository = image.rsplit(':', 1)[0]
            forms = [image, f'{repository}@{DIGEST}', f'{repository}:latest@{DIGEST}']
            if stem == 'values':
                forms += [repository, f'{repository}:4@{DIGEST}', f'{repository}:v4@{DIGEST}', f'{repository}:stable-1.2@{DIGEST}',
                          f'{image}@sha256:{"a" * 63}', f'{image}@sha256:{"A" * 64}', f'{image}@{DIGEST}a', f'{image}@md5:{"a" * 64}']
            for bad in forms:
                with self.subTest(place=stem, image=bad):
                    result = self.check(**{stem: (f'{image}@{DIGEST}', bad)})
                    self.assertEqual((result.returncode, result.stdout), (1, ''))
                    self.assertIn('Invalid versions: ', result.stderr)
                    self.assertIn(bad, result.stderr)
        for good in (f'{repository}:1.2@{DIGEST}', f'{repository}:v1.2.3.4@{DIGEST}', f'{repository}:1.2.3-alpine3.20@{DIGEST}'):
            with self.subTest(place=stem, image=good):
                self.assertEqual(self.check(**{stem: (f'{image}@{DIGEST}', good)}).returncode, 0)

    def test_web_and_worker_carry_the_app_version(self):
        for name in ('web', 'worker'):
            for tag in ('4.5.7', '4.5.60', '14.5.6'):
                with self.subTest(image=name, tag=tag):
                    image = 'docker.io/langfuse/langfuse' + ('-worker' if name == 'worker' else '')
                    result = self.check(values=(f'{image}:4.5.6@', f'{image}:{tag}@'))
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', f'Invalid versions: {name} does not match appVersion\n'))
        self.assertEqual(self.check(Chart=('appVersion: "4.5.6"', 'appVersion: "4.5.7"')).stderr, 'Invalid versions: web does not match appVersion, worker does not match appVersion\n')

    def test_every_problem_is_reported_at_once(self):
        result = self.check(cluster=(f'@{DIGEST}', ''), Dockerfile=(f'@{DIGEST}', ''), values=('langfuse-worker:4.5.6', 'langfuse-worker:4.5.7'))
        self.assertEqual(result.stderr, 'Invalid versions: kindest/node:v1.36.4, apps/demo/Dockerfile: python:3.13.18-slim-bookworm needs an exact version tag and a digest, worker does not match appVersion\n')

    def test_every_dockerfile_stage_is_checked(self):
        (self.tree / 'apps/second').mkdir()
        (self.tree / 'apps/second/Dockerfile').write_text(f'FROM golang:1.24.1@{DIGEST} AS build\nFROM scratch\n')
        result = self.check()
        self.assertEqual(result.stderr, 'Invalid versions: apps/second/Dockerfile: scratch needs an exact version tag and a digest\n')
        (self.tree / 'apps/second/Dockerfile').write_text(f'FROM golang:1.24.1@{DIGEST} AS build\n')
        self.assertIn('7 pinned images', self.check().stdout)

    def test_metrics_server_version_must_be_set(self):
        for new in ('METRICS_SERVER_CHART_VERSION=', 'METRICS_SERVER_CHART_VERSION=latest', '# METRICS_SERVER_CHART_VERSION=3.13.1', ''):
            with self.subTest(line=new):
                result = self.check(common=('METRICS_SERVER_CHART_VERSION=3.13.1', new))
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', 'Missing metrics-server chart version\n'))


class AssetTests(unittest.TestCase):
    """scripts/build-release-assets.sh (make dist) and scripts/build-helm-index.sh."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = pathlib.Path(temp.name).resolve() / 'tree'
        shutil.copytree(ROOT / 'chart', self.tree / 'chart')
        for name in ('VERSION', RECORD, 'scripts/build-release-assets.sh', 'scripts/build-helm-index.sh', 'deploy/kind/values.yaml'):
            (self.tree / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.tree / name)
        self.version = (ROOT / 'VERSION').read_text().strip()
        self.out = self.tree / 'out'  # OUTDIR is relative to the repository, as in `make dist`

    def build(self, *args, ok=True):
        return run(str(self.tree / 'scripts/build-release-assets.sh'), *args, cwd=self.tree.parent, ok=ok)

    def test_builds_the_documented_files(self):
        # README.md, RELEASING.md and docs/versioning.md list these six files.
        self.build(self.version, 'out')
        base = f'langfuse-stack-{self.version}'
        names = [base + suffix for suffix in ('-images.txt', '-kind.yaml', '-values.schema.json', '.tgz', '.tgz.sha256')] + ['SHA256SUMS']
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), sorted(names))
        digest = lambda name: hashlib.sha256((self.out / name).read_bytes()).hexdigest()
        self.assertEqual((self.out / 'SHA256SUMS').read_text().split(), [x for name in (base + '.tgz', names[0], names[1], names[2]) for x in (digest(name), name)])
        # bin/pin.sh reads this line.
        self.assertEqual((self.out / f'{base}.tgz.sha256').read_text(), f'{digest(base + ".tgz")}  {base}.tgz\n')
        images = (self.out / names[0]).read_text().splitlines()
        self.assertEqual(images, sorted(set(images)))
        self.assertGreaterEqual(len(images), 10)
        for image in images:
            self.assertRegex(image, r'^\S+:[0-9][^@\s]*@sha256:[0-9a-f]{64}$')
        self.assertEqual((self.out / names[2]).read_bytes(), (ROOT / 'chart/langfuse-stack/values.schema.json').read_bytes())
        rendered = run('helm', 'template', 'langfuse', 'chart/langfuse-stack', '-n', 'langfuse', '-f', 'deploy/kind/values.yaml', cwd=ROOT).stdout
        self.assertEqual((self.out / names[1]).read_text(), rendered)
        shown = run('helm', 'show', 'chart', str(self.out / f'{base}.tgz'), cwd=self.tree).stdout
        self.assertIn(f'\nversion: {self.version}\n', shown)

    def test_image_list_is_the_whole_images_block(self):
        values = self.tree / 'chart/langfuse-stack/values.yaml'
        text = values.read_text()
        pins = re.findall(r'(?m)^  \w+: (\S+@sha256:[0-9a-f]{64})$', text)
        # Comments in the block, even ones that end like its heading, hide nothing.
        values.write_text(text.replace('\nimages:\n', '\nimages:\n  # Every one of these images:\n').replace('\n  worker: ', '\n  # worker images:\n  worker: '))
        self.build(self.version, 'out')
        self.assertEqual((self.out / f'langfuse-stack-{self.version}-images.txt').read_text().splitlines(), sorted(pins))
        values.write_text(re.sub(r'(?ms)^images:\n.*?\n\n', 'images:\n  # none\n\n', text))
        self.assertNotEqual(self.build(self.version, 'out2', ok=False).returncode, 0)

    def test_refuses_a_version_that_is_not_the_one_of_record(self):
        chart = self.tree / 'chart/langfuse-stack/Chart.yaml'
        cases = [((), None), ((self.version,), None), ((self.version, 'out', 'extra'), None), (('v' + self.version, 'out'), None), (('9.9.9', 'out'), None)]
        cases += [((self.version, 'out'), (self.tree / 'VERSION', '9.9.9\n')), ((self.version, 'out'), (chart, chart.read_text().replace(f'version: {self.version}', 'version: 9.9.9'))),
                  (('9.9.9', 'out'), (self.tree / 'VERSION', '9.9.9\n')), (('9.9.9', 'out'), (chart, chart.read_text().replace(f'version: {self.version}', 'version: 9.9.9')))]
        for args, change in cases:
            with self.subTest(args=args, change=change and change[0].name):
                original = change and change[0].read_text()
                if change:
                    change[0].write_text(change[1])
                result = self.build(*args, ok=False)
                if change:
                    change[0].write_text(original)
                self.assertEqual(result.returncode, 1)
                self.assertRegex(result.stderr, '^(usage: |Version does not match)')
                self.assertFalse(self.out.exists())

    def index(self, *args, ok=True):
        return run(str(self.tree / 'scripts/build-helm-index.sh'), *args, cwd=self.tree.parent, ok=ok)

    def test_index_merge(self):
        dist = self.tree.parent / 'dist'
        dist.mkdir()
        run('helm', 'package', str(ROOT / 'chart/langfuse-stack'), '-d', str(dist), cwd=self.tree)
        old = self.tree.parent / 'old.yaml'
        old.write_text('apiVersion: v1\nentries:\n  previous:\n    - apiVersion: v2\n      name: previous\n      version: 0.0.1\n      urls: [https://example.test/previous.tgz]\n')
        url = f'https://example.test/v{self.version}'
        archive = f'{url}/langfuse-stack-{self.version}.tgz'
        self.index(str(dist), url)
        index = (dist / 'index.yaml').read_text()
        self.assertIn(archive, index)
        self.assertNotIn('previous', index)
        self.index(str(dist), url, str(old))
        index = (dist / 'index.yaml').read_text()
        self.assertIn(archive, index)
        self.assertIn('https://example.test/previous.tgz', index)
        (dist / 'index.yaml').unlink()
        for args in ((), (str(dist),), (str(dist), url, str(old), 'extra')):
            with self.subTest(args=len(args)):
                result = self.index(*args, ok=False)
                self.assertEqual(result.returncode, 1)
                self.assertIn('usage: ', result.stderr)
                self.assertFalse((dist / 'index.yaml').exists())


class IndexRebuildTests(unittest.TestCase):
    """scripts/rebuild-helm-index.sh, with a stub gh that serves release files from a directory."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = pathlib.Path(temp.name).resolve()
        self.releases = self.tmp / 'releases'
        self.log = self.tmp / 'gh.log'
        stub(self.tmp / 'bin', 'gh', f'''echo "$*" >> "{self.log}"
tag=$3
case "$1 $2" in
  "release list") ls "{self.releases}" ;;
  "release download") while [ "$#" -gt 0 ]; do [ "$1" != --dir ] || dir=$2; shift; done; cp "{self.releases}/$tag"/* "$dir"/ ;;
esac''')

    def release(self, tag, digest=None):
        version = tag.removeprefix('v')
        directory = self.releases / tag
        directory.mkdir(parents=True)
        if not re.fullmatch(r'\d+\.\d+\.\d+', version):
            return
        run('helm', 'package', str(ROOT / 'chart/langfuse-stack'), '--version', version, '-d', str(directory), cwd=self.tmp)
        archive = directory / f'langfuse-stack-{version}.tgz'
        (directory / (archive.name + '.sha256')).write_text(f'{digest or hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n')

    def rebuild(self, *args):
        env = clean_env(PATH=f'{self.tmp / "bin"}:{os.environ["PATH"]}', GITHUB_REPOSITORY='example/charts', TMPDIR=str(self.tmp))
        return run(str(ROOT / 'scripts/rebuild-helm-index.sh'), *args, cwd=self.tmp, ok=False, env=env)

    def test_indexes_every_published_release(self):
        for tag in ('v0.1.0', 'v0.10.0', 'v0.2.0', 'nightly', 'v1.0.0-rc1'):
            self.release(tag)
        result = self.rebuild(str(self.tmp / 'pages'))
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('Indexed 3 release(s)', result.stdout)
        self.assertEqual([p.name for p in (self.tmp / 'pages').iterdir()], ['index.yaml'])
        index = (self.tmp / 'pages/index.yaml').read_text()
        self.assertEqual(sorted(re.findall(r'(?m)^    version: (\S+)$', index)), ['0.1.0', '0.10.0', '0.2.0'])
        for version in ('0.1.0', '0.10.0', '0.2.0'):
            self.assertIn(f'    - https://github.com/example/charts/releases/download/v{version}/langfuse-stack-{version}.tgz\n', index)
            self.assertIn('    digest: ' + hashlib.sha256((self.releases / f'v{version}/langfuse-stack-{version}.tgz').read_bytes()).hexdigest() + '\n', index)
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls[0], 'release list --repo example/charts --limit 1000 --exclude-drafts --json tagName --jq .[].tagName')
        self.assertEqual(len(calls), 4)
        # Nothing is left in the temporary directory it was given.
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ['bin', 'gh.log', 'pages', 'releases'])

    def test_a_wrong_checksum_stops_the_rebuild(self):
        self.release('v0.1.0')
        self.release('v0.2.0', digest='0' * 64)
        result = self.rebuild(str(self.tmp / 'pages'))
        self.assertEqual((result.returncode, result.stderr), (1, 'Checksum mismatch for langfuse-stack-0.2.0.tgz\n'))
        self.assertEqual(list((self.tmp / 'pages').iterdir()), [])

    def test_no_release_is_an_error(self):
        self.release('nightly')
        result = self.rebuild(str(self.tmp / 'pages'))
        self.assertEqual((result.returncode, result.stderr), (1, 'No releases found\n'))
        for args in ((), ('a', 'b')):
            result = self.rebuild(*args)
            self.assertEqual(result.returncode, 1)
            self.assertIn('usage: ', result.stderr)


class DocumentationTests(unittest.TestCase):
    def test_documents_list_the_files_a_release_carries(self):
        # AssetTests.test_builds_the_documented_files pins down what the build writes.
        for name in ('README.md', 'RELEASING.md', 'docs/versioning.md'):
            text = (ROOT / name).read_text()
            for asset in ('langfuse-stack-X.Y.Z.tgz`', '.tgz.sha256`', '-images.txt`', '-kind.yaml`', '-values.schema.json`', '`SHA256SUMS`'):
                with self.subTest(document=name, asset=asset):
                    self.assertIn(asset, text)
        self.assertIn('gh release create "$GITHUB_REF_NAME" dist/* ', (ROOT / '.github/workflows/release.yml').read_text())

    def test_release_workflow_rejects_a_tag_that_is_not_the_version_of_record(self):
        # docs/versioning.md: a tag with a different chart version is a mistake, and the release workflow rejects it.
        workflow = (ROOT / '.github/workflows/release.yml').read_text()
        script = re.search(r'- name: Verify release version\n        shell: bash\n        run: \|\n((?:          .*\n)+)', workflow).group(1)
        self.assertLess(workflow.index('Verify release version'), workflow.index('gh release create'))
        self.assertLess(workflow.index('Verify release version'), workflow.index('build-release-assets.sh'))
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            (tree / 'chart/langfuse-stack').mkdir(parents=True)

            def verify(ref, kind='tag', version='1.2.3', chart='1.2.3'):
                (tree / 'VERSION').write_text(version + '\n')
                (tree / CHART).write_text(f'name: langfuse-stack\nversion: {chart}\nappVersion: "4.5.6"\n')
                # GitHub runs `shell: bash` steps with -eo pipefail.
                return run('bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script, cwd=tree, ok=False, env=clean_env(GITHUB_REF_NAME=ref, GITHUB_REF_TYPE=kind)).returncode

            self.assertEqual(verify('v1.2.3'), 0)
            for case in ({'ref': 'v1.2.4'}, {'ref': 'v1.2.3', 'version': '1.2.4'}, {'ref': 'v1.2.3', 'chart': '1.2.4'}, {'ref': 'v1.2.3', 'kind': 'branch'},
                         {'ref': '1.2.3'}, {'ref': 'main', 'kind': 'branch'}, {'ref': 'v1.2', 'version': '1.2', 'chart': '1.2'},
                         {'ref': 'v1.2.3-rc1', 'version': '1.2.3-rc1', 'chart': '1.2.3-rc1'}):
                with self.subTest(**case):
                    self.assertNotEqual(verify(**case), 0)

    def test_release_documentation(self):
        doc = (ROOT / 'RELEASING.md').read_text()
        for term in ('make release VERSION=X.Y.Z', 'make release-tag VERSION=X.Y.Z',
                     'git push origin vX.Y.Z', 'https://nickromney.github.io/langfuse',
                     'bin/pin.sh --check', '../langfuse/chart/langfuse-stack',
                     'untracked', '--print-sibling-chart-dir', 'seven-day'):
            self.assertIn(term, doc)
        self.assertIn('via `make release` only', (ROOT / 'AGENTS.md').read_text())

    def test_workflow_contract(self):
        workflow = (ROOT / '.github/workflows/release.yml').read_text()
        for term in ('fetch-depth: 0', 'make lint test check-versions', 'build-release-assets.sh',
                     'attest-build-provenance', '--generate-notes --verify-tag'):
            self.assertIn(term, workflow)
        # The tag run must not deploy Pages: the github-pages environment only accepts main.
        self.assertNotIn('deploy-pages', workflow)
        index = (ROOT / '.github/workflows/helm-index.yml').read_text()
        for term in ('workflow_run', 'workflows: [Release]', 'rebuild-helm-index.sh',
                     'configure-pages', 'upload-pages-artifact', 'deploy-pages'):
            self.assertIn(term, index)


if __name__ == '__main__':
    unittest.main()
