import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(*args, cwd, ok=True, env=None):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, env=env)
    if ok and result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return result


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        for name in ('scripts/release.sh', 'scripts/release_tag.sh', 'bin/pin.sh', 'chart/langfuse-stack/Chart.yaml', 'VERSION'):
            dest = self.repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, dest)
        # The fixture always starts at 0.1.0, whatever this repository has released.
        (self.repo / 'VERSION').write_text('0.1.0\n')
        chart = self.repo / 'chart/langfuse-stack/Chart.yaml'
        chart.write_text(re.sub(r'(?m)^version: .*$', 'version: 0.1.0', chart.read_text()))
        (self.repo / 'CHANGELOG.md').write_text('# Changes\n\n## [Unreleased]\n\n- New feature\n')
        run('git', 'init', '-b', 'main', cwd=self.repo)
        for key, value in [('user.name', 'Test'), ('user.email', 'test@example.test'), ('commit.gpgsign', 'false'), ('tag.gpgsign', 'false')]:
            run('git', 'config', key, value, cwd=self.repo)
        run('git', 'add', '.', cwd=self.repo)
        run('git', 'commit', '-m', 'initial', cwd=self.repo)

    def test_release_and_tag(self):
        repo = self.repo
        release = './scripts/release.sh'
        tag = './scripts/release_tag.sh'
        self.assertNotEqual(run(release, '--execute', '0.2.0', cwd=repo, ok=False).returncode, 0)
        run('git', 'checkout', '-b', 'release', cwd=repo)
        before = run('git', 'rev-parse', 'HEAD', cwd=repo).stdout
        run(release, '--dry-run', '0.2.0', cwd=repo)
        self.assertEqual(before, run('git', 'rev-parse', 'HEAD', cwd=repo).stdout)
        self.assertEqual(run('git', 'status', '--porcelain', cwd=repo).stdout, '')
        (repo / 'dirty').write_text('dirty')
        self.assertNotEqual(run(release, '--execute', '0.2.0', cwd=repo, ok=False).returncode, 0)
        (repo / 'dirty').unlink()
        env = dict(os.environ, SKIP_CHECKS='1')
        run(release, '--execute', '0.2.0', cwd=repo, env=env)
        self.assertEqual((repo / 'VERSION').read_text(), '0.2.0\n')
        # A chart release leaves the Langfuse version alone.
        app_version = re.search(r'^appVersion: .*$', (ROOT / 'chart/langfuse-stack/Chart.yaml').read_text(), re.M).group(0)
        self.assertIn(app_version, (repo / 'chart/langfuse-stack/Chart.yaml').read_text())
        self.assertRegex((repo / 'CHANGELOG.md').read_text(), r'## \[Unreleased\]\n\n## \[0.2.0\] - \d{4}-\d{2}-\d{2}\n\n- New feature')
        self.assertEqual(run('git', 'log', '-1', '--format=%s', cwd=repo).stdout.strip(), 'chore(release): bump version to 0.2.0')
        run(release, '--execute', '0.2.0', cwd=repo, env=env)
        self.assertNotEqual(run(tag, '--execute', '0.2.0', cwd=repo, ok=False).returncode, 0)
        run('git', 'checkout', 'main', cwd=repo)
        run('git', 'merge', '--ff-only', 'release', cwd=repo)
        self.assertNotEqual(run(tag, '--execute', '0.1.0', cwd=repo, ok=False).returncode, 0)
        run(tag, '--dry-run', '0.2.0', cwd=repo)
        self.assertNotEqual(run('git', 'rev-parse', '--verify', 'refs/tags/v0.2.0', cwd=repo, ok=False).returncode, 0)
        (repo / 'dirty').touch()
        self.assertNotEqual(run(tag, '--execute', '0.2.0', cwd=repo, ok=False).returncode, 0)
        (repo / 'dirty').unlink()
        run(tag, '--execute', '0.2.0', cwd=repo)
        self.assertEqual(run('git', 'cat-file', '-t', 'v0.2.0', cwd=repo).stdout.strip(), 'tag')
        self.assertIn('Release v0.2.0', run('git', 'cat-file', '-p', 'v0.2.0', cwd=repo).stdout)
        self.assertNotEqual(run(tag, '--execute', '0.2.0', cwd=repo, ok=False).returncode, 0)
        run(release, '--execute', '0.2.0', cwd=repo, env=env)

    def test_pin(self):
        repo = self.repo
        run('git', 'tag', '-a', 'v0.1.0', '-m', 'Release', cwd=repo)
        tgz = repo.parent / (repo.name + '.tgz')
        tgz.write_bytes(b'chart')
        self.addCleanup(tgz.unlink)
        lock = repo.parent / (repo.name + '.lock')
        self.addCleanup(lambda: lock.unlink(missing_ok=True))
        pin = './bin/pin.sh'
        run(pin, '--dry-run', '--version', '0.1.0', '--tgz', str(tgz), str(lock), cwd=repo)
        self.assertFalse(lock.exists())
        run(pin, '--execute', '--version', '0.1.0', '--tgz', str(tgz), str(lock), cwd=repo)
        self.assertIn('OK ', run(pin, '--check', '--tgz', str(tgz), str(lock), cwd=repo).stdout)
        self.assertIn('0.1.0\n', run(pin, '--print-sibling-chart-dir', cwd=repo).stdout)
        tgz.write_bytes(b'changed')
        self.assertIn('DRIFT ', run(pin, '--check', '--tgz', str(tgz), str(lock), cwd=repo, ok=False).stdout)
        self.assertNotEqual(run(pin, '--execute', '--version', 'main', str(lock), cwd=repo, ok=False).returncode, 0)
        run('git', 'tag', '-d', 'v0.1.0', cwd=repo)
        self.assertNotEqual(run(pin, '--check', str(lock), cwd=repo, ok=False).returncode, 0)
        self.assertIn('0.1.0+dirty', run(pin, '--print-sibling-chart-dir', cwd=repo).stdout)

    def test_version_mismatch(self):
        (self.repo / 'VERSION').write_text('9.9.9\n')
        # The version check reports mismatches before inspecting image pins.
        (self.repo / 'chart/langfuse-stack/values.yaml').write_text('images:\n\n')
        result = run('python3', str(ROOT / 'scripts/lib/check_versions.py'), cwd=self.repo, ok=False)
        self.assertIn('VERSION does not match', result.stderr)

    def test_index_merge(self):
        dist = self.repo / 'dist'
        dist.mkdir()
        run('helm', 'package', str(ROOT / 'chart/langfuse-stack'), '-d', str(dist), cwd=self.repo)
        old = self.repo / 'old.yaml'
        old.write_text('apiVersion: v1\nentries:\n  previous:\n    - apiVersion: v2\n      name: previous\n      version: 0.0.1\n      urls: [https://example.test/previous.tgz]\n')
        version = (ROOT / 'VERSION').read_text().strip()
        run(str(ROOT / 'scripts/build-helm-index.sh'), str(dist), f'https://example.test/v{version}', str(old), cwd=self.repo)
        index = (dist / 'index.yaml').read_text()
        self.assertIn(f'https://example.test/v{version}/langfuse-stack-{version}.tgz', index)
        self.assertIn('https://example.test/previous.tgz', index)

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
