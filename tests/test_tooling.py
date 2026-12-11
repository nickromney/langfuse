import hashlib
import importlib.util
import json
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

    def test_memory_warning_starts_below_six_gigabytes(self):
        self.assertIn('WARN docker memory', self.prereqs({'docker': docker('echo 5999999999')}).stdout)
        self.assertNotIn('WARN', self.prereqs({'docker': docker('echo 6000000000')}).stdout)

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

    def test_release_targets_pass_the_right_mode(self):
        # make -n prints the recipe and runs nothing.
        for target, command in (('release', './scripts/release.sh --execute "1.2.3"'), ('release-dry-run', './scripts/release.sh --dry-run "1.2.3"'),
                                ('release-tag', './scripts/release_tag.sh --execute "1.2.3"'), ('release-tag-dry-run', './scripts/release_tag.sh --dry-run "1.2.3"'),
                                ('dist', './scripts/build-release-assets.sh "1.2.3" dist'), ('check-versions', './scripts/check-versions.sh'),
                                ('mutation', './scripts/mutation-test.py'), ('mutation-execute', './scripts/mutation-test.py --execute')):
            with self.subTest(target=target):
                self.assertEqual(self.make('-n', target, 'VERSION=1.2.3').stdout.strip(), command)
        version = (ROOT / 'VERSION').read_text().strip()
        self.assertEqual(self.make('-n', 'dist').stdout.strip(), f'./scripts/build-release-assets.sh "{version}" dist')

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


