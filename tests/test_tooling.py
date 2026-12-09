import hashlib
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ('curl', 'docker', 'helm', 'kind', 'kubectl', 'openssl', 'python3')
OPTIONAL = ('git', 'node', 'ruby', 'ruff', 'shellcheck', 'uv', 'yamllint')


def docker(info='echo 9000000000', buildx='exit 0'):
    return f'case "$1" in info) {info} ;; buildx) {buildx} ;; esac'


class PrereqsTests(unittest.TestCase):
    """Run prereqs.sh with a PATH that holds nothing but stub tools."""

    @classmethod
    def setUpClass(cls):
        # Each body is written once and linked to, because macOS is slow to run a new file.
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.bodies = Path(temp.name)

    def stub(self, body):
        path = self.bodies / hashlib.sha256(body.encode()).hexdigest()
        if not path.exists():
            path.write_text(f'#!/bin/sh\n{body}\n')
            path.chmod(0o755)
        return path

    def prereqs(self, stubs=None, args=(), cwd=ROOT, script=ROOT / 'scripts/prereqs.sh'):
        stubs = {**dict.fromkeys(REQUIRED + OPTIONAL, 'exit 0'), 'docker': docker(), **(stubs or {})}
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in stubs.items():
                if body is not None:
                    (Path(tmp) / name).symlink_to(self.stub(body))
            return subprocess.run(['/bin/bash', str(script), *args], cwd=cwd, env={'PATH': tmp}, text=True, capture_output=True)

    def test_all_present(self):
        result = self.prereqs()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotRegex(result.stdout, 'FAIL|WARN')
        for tool in REQUIRED + OPTIONAL:
            self.assertIn(f'OK   {tool}\n', result.stdout)

    def test_each_required_tool_missing_or_broken(self):
        for tool in REQUIRED:
            for body in (None, 'exit 1'):
                with self.subTest(tool=tool, body=body):
                    result = self.prereqs({tool: body})
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(f'FAIL {tool} ', result.stdout)
                    self.assertEqual(result.stderr, '')

    def test_each_optional_tool_only_warns(self):
        for tool in OPTIONAL:
            for body in (None, 'exit 1'):
                with self.subTest(tool=tool, body=body):
                    result = self.prereqs({tool: body})
                    self.assertEqual(result.returncode, 0)
                    self.assertIn(f'WARN {tool} ', result.stdout)

    def test_reports_every_problem_with_no_tools_installed(self):
        result = self.prereqs(dict.fromkeys(REQUIRED + OPTIONAL))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count('FAIL'), len(REQUIRED))
        self.assertEqual(result.stdout.count('WARN'), len(OPTIONAL))
        self.assertEqual(result.stderr, '')

    def test_hints(self):
        pinned = re.findall(r'^(\w+) = ', (ROOT / 'mise.toml').read_text(), re.M)
        self.assertTrue(pinned)
        missing = dict.fromkeys(REQUIRED + OPTIONAL)
        with_mise = self.prereqs({**missing, 'mise': 'exit 0', 'brew': 'exit 0'}).stdout
        without = self.prereqs(missing).stdout
        for tool in pinned:
            self.assertRegex(with_mise, rf'(?m)\b{tool}\b.*: mise install$')
            self.assertRegex(without, rf'(?m)\b{tool}\b.*: install mise \(https://mise.jdx.dev\)')
        self.assertIn('python3: brew install python\n', with_mise)
        self.assertIn('python3: install python3 with', without)

    def test_docker_daemon_down(self):
        # Docker prints 0 to stdout when it cannot reach the daemon.
        for info in ('exit 1', 'echo 0', 'echo 0; exit 1'):
            with self.subTest(info=info):
                result = self.prereqs({'docker': docker(info)})
                self.assertEqual(result.returncode, 1)
                self.assertIn('FAIL docker daemon', result.stdout)

    def test_missing_buildx_and_low_memory_only_warn(self):
        result = self.prereqs({'docker': docker('echo 4000000000', 'exit 1')})
        self.assertEqual(result.returncode, 0)
        self.assertIn('WARN docker buildx', result.stdout)
        self.assertIn('WARN docker memory', result.stdout)

    def test_runs_from_any_directory(self):
        # mise picks versions by directory, so the tools must run in the repository.
        stub = {'helm': f'[ "$(/bin/pwd -P)" = "{ROOT}" ]'}
        for cwd, script in (('/', ROOT / 'scripts/prereqs.sh'), (ROOT / 'scripts', 'prereqs.sh'), (ROOT, 'scripts/prereqs.sh')):
            with self.subTest(cwd=cwd):
                self.assertEqual(self.prereqs(stub, cwd=cwd, script=script).returncode, 0)

    def test_arguments(self):
        result = self.prereqs(args=['--help'])
        self.assertEqual(result.returncode, 0)
        for tool in REQUIRED + OPTIONAL:
            self.assertRegex(result.stdout, rf'\b{tool}\b')
        self.assertEqual(self.prereqs(args=['--nope']).returncode, 2)


class MakefileTests(unittest.TestCase):
    targets = sorted(re.findall(r'^([a-z0-9-]+):(?!=)', (ROOT / 'Makefile').read_text(), re.M))

    def make(self, *args):
        env = {key: value for key, value in os.environ.items() if key not in ('MAKEFLAGS', 'MFLAGS', 'MAKELEVEL')}
        return subprocess.run(['make', '--no-print-directory', *args], cwd=ROOT, env=env, text=True, capture_output=True)

    def test_help_is_the_default_and_lists_every_target_sorted(self):
        self.assertIn('e2e', self.targets)
        result = self.make()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, self.make('help').stdout)
        self.assertEqual(re.findall(r'^  make (\S+)', result.stdout, re.M), self.targets)

    def test_every_target_is_phony(self):
        phony = re.search(r'^\.PHONY: (.*)$', (ROOT / 'Makefile').read_text(), re.M)[1].split()
        self.assertEqual(phony, self.targets)

    def test_e2e_runs_prereqs_first(self):
        scripts = re.findall(r'scripts/(\S+)\.sh', self.make('-n', 'e2e').stdout)
        self.assertEqual(scripts, ['prereqs', 'up', 'create-secret', 'install', 'demo', 'verify'])

    def test_unknown_target(self):
        result = self.make('nope')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('make help', result.stderr)


class ReadmeTests(unittest.TestCase):
    readme = (ROOT / 'README.md').read_text()

    def test_commands_table_lists_every_target(self):
        self.assertEqual(re.findall(r'^\| `make (\S+)` \|', self.readme, re.M), MakefileTests.targets)

    def test_tables_are_sorted(self):
        tables = re.findall(r'^\| (.+?) \|.*\n\|[-| ]+\n((?:\|.*\n)+)', self.readme, re.M)
        self.assertGreaterEqual(len(tables), 7)
        for heading, body in tables:
            if heading == '#':  # numbered in the order the checks run
                continue
            with self.subTest(table=heading):
                cells = [re.sub(r'[`\[\]]', '', row.split('|')[1]).strip().casefold() for row in body.splitlines()]
                self.assertEqual(cells, sorted(cells))


if __name__ == '__main__':
    unittest.main()