class DocumentedPinsTests(unittest.TestCase):
    """Statements in README.md, AGENTS.md and docs/versioning.md about what is pinned and where."""
    readme = (ROOT / 'README.md').read_text()
    versioning = (ROOT / 'docs/versioning.md').read_text()

    def test_image_pins_live_in_four_places_only(self):
        skipped = {'.git', '.venv', '.run', '.evidence', 'dist', 'tests', 'node_modules', '__pycache__', '.ruff_cache', '.pytest_cache'}
        found = set()
        for path in ROOT.rglob('*'):
            relative = path.relative_to(ROOT)
            if path.is_file() and not skipped & set(relative.parts) and path.suffix not in ('.md', '.svg', '.d2', '.lock', '.tgz') and path.stat().st_size < 1_000_000:
                if re.search(r'@sha256:[0-9a-f]{64}', path.read_text(errors='ignore')):
                    found.add(str(relative))
        self.assertEqual(found, {'chart/langfuse-stack/values.yaml', 'deploy/kind/otel-collector.yaml', 'kind/cluster.yaml', 'apps/otel-demo/Dockerfile'})
        # Templates take images from values through the pin check, and from nowhere else.
        for path in (ROOT / 'chart/langfuse-stack/templates').iterdir():
            for line in re.findall(r'^\s*image: .*$', path.read_text(), re.M):
                self.assertRegex(line, r'image: \{\{ include "langfuse\.(pinned" (\.Values\.images\.\w+|\$c\.image)|redisImage" \.) \}\}$')
        # The one image with no registry is the demo app, which make demo builds and loads itself.
        manifests = [m for path in sorted(ROOT.glob('apps/*/k8s/*.yaml')) for m in re.findall(r'^\s*image: (\S+)$', path.read_text(), re.M)]
        self.assertEqual(manifests, ['otel-demo:dev'])
        demo = (ROOT / 'scripts/demo.sh').read_text()
        self.assertIn('docker build -t otel-demo:dev apps/otel-demo\n', demo)
        self.assertIn('kind load docker-image otel-demo:dev --name "$CLUSTER_NAME"\n', demo)
        self.assertNotRegex(demo + (ROOT / 'Makefile').read_text(), r'docker push|docker login')

    def test_mise_pins_the_tools_the_documents_name(self):
        pinned = sorted(re.findall(r'^(\w+) = "\d+\.\d+\.\d+"$', (ROOT / 'mise.toml').read_text(), re.M))
        self.assertEqual(len(pinned), len((ROOT / 'mise.toml').read_text().splitlines()) - 1)
        names = lambda sentence: sorted(re.findall(r'\w+', sentence.lower().replace(' and ', ', ')))
        self.assertEqual(names(re.search(r'Tool versions for (.+) are pinned in `mise.toml`', self.versioning).group(1)), pinned)
        self.assertEqual(names(re.search(r'installs (.+) at the versions in `mise.toml`', self.readme).group(1)), pinned)

    def test_layout_names_every_test_file(self):
        row = re.search(r'^\| `tests/` \| (.+) \|$', self.readme, re.M).group(1)
        self.assertEqual(sorted(re.findall(r'`(test_\w+\.py)`', row)), sorted(p.name for p in (ROOT / 'tests').glob('test_*.py')))

    def test_workflow_actions_are_pinned_to_commits(self):
        uses = [line for path in sorted((ROOT / '.github/workflows').glob('*.yml')) for line in path.read_text().splitlines() if 'uses:' in line]
        self.assertGreaterEqual(len(uses), 6)
        for line in uses:
            self.assertRegex(line, r'uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$')

    def test_demo_app_dependencies_are_exact(self):
        project = (ROOT / 'apps/otel-demo/pyproject.toml').read_text()
        requirements = re.findall(r'"([A-Za-z][\w-]*)([^"\w-][^"]*)?"', '\n'.join(re.findall(r'(?ms)^(?:requires|dependencies|dev) = \[(.*?)\]', project)))
        self.assertGreaterEqual(len(requirements), 4)
        for name, constraint in requirements:
            self.assertRegex(constraint, r'^==\d+(\.\d+)+$', name)
        (version,) = {constraint.removeprefix('==') for name, constraint in requirements if name.startswith('opentelemetry-')}
        self.assertIn(f'pinned at {version} in `apps/otel-demo/pyproject.toml`', self.readme)
        self.assertIn(f'`apps/otel-demo/pyproject.toml` ({version})', self.versioning)
        self.assertTrue((ROOT / 'apps/otel-demo/uv.lock').is_file())

    def test_kubernetes_version_is_the_kind_node_version(self):
        node = re.search(r'image: kindest/node:v(\d+\.\d+\.\d+)@', (ROOT / 'kind/cluster.yaml').read_text()).group(1)
        self.assertEqual(set(re.findall(r'Kubernetes (\d+\.\d+\.\d+)', self.readme + self.versioning)), {node})
        self.assertGreaterEqual(self.readme.count(f'Kubernetes {node}'), 3)

    def test_renovate_sees_every_pin_it_is_said_to_manage(self):
        manager = json.loads((ROOT / 'renovate.json').read_text())['customManagers'][0]
        matcher = re.compile(re.sub(r'\(\?<(\w+)>', r'(?P<\1>', manager['matchStrings'][0]))
        patterns = [re.compile(pattern.strip('/')) for pattern in manager['managerFilePatterns']]
        pins = {}
        for path in ('chart/langfuse-stack/values.yaml', 'deploy/kind/otel-collector.yaml', 'kind/cluster.yaml'):
            self.assertTrue(any(pattern.search(path) for pattern in patterns), path)
            pins[path] = [f"{m['depName']}:{m['currentValue']}@{m['currentDigest']}" for m in matcher.finditer((ROOT / path).read_text())]
        every = re.findall(r'(?m)^\s+(?:\w+|- image|image): (\S+@sha256:[0-9a-f]{64})$', ''.join((ROOT / path).read_text() for path in pins))
        self.assertEqual(sorted(sum(pins.values(), [])), sorted(every))
        self.assertEqual([len(found) for found in pins.values()], [10, 1, 1])

    def test_evidence_and_build_output_are_ignored(self):
        ignored = (ROOT / '.gitignore').read_text().splitlines()
        for entry in ('.evidence/', 'dist/', '.run/'):
            self.assertIn(entry, ignored)

    def test_the_push_hook_is_the_offline_gate(self):
        hook = (ROOT / 'lefthook.yml').read_text().split('pre-push:')[1]
        self.assertIn(' make lint test check-versions\n', hook)
        self.assertNotRegex(hook, r'git push|gh |make (up|install|demo|e2e|down|release)')
        for document in (self.readme, (ROOT / 'AGENTS.md').read_text(), (ROOT / '.github/workflows/release.yml').read_text()):
            self.assertIn('make lint test check-versions', document)


class MutationToolTests(unittest.TestCase):
    """scripts/mutation-test.py: what it mutates, and that planning runs nothing."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('mutation_test', ROOT / 'scripts/mutation-test.py')
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)

    def changed(self, name, text):
        return [(operator, mutated.strip()) for _, operator, _, _, mutated in self.tool.mutants(name, text)]

    def test_bash_operators(self):
        self.assertEqual(self.changed('x.sh', '[ "$#" -eq 1 ] && [ -z "$a" ] || exit 1\n'), [
            ('AND_OR', '[ "$#" -eq 1 ] || [ -z "$a" ] || exit 1'), ('AND_OR', '[ "$#" -eq 1 ] && [ -z "$a" ] && exit 1'),
            ('NUM_CMP', '[ "$#" -ne 1 ] && [ -z "$a" ] || exit 1'), ('EMPTY', '[ "$#" -eq 1 ] && [ -n "$a" ] || exit 1'),
            ('EXIT_CODE', '[ "$#" -eq 1 ] && [ -z "$a" ] || exit 0')])
        self.assertEqual(self.changed('x.sh', 'if ! ok || [ "$a" != b ]; then return 0; fi\n'), [
            ('AND_OR', 'if ! ok && [ "$a" != b ]; then return 0; fi'), ('STR_CMP', 'if ! ok || [ "$a" = b ]; then return 0; fi'),
            ('NEGATION', 'if ok || [ "$a" != b ]; then return 0; fi'), ('EXIT_CODE', 'if ! ok || [ "$a" != b ]; then return 1; fi')])

    def test_comments_strings_and_skipped_lines_are_left_alone(self):
        self.assertEqual(self.changed('x.sh', "# a && b\necho 'a && b' # c || d\ntrue && false # mutation:skip never differs\n"), [])
        self.assertEqual(self.changed('x.py', "# a == b\nprint('a == b or c')  # not d\n'''if a == b:'''\n"), [])
        self.assertEqual(self.changed('x.sh', 'x=$(a && b)\n'), [('AND_OR', 'x=$(a || b)')])

    def test_python_in_a_heredoc_gets_python_operators(self):
        text = "python3 - <<'PY'\nif a != 1 or not b:\n    sys.exit(1)\nPY\n[ -n \"$a\" ] || exit 1\n"
        self.assertEqual([operator for operator, _ in self.changed('x.sh', text)], ['EQUALITY', 'AND_OR', 'NEGATION', 'EXIT_CODE', 'NUMBER', 'AND_OR', 'EMPTY', 'EXIT_CODE'])

    def test_every_target_and_equivalent_exists(self):
        for target, (cwd, _) in self.tool.TARGETS.items():
            self.assertTrue((ROOT / target).is_file(), target)
            self.assertTrue((ROOT / cwd).is_dir(), cwd)
        planned = {m[0] for target in self.tool.TARGETS for m in self.tool.mutants(target, (ROOT / target).read_text())}
        for ident, reason in self.tool.equivalents().items():
            self.assertIn(ident, planned)
            self.assertGreater(len(reason), 20, ident)

    def test_the_plan_runs_nothing(self):
        result = subprocess.run([str(ROOT / 'scripts/mutation-test.py'), '--file', 'scripts/release_tag.sh'], cwd='/', env={'PATH': '/usr/bin:/bin'}, text=True, capture_output=True)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('scripts/release_tag.sh:', result.stdout)
        self.assertRegex(result.stdout, r'Plan: \d+ mutants in 1 files\. Nothing was run')
        self.assertEqual(subprocess.run([str(ROOT / 'scripts/mutation-test.py'), '--file', 'README.md'], capture_output=True).returncode, 2)


if __name__ == '__main__':
    unittest.main()


class ParallelRunnerTests(unittest.TestCase):
    """tests/parallel.py, which is `make test`: the same tests as unittest's discovery, each run once."""

    RUNNER = ROOT / 'tests/parallel.py'
    PASSING = ('import unittest\n\n\nclass One(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n        cls.ready = True\n\n'
               '    def test_a(self):\n        self.assertTrue(self.ready)\n\n    def test_b(self):\n        self.assertTrue(self.ready)\n\n\n'
               'class Two(unittest.TestCase):\n    def test_c(self):\n        pass\n')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        (self.dir / 'test_sample.py').write_text(self.PASSING)

    def runner(self, *args, directory=None):
        return subprocess.run(['python3', str(self.RUNNER), *args, str(directory or self.dir)], cwd=ROOT, text=True, capture_output=True)

    def discovered(self, directory):
        listing = subprocess.run(['python3', '-c', 'import sys, unittest\ndef ids(s):\n    for t in s:\n        if isinstance(t, unittest.TestSuite):\n            yield from ids(t)\n        else:\n            yield t.id()\n'
                                  'print("\\n".join(ids(unittest.defaultTestLoader.discover(sys.argv[1]))))', str(directory)], cwd=ROOT, text=True, capture_output=True, check=True)
        return sorted(listing.stdout.split())

    def test_every_test_of_this_repository_goes_to_exactly_one_process(self):
        serial = self.discovered(ROOT / 'tests')
        self.assertGreater(len(serial), 150)
        for jobs in (1, 3, 8):
            with self.subTest(jobs=jobs):
                result = self.runner('--list', '--jobs', str(jobs), directory=ROOT / 'tests')
                handed = [line.split() for line in result.stdout.splitlines()]
                self.assertEqual(len(handed), jobs)
                self.assertEqual(sorted(name for share in handed for name in share), serial)
                # Shares differ by at most one test, and each keeps the sorted order.
                self.assertLessEqual(max(map(len, handed)) - min(map(len, handed)), 1)
                self.assertEqual(handed, [sorted(share) for share in handed])

    def test_default_number_of_processes(self):
        spec = importlib.util.spec_from_file_location('parallel', self.RUNNER)
        parallel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(parallel)
        self.assertEqual([parallel.default_jobs(cpus) for cpus in (None, 1, 4, 8, 16)], [1, 1, 4, 8, 8])

    def test_more_processes_than_tests_starts_no_idle_process(self):
        result = self.runner('--list', '--jobs', '8')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(result.stdout, 'test_sample.One.test_a\ntest_sample.One.test_b\ntest_sample.Two.test_c\n')

    def test_passing_tests_pass_however_they_are_dealt(self):
        for jobs, processes in ((1, 1), (2, 2), (8, 3)):
            with self.subTest(jobs=jobs):
                result = self.runner('--jobs', str(jobs))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(sorted(re.findall(r'^(test_\w+) \((\S+)\) \.\.\. ok$', result.stdout, re.M)),
                                 [('test_a', 'test_sample.One.test_a'), ('test_b', 'test_sample.One.test_b'), ('test_c', 'test_sample.Two.test_c')])
                self.assertRegex(result.stdout, rf'Ran 3 of 3 tests in [\d.]+s, in {processes} processes\nOK\n$')

    def test_one_failure_fails_the_run_and_the_rest_still_run(self):
        for kind, body in (('FAIL', 'self.fail("broken")'), ('ERROR', 'raise RuntimeError("broken")')):
            with self.subTest(kind=kind):
                (self.dir / 'test_bad.py').write_text(f'import unittest\n\n\nclass Bad(unittest.TestCase):\n    def test_bad(self):\n        {body}\n')
                for jobs in (1, 4):
                    result = self.runner('--jobs', str(jobs))
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(f'{kind}: test_bad (test_bad.Bad.test_bad)', result.stdout)
                    self.assertEqual(len(re.findall(r' \.\.\. ok$', result.stdout, re.M)), 3)
                    self.assertRegex(result.stdout, r'Ran 4 of 4 tests in .*\nFAILED\n$')

    def test_a_test_that_ends_its_process_is_not_counted_as_run(self):
        (self.dir / 'test_exit.py').write_text('import os\nimport unittest\n\n\nclass Exit(unittest.TestCase):\n    def test_exit(self):\n        os._exit(0)\n')
        result = self.runner('--jobs', '4')
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r'Ran 3 of 4 tests in .*\nFAILED\n$')

    def test_a_file_that_cannot_be_imported_fails_the_run(self):
        (self.dir / 'test_broken.py').write_text('import no_such_module\n')
        result = self.runner('--jobs', '4')
        self.assertEqual(result.returncode, 1)
        self.assertIn('No module named', result.stdout + result.stderr)
        self.assertIn('no_such_module', result.stdout + result.stderr)

    def test_jobs_must_be_positive(self):
        for jobs in ('0', '-1'):
            result = self.runner('--jobs', jobs)
            self.assertEqual(result.returncode, 2)
            self.assertIn('--jobs must be at least 1', result.stderr)

    def test_make_test_uses_it(self):
        planned = subprocess.run(['make', '-n', 'test'], cwd=ROOT, text=True, capture_output=True, check=True).stdout
        self.assertIn('python3 tests/parallel.py\n', planned)
        self.assertNotIn('unittest discover', planned)
