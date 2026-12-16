import base64
import http.server
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

from test_platform_contract import yaml_docs
from test_release import clean_env, stub

ROOT = Path(__file__).resolve().parent.parent
SYSTEM_PATH = '/usr/bin:/bin'
CLUSTER_TOOLS = ('kind', 'kubectl', 'helm', 'docker')
LOCAL_SERVERS = ('https://127.0.0.1:6443', 'https://localhost:6443', 'https://[::1]:6443', 'http://127.0.0.1:8080',
                 'https://127.0.0.1', 'https://localhost', 'https://127.0.0.1:6443/')
REMOTE_SERVERS = ('https://example.invalid:443', 'https://10.0.0.1:6443', 'https://127.0.0.2:6443', 'https://127.0.0.1.example.com:6443',
                  'https://localhost.example.com', 'https://example.com/127.0.0.1', 'https://example.com?https://127.0.0.1',
                  'https://127.0.0.1:6443@example.com', 'https://127x0x0x1:6443', 'https://127.0.0.1:6443/path', 'https://[::2]:6443',
                  'ftp://127.0.0.1', '127.0.0.1:6443', 'https://127.0.0.1:port', '')


@unittest.skipIf(any(shutil.which(tool, path=SYSTEM_PATH) for tool in CLUSTER_TOOLS), 'a real cluster tool is on the system path')
class KindGuard(unittest.TestCase):
    """Run the scripts with stub cluster tools and nothing else on PATH but the system directories.

    Every stub writes its command line to a log and changes nothing, so the log
    is the whole of what a script tried to do to a cluster.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.bin = self.tmp / 'bin'
        self.log = self.tmp / 'log'
        self.cluster('langfuse-dev')
        for tool in ('helm', 'docker'):
            self.tool(tool)
        stub(self.bin, 'kubectl', f'''echo "kubectl $*" >> "{self.log}"
[ "$1 $2 $3" = "config view -o" ] || exit 0
[ ! -e "{self.tmp}/kubectl-fails" ] || exit 1
name=$(printf '%s' "$4" | sed -n 's/.*@\\.name=="\\([^"]*\\)".*/\\1/p')
case "$4" in
  'jsonpath={{.contexts['*'].context.cluster}}') cat "{self.tmp}/contexts/$name" 2>/dev/null ;;
  'jsonpath={{.clusters['*'].cluster.server}}') cat "{self.tmp}/clusters/$name" 2>/dev/null ;;
esac
exit 0''')

    def tool(self, name, body='exit 0'):
        stub(self.bin, name, f'echo "{name} $*" >> "{self.log}"\n{body}')

    def cluster(self, name, server='https://127.0.0.1:6443', listed=None, context_cluster=None):
        """Describe one kind cluster to the stubs: what kind lists, and what kubeconfig says of its context."""
        listed = '\n'.join([name] if listed is None else listed)
        self.tool('kind', f'[ "$1 $2" != "get clusters" ] || printf \'%s\\n\' "{listed}"')
        for directory, key, value in (('contexts', f'kind-{name}', context_cluster or f'kind-{name}'), ('clusters', context_cluster or f'kind-{name}', server)):
            (self.tmp / directory).mkdir(exist_ok=True)
            (self.tmp / directory / key).write_text(value)

    def run_bash(self, *command, **env):
        return subprocess.run(command, cwd=ROOT, env=clean_env(PATH=f'{self.bin}:{SYSTEM_PATH}', **env), text=True, capture_output=True, timeout=30)

    def guard(self, **env):
        return self.run_bash('bash', '-c', 'source scripts/common.sh; assert_local_kind', **env)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def refused(self, message, **env):
        result = self.guard(**env)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', message + '\n'))


class KindGuardTests(KindGuard):
    """scripts/common.sh: the scripts act only on a kind cluster whose API server is on loopback."""

    def test_accepts_a_listed_cluster_on_loopback(self):
        for server in LOCAL_SERVERS:
            with self.subTest(server=server):
                self.cluster('langfuse-dev', server)
                result = self.guard()
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        self.assertEqual(self.calls()[-3:], [
            'kind get clusters',
            'kubectl config view -o jsonpath={.contexts[?(@.name=="kind-langfuse-dev")].context.cluster}',
            'kubectl config view -o jsonpath={.clusters[?(@.name=="kind-langfuse-dev")].cluster.server}'])

    def test_refuses_an_api_server_that_is_not_on_loopback(self):
        for server in REMOTE_SERVERS:
            with self.subTest(server=server):
                self.cluster('langfuse-dev', server)
                self.refused('Refusing non-local API server')

    def test_refuses_a_cluster_kind_does_not_list(self):
        for listed in ([], ['other'], ['langfuse-dev-2', 'my-langfuse-dev'], ['LANGFUSE-DEV']):
            with self.subTest(listed=listed):
                self.cluster('langfuse-dev', listed=listed)
                self.refused('Kind cluster not found')
        self.tool('kind', 'echo langfuse-dev; exit 1')
        self.refused('Kind cluster not found')

    def test_finds_the_cluster_among_several(self):
        # kind writes one name at a time. A reader that stops at the first match
        # must not turn the writer's SIGPIPE into "no such cluster".
        self.tool('kind', 'echo langfuse-dev; sleep 0.3; echo other; sleep 0.3; echo third')
        self.assertEqual(self.guard().returncode, 0)
        self.cluster('langfuse-dev', listed=['first', 'langfuse-dev', 'third'])
        self.assertEqual(self.guard().returncode, 0)

    def test_refuses_a_context_that_names_another_cluster(self):
        self.cluster('langfuse-dev', context_cluster='production')
        self.refused('Context cluster does not match kind cluster')
        (self.tmp / 'contexts/kind-langfuse-dev').unlink()
        self.refused('Context cluster does not match kind cluster')

    def test_refuses_when_kubectl_fails(self):
        (self.tmp / 'kubectl-fails').touch()
        result = self.guard()
        self.assertEqual((result.returncode, result.stdout), (1, ''))
        # Reading the context works, reading the server does not.
        (self.tmp / 'kubectl-fails').unlink()
        stub(self.bin, 'kubectl', 'case "$4" in *contexts*) echo kind-langfuse-dev ;; *) echo https://127.0.0.1:6443; exit 1 ;; esac')
        self.assertEqual(self.guard().returncode, 1)

    def test_cluster_name_picks_the_context(self):
        self.cluster('other', listed=['langfuse-dev', 'other'])
        result = self.run_bash('bash', '-c', 'source scripts/common.sh; assert_local_kind; k get pods; h list; echo "$CONTEXT"', CLUSTER_NAME='other')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'kind-other\n', ''))
        self.assertEqual(self.calls()[-2:], ['kubectl --context kind-other get pods', 'helm --kube-context kind-other list'])
        # The default cluster is not the one that was checked.
        self.cluster('other', 'https://example.invalid:443', listed=['langfuse-dev', 'other'])
        self.refused('Refusing non-local API server', CLUSTER_NAME='other')

    def test_default_cluster_name(self):
        for env in ({}, {'CLUSTER_NAME': ''}):
            result = self.run_bash('bash', '-c', 'source scripts/common.sh; echo "$CLUSTER_NAME $CONTEXT $PWD"', **env)
            self.assertEqual(result.stdout, f'langfuse-dev kind-langfuse-dev {ROOT}\n')

    def test_cluster_name_must_be_a_plain_name(self):
        for name in ('bad/context', 'Upper', '-lead', 'trail-', 'a b', 'a;b', 'a.b', 'a_b', '$(id)', 'x\ny'):
            with self.subTest(name=name):
                result = self.run_bash('bash', '-c', 'source scripts/common.sh; echo sourced', CLUSTER_NAME=name)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', 'Invalid cluster name\n'))
        for name in ('a', 'a1', '1a', 'a-b', 'langfuse-dev'):
            with self.subTest(name=name):
                self.assertEqual(self.run_bash('bash', '-c', 'source scripts/common.sh; echo "$CONTEXT"', CLUSTER_NAME=name).stdout, f'kind-{name}\n')


class ClusterScriptTests(KindGuard):
    """AGENTS.md: scripts must only operate against verified local kind contexts."""
    scripts = ('create-secret', 'demo', 'down', 'install', 'up', 'verify')
    reads = ('kind get clusters', 'kubectl config view -o ')

    def test_every_cluster_script_is_covered(self):
        found = sorted(p.stem for p in (ROOT / 'scripts').glob('*.sh') if re.search(r'^\s*(k|h|kind|kubectl|helm|docker) ', p.read_text(), re.M) and p.name != 'common.sh')
        # The two build scripts run helm on local files only, and prereqs.sh only asks each tool for its version.
        self.assertEqual(found, sorted(self.scripts + ('build-helm-index', 'build-release-assets', 'prereqs')))
        for name in self.scripts:
            self.assertIn('source "$(dirname "$0")/common.sh"\n', (ROOT / f'scripts/{name}.sh').read_text())

    def test_no_script_acts_on_a_remote_or_mismatched_cluster(self):
        evidence = sorted((ROOT / '.evidence').glob('*')) if (ROOT / '.evidence').exists() else None
        for case, arrange, message in (('remote API server', lambda: self.cluster('langfuse-dev', 'https://203.0.113.10:6443'), 'Refusing non-local API server'),
                                       ('context of another cluster', lambda: self.cluster('langfuse-dev', context_cluster='production'), 'Context cluster does not match kind cluster')):
            arrange()
            for name in self.scripts:
                with self.subTest(script=name, case=case):
                    self.log.write_text('')
                    result = self.run_bash(f'scripts/{name}.sh')
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', message + '\n'))
                    self.assertEqual([call for call in self.calls() if not call.startswith(self.reads)], [])
        self.assertEqual(sorted((ROOT / '.evidence').glob('*')) if (ROOT / '.evidence').exists() else None, evidence)

    def test_only_up_acts_without_a_cluster_and_only_to_create_it(self):
        self.cluster('langfuse-dev', listed=['other'])
        for name in self.scripts:
            with self.subTest(script=name):
                self.log.write_text('')
                result = self.run_bash(f'scripts/{name}.sh')
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', 'Kind cluster not found\n'))
                created = ['kind get clusters', 'kind create cluster --name langfuse-dev --config kind/cluster.yaml'] if name == 'up' else []
                self.assertEqual(self.calls(), created + ['kind get clusters'])

    def test_up_keeps_an_existing_cluster_and_pins_metrics_server(self):
        self.tool('kind', 'echo langfuse-dev; sleep 0.3; echo other')
        result = self.run_bash('scripts/up.sh')
        self.assertEqual(result.returncode, 0, result.stderr)
        version = re.search(r'^METRICS_SERVER_CHART_VERSION=(\S+)$', (ROOT / 'scripts/common.sh').read_text(), re.M).group(1)
        self.assertEqual([call for call in self.calls() if not call.startswith(self.reads)], [
            'kubectl --context kind-langfuse-dev cluster-info',
            'helm --kube-context kind-langfuse-dev upgrade --install metrics-server metrics-server --repo https://kubernetes-sigs.github.io/metrics-server/ '
            f'--version {version} --namespace kube-system --set args={{--kubelet-insecure-tls}} --wait'])

    def test_down_deletes_only_the_named_local_cluster(self):
        self.cluster('scratch', listed=['langfuse-dev', 'scratch'])
        result = self.run_bash('scripts/down.sh', CLUSTER_NAME='scratch')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1], 'kind delete cluster --name scratch')
        self.assertEqual([call for call in self.calls() if call.startswith('kind delete')], ['kind delete cluster --name scratch'])


class InstallScriptTests(KindGuard):
    """scripts/create-secret.sh and scripts/install.sh (make install), against a kubectl stub that keeps Secrets in a directory."""

    def setUp(self):
        super().setUp()
        self.store = self.tmp / 'secrets'
        guard = (self.bin / 'kubectl').read_text().replace('[ "$1 $2 $3" = "config view -o" ] || exit 0', '[ "$1 $2 $3" = "config view -o" ] || { shift 2; store "$@"; exit; }')
        (self.bin / 'kubectl').write_text(guard.replace('#!/bin/sh\n', f'''#!/bin/sh
store() {{
  case "$*" in
    *"get secret langfuse-runtime -o jsonpath={{.data."*)
      key=${{7#jsonpath=\\{{.data.}}; key=${{key%\\}}}}
      [ -d "{self.store}/langfuse-runtime" ] || {{ echo "secrets \\"langfuse-runtime\\" not found" >&2; return 1; }}
      [ ! -f "{self.store}/langfuse-runtime/$key" ] || base64 < "{self.store}/langfuse-runtime/$key" | tr -d '\\n' ;;
    *"create secret generic "*)
      mkdir -p "{self.store}/$6"
      for argument in "$@"; do
        case "$argument" in --from-file=*) pair=${{argument#--from-file=}}; cp "${{pair#*=}}" "{self.store}/$6/${{pair%%=*}}" ;; esac
      done ;;
  esac
}}
''', 1))
        self.values = yaml_docs((ROOT / 'chart/langfuse-stack/values.yaml').read_text())[0]

    def secrets(self, name):
        return {path.name: path.read_text() for path in (self.store / name).iterdir()}

    def create(self):
        result = self.run_bash('scripts/create-secret.sh')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        return self.secrets(self.values['existingSecret'])

    def test_creates_every_key_the_chart_reads_and_prints_none(self):
        runtime = self.create()
        # oidc-client-secret comes from an identity provider, which the kind proof does not run.
        self.assertEqual(sorted([*runtime, 'oidc-client-secret']), sorted(self.values['secretKeys'].values()))
        for key, value in runtime.items():
            if key == 'database-url':
                self.assertEqual(value, f'postgresql://langfuse:{runtime["postgres-password"]}@langfuse-postgres:5432/langfuse')
            else:
                # The chart README asks for 64 hexadecimal characters for the encryption key, and 8 characters or more for the password.
                # Langfuse refuses to start unless the project secret key starts with sk-lf-.
                pattern = {'s3-access-key-id': r'^[0-9a-f]{16}$', 'init-project-secret-key': r'^sk-lf-[0-9a-f]{64}$'}.get(key, r'^[0-9a-f]{64}$')
                self.assertRegex(value, pattern, key)
        self.assertEqual(len(set(runtime.values())), len(runtime))
        public = 'pk-lf-demo:' + runtime['init-project-secret-key']
        self.assertEqual(self.secrets('langfuse-otlp-auth'), {'basic-auth': 'Basic ' + base64.b64encode(public.encode()).decode()})
        calls = '\n'.join(self.calls())
        for value in runtime.values():
            self.assertNotIn(value, calls)
        context = 'kubectl --context kind-langfuse-dev'
        for namespace in ('langfuse', 'observability'):
            self.assertIn(f'{context} create namespace {namespace} --dry-run=client -o yaml\n', calls)
            self.assertIn(f'{context} label namespace {namespace} pod-security.kubernetes.io/enforce=restricted pod-security.kubernetes.io/enforce-version=latest --overwrite\n', calls)
        self.assertIn(f'{context} -n langfuse create secret generic langfuse-runtime --from-file=', calls)
        self.assertIn(f'{context} -n observability create secret generic langfuse-otlp-auth --from-file=basic-auth=', calls)
        self.assertEqual([call for call in self.calls() if ' delete ' in call], [])

    def test_a_second_run_keeps_every_value(self):
        first = self.create()
        auth = self.secrets('langfuse-otlp-auth')
        self.assertEqual(self.create(), first)
        self.assertEqual(self.secrets('langfuse-otlp-auth'), auth)

    def test_a_project_secret_key_langfuse_refuses_stops_the_script(self):
        self.create()
        key = self.store / 'langfuse-runtime/init-project-secret-key'
        key.write_text('a' * 64)
        self.log.write_text('')
        result = self.run_bash('scripts/create-secret.sh')
        self.assertEqual((result.returncode, result.stdout), (1, ''))
        self.assertIn('init-project-secret-key must start with sk-lf-', result.stderr)
        self.assertNotIn('a' * 64, result.stderr)
        self.assertEqual(key.read_text(), 'a' * 64)
        self.assertEqual([call for call in self.calls() if ' create secret ' in call], [])

    def test_a_missing_or_empty_key_is_generated_and_the_rest_kept(self):
        first = self.create()
        (self.store / 'langfuse-runtime/salt').unlink()
        (self.store / 'langfuse-runtime/redis-auth').write_text('')
        (self.store / 'langfuse-runtime/database-url').write_text('')
        (self.store / 'langfuse-runtime/s3-access-key-id').unlink()
        (self.store / 'langfuse-runtime/postgres-password').write_text('kept-password')
        second = self.create()
        for key in ('salt', 'redis-auth'):
            self.assertRegex(second[key], r'^[0-9a-f]{64}$')
            self.assertNotEqual(second[key], first[key])
        self.assertRegex(second['s3-access-key-id'], r'^[0-9a-f]{16}$')
        self.assertEqual(second['database-url'], 'postgresql://langfuse:kept-password@langfuse-postgres:5432/langfuse')
        changed = {'salt', 'redis-auth', 's3-access-key-id', 'database-url', 'postgres-password'}
        self.assertEqual({k: v for k, v in second.items() if k not in changed}, {k: v for k, v in first.items() if k not in changed})
        # An external database URL is kept as it is.
        (self.store / 'langfuse-runtime/database-url').write_text('postgresql://user:secret@db.example:5432/langfuse?sslmode=require')
        self.assertEqual(self.create()['database-url'], 'postgresql://user:secret@db.example:5432/langfuse?sslmode=require')

    def install(self, **env):
        self.log.write_text('')
        result = self.run_bash('scripts/install.sh', **env)
        return result, [call for call in self.calls() if not call.startswith(ClusterScriptTests.reads)]

    def test_install_uses_the_kind_overlay_and_the_chosen_engine(self):
        for env, engine in (({}, 'redis'), ({'REDIS_ENGINE': ''}, 'redis'), ({'REDIS_ENGINE': 'valkey'}, 'valkey')):
            with self.subTest(env=env):
                result, calls = self.install(**env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(calls, [
                    f'helm --kube-context kind-langfuse-dev upgrade --install langfuse chart/langfuse-stack -n langfuse -f deploy/kind/values.yaml --set redis.engine={engine} --wait --timeout 15m',
                    'kubectl --context kind-langfuse-dev apply -f deploy/kind/otel-collector.yaml',
                    'kubectl --context kind-langfuse-dev -n observability rollout status deployment/otel-collector --timeout=5m'])

    def test_a_failed_install_stops_before_the_collector(self):
        self.tool('helm', 'exit 1')
        result, calls = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertEqual([call for call in calls if ' apply ' in call or 'rollout' in call], [])
        self.assertEqual(len(calls), 3)
        # The diagnostics that follow may fail too; the install still reports failure.
        (self.bin / 'kubectl').write_text((self.bin / 'kubectl').read_text().replace('store "$@"; exit;', 'exit 7;'))
        result, calls = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertEqual([call.split()[3:5] for call in calls[1:]], [['get', 'pods,pvc'], ['get', 'events']])
        # A collector that cannot be applied fails the install as well.
        self.tool('helm')
        self.assertNotEqual(self.install()[0].returncode, 0)


def write_json(path, data):
    path.write_text(json.dumps(data))
    return str(path)


class HelperTests(unittest.TestCase):
    """The Python helpers that scripts/verify.sh runs."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def python(self, script, *args, stdin=None):
        return subprocess.run(['python3', str(ROOT / script), *args], cwd=self.tmp, input=stdin, text=True, capture_output=True, timeout=60)

    # scripts/lib/write_summary.py

    def summary(self, text):
        (self.tmp / 'summary.txt').write_text(text)
        result = self.python('scripts/lib/write_summary.py', 'summary.txt', 'summary.json', '1.2.3', '4.5.6', 'kind-test', 'v1.30', 'valkey', 'START', 'FINISH')
        return result, json.loads((self.tmp / 'summary.json').read_text()) if (self.tmp / 'summary.json').exists() else None

    def test_summary_records_every_check_and_the_run(self):
        result, summary = self.summary('1 PASS First check\n2 FAIL Second check (with detail)\n3 SKIP Third\n4 PASS Fourth\n')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(summary, {
            'schema': 1, 'chart_version': '1.2.3', 'app_version': '4.5.6', 'cluster': 'kind-test', 'kubernetes_version': 'v1.30',
            'redis_engine': 'valkey', 'started_at': 'START', 'finished_at': 'FINISH',
            'checks': [{'id': 1, 'name': 'First check', 'status': 'PASS'}, {'id': 2, 'name': 'Second check (with detail)', 'status': 'FAIL'},
                       {'id': 3, 'name': 'Third', 'status': 'SKIP'}, {'id': 4, 'name': 'Fourth', 'status': 'PASS'}],
            'passed': 2, 'failed': 1, 'skipped': 1, 'result': 'FAIL'})
        self.assertTrue((self.tmp / 'summary.json').read_text().endswith('}\n'))

    def test_summary_result_is_pass_only_without_failures(self):
        for text, expected in (('1 PASS A\n', 'PASS'), ('1 PASS A\n2 SKIP B\n', 'PASS'), ('1 SKIP A\n', 'PASS'), ('', 'PASS'),
                               ('1 FAIL A\n', 'FAIL'), ('1 PASS A\n2 PASS B\n3 FAIL C\n', 'FAIL')):
            with self.subTest(text=text):
                _, summary = self.summary(text)
                self.assertEqual(summary['result'], expected)
                self.assertEqual(summary['passed'] + summary['failed'] + summary['skipped'], len(summary['checks']))

    def test_summary_rejects_an_unknown_status(self):
        for text in ('1 PASSED A\n', '1 pass A\n', '1 PASS A\n2 ERROR B\n', 'x PASS A\n', '1 PASS\n'):
            with self.subTest(text=text):
                result, summary = self.summary(text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(summary)

    # scripts/check-memory.py

    def memory(self, containers, top):
        """CONTAINERS maps pod/container to its memory limit (or None); TOP is the `kubectl top` text."""
        pods = {}
        for key, limit in containers.items():
            pod, container = key.split('/')
            spec = {'name': container, 'resources': {'limits': {'memory': limit}}} if limit else {'name': container}
            pods.setdefault(pod, {'metadata': {'name': pod}, 'spec': {'containers': []}})['spec']['containers'].append(spec)
        (self.tmp / 'top.txt').write_text(top)
        return self.python('scripts/check-memory.py', write_json(self.tmp / 'pods.json', {'items': list(pods.values())}), 'top.txt')

    def test_memory_compares_each_container_with_its_limit(self):
        result = self.memory({'web-1/web': '1536Mi', 'web-1/proxy': '64Mi', 'db-0/db': '512Mi', 'db-0/sidecar': None, 'job-x/job': '32Mi'},
                             'web-1 web 12m 838Mi\nweb-1 proxy 1m 65Mi\n\ndb-0 db 3m 52Mi\ndb-0 sidecar 1m 900Mi\nother-9 web 1m 9000Mi\n')
        self.assertEqual(result.stdout, 'web-1/web: 838Mi / 1536Mi: PASS\nweb-1/proxy: 65Mi / 64Mi: FAIL\ndb-0/db: 52Mi / 512Mi: PASS\njob-x/job: missing / 32Mi: FAIL\n')
        self.assertEqual((result.returncode, result.stderr), (1, ''))

    def test_memory_passes_when_every_limit_holds(self):
        result = self.memory({'a/a': '1Gi', 'a/b': None}, 'a a 1m 1Gi\na b 1m 5Gi\n')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'a/a: 1Gi / 1Gi: PASS\n', ''))
        self.assertEqual(self.memory({'a/a': None}, '').returncode, 0)

    def test_memory_one_failure_fails_the_check_wherever_it_is(self):
        for top in ('a a 1m 2Mi\nb b 1m 1Mi\n', 'a a 1m 1Mi\nb b 1m 2Mi\n'):
            with self.subTest(top=top):
                self.assertEqual(self.memory({'a/a': '1Mi', 'b/b': '1Mi'}, top).returncode, 1)

    def test_memory_fails_when_a_metric_is_missing(self):
        for top in ('', 'a other 1m 1Mi\n', 'other a 1m 1Mi\n'):
            with self.subTest(top=top):
                result = self.memory({'a/a': '1Gi'}, top)
                self.assertEqual((result.returncode, result.stdout), (1, 'a/a: missing / 1Gi: FAIL\n'))

    def test_memory_units(self):
        # (usage, limit, within the limit)
        for usage, limit, ok in (('1024Mi', '1Gi', True), ('1025Mi', '1Gi', False), ('1Gi', '1024Mi', True), ('1000M', '1G', True), ('1001M', '1G', False),
                                 ('1G', '1Gi', True), ('1Gi', '1G', False), ('1000Mi', '1G', False), ('954Mi', '1G', False), ('953Mi', '1G', True),
                                 ('1024Ki', '1Mi', True), ('1025Ki', '1Mi', False), ('1000K', '1M', True), ('1024', '1Ki', True), ('1025', '1Ki', False),
                                 ('1000', '1K', True), ('1001', '1K', False), ('1.5Gi', '1536Mi', True), ('1.5Gi', '1535Mi', False),
                                 ('1Ti', '1024Gi', True), ('1Ti', '1023Gi', False), ('1Pi', '1024Ti', True), ('1Ei', '1023Pi', False), ('1T', '1000G', True),
                                 ('1P', '999T', False), ('1E', '1000P', True), ('1500m', '2', True), ('2500m', '2', False), ('1000m', '1', True),
                                 ('9', '10', True), ('10', '9', False), ('2Mi', '10Ki', False)):
            with self.subTest(usage=usage, limit=limit):
                result = self.memory({'a/a': limit}, f'a a 1m {usage}\n')
                self.assertEqual((result.returncode, result.stdout), (0 if ok else 1, f'a/a: {usage} / {limit}: {"PASS" if ok else "FAIL"}\n'))

    def test_memory_rejects_a_quantity_it_cannot_read(self):
        for usage, limit in (('lots', '1Gi'), ('1Gi', '1GiB'), ('-1Mi', '1Gi'), ('1Mi', '1mi'), ('1Mi', 'Gi'), ('1Mi', '1Gi\n2')):
            with self.subTest(usage=usage, limit=limit):
                result = self.memory({'a/a': limit}, f'a a 1m {usage}\n')
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('PASS', result.stdout)

    # scripts/lib/check_login.py

    def langfuse(self, password='correct-password', callback=302, session=None):
        """Serve the three NextAuth routes the script uses, on loopback. Returns (base URL, requests seen)."""
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body='', headers=()):
                self.send_response(status)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self):
                seen.append(('GET', self.path, self.headers.get('Cookie')))
                if self.path == '/api/auth/csrf':
                    self.reply(200, '{"csrfToken": "token-1"}', [('Set-Cookie', 'csrf=token-1; Path=/')])
                elif self.path == '/api/auth/session':
                    signed_in = 'session=good' in (self.headers.get('Cookie') or '')
                    self.reply(200, session if session is not None else json.dumps({'user': {'email': 'admin@example.test'}} if signed_in else {}))
                else:
                    self.reply(404)

            def do_POST(self):
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers['Content-Length'])).decode()))
                seen.append(('POST', self.path, form))
                good = form == {'csrfToken': 'token-1', 'email': 'admin@example.test', 'password': password, 'json': 'true'}
                if self.path != '/api/auth/callback/credentials':
                    self.reply(404)
                elif callback != 302:
                    self.reply(callback)
                elif good:
                    # Langfuse redirects to its public URL, which nothing listens on here.
                    self.reply(302, headers=[('Set-Cookie', 'session=good; Path=/'), ('Location', 'http://127.0.0.1:9/elsewhere')])
                else:
                    self.reply(401)

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}', seen

    def login(self, base, action='login', email='admin@example.test', password='correct-password', jar='jar'):
        return self.python('scripts/lib/check_login.py', action, base, email, jar, stdin=password)

    def test_login_signs_in_and_saves_the_session(self):
        base, seen = self.langfuse()
        result = self.login(base)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        self.assertEqual([(method, path) for method, path, _ in seen], [('GET', '/api/auth/csrf'), ('POST', '/api/auth/callback/credentials'), ('GET', '/api/auth/session')])
        self.assertIn('session=good', seen[2][2])
        self.assertIn('good', (self.tmp / 'jar').read_text())
        # The saved session is enough on its own, and is for that user only.
        del seen[:]
        self.assertEqual(self.login(base, 'session', password='').returncode, 0)
        self.assertEqual([(method, path) for method, path, _ in seen], [('GET', '/api/auth/session')])
        self.assertEqual(self.login(base, 'session', email='other@example.test').returncode, 1)

    def test_login_refused(self):
        base, _ = self.langfuse()
        for kwargs in ({'password': 'wrong-password'}, {'password': ''}, {'email': 'other@example.test'}):
            with self.subTest(**kwargs):
                result = self.login(base, **kwargs)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', ''))
        self.assertEqual(self.login(base, 'session').returncode, 1)

    def test_session_without_a_user_is_not_signed_in(self):
        for body in ('null', '{}', '{"user": null}', '{"user": {}}', '{"user": {"email": "ADMIN@example.test"}}', '{"user": {"email": null}}'):
            with self.subTest(session=body):
                base, _ = self.langfuse(session=body)
                self.assertEqual(self.login(base).returncode, 1)

    def test_a_check_that_cannot_run_is_not_a_refusal(self):
        cases = {'no saved session': lambda: self.login(self.langfuse()[0], 'session', jar='missing-jar'),
                 'server error on sign-in': lambda: self.login(self.langfuse(callback=500)[0]),
                 'not found on sign-in': lambda: self.login(self.langfuse(callback=404)[0]),
                 'session is not JSON': lambda: self.login(self.langfuse(session='<html>')[0]),
                 'nothing listening': lambda: self.login('http://127.0.0.1:9'),
                 'wrong arguments': lambda: self.python('scripts/lib/check_login.py', 'login')}
        for name, attempt in cases.items():
            with self.subTest(case=name):
                result = attempt()
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertNotEqual(result.stderr, '')


class ScriptTests(unittest.TestCase):
    def test_upgrade_inventory_validation(self):
        source = (ROOT / 'scripts/verify.sh').read_text()
        body = source[source.index('inventory_valid()'):source.index('check_upgrade()')]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pods'
            path.write_text(''.join(f'langfuse-{name}-123 uid\n' for name in ('web', 'worker', 'clickhouse', 'postgres', 'redis')))
            run = lambda: subprocess.run(['bash', '-c', body + '\ninventory_valid "$1"', '_', str(path)], capture_output=True)
            self.assertEqual(run().returncode, 0)
            path.write_text('')
            self.assertNotEqual(run().returncode, 0)
        self.assertIn('rows=$(k -n langfuse get pods', source)

    def test_verify_probes_and_counts(self):
        source = (ROOT / 'scripts/verify.sh').read_text()
        self.assertLess(source.index('object_baseline=$(object_count'), source.index('\ncheck_ingestion\n'))
        for text in ('count > object_baseline', 'nslookup langfuse-web.langfuse.svc', 'kubernetes.default.svc 443', 'default observability', 'langfuse-object-store 8333', 'seq 1 120'):
            self.assertIn(text, source)
        listing = (ROOT / 'scripts/lib/list-events.js').read_text()
        self.assertIn('NextContinuationToken', listing)
        self.assertIn('console.log(total + count)', listing)

    def test_paginated_object_count(self):
        script = r"""
const EventEmitter = require('events');
const http = require('http');
let calls = 0;
http.get = (url, opts, cb) => {
  calls++;
  if (calls === 2 && !url.search.includes('continuation-token=abc')) process.exit(3);
  const response = new EventEmitter();
  response.statusCode = 200;
  process.nextTick(() => {
    cb(response);
    response.emit('data', calls === 1 ? '<Key>a</Key><NextContinuationToken>abc</NextContinuationToken>' : '<Key>b</Key><Key>c</Key>');
    response.emit('end');
  });
  return new EventEmitter();
};
require('./scripts/lib/list-events.js');
"""
        env = dict(os.environ, LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT='http://localhost:8333', LANGFUSE_S3_EVENT_UPLOAD_BUCKET='test', LANGFUSE_S3_EVENT_UPLOAD_REGION='us-east-1', LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY='secret', LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID='key')
        result = subprocess.run(['node', '-e', script], cwd=ROOT, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '3')

    def test_portability_and_instructions(self):
        scripts = ''.join(p.read_text() for p in (ROOT / 'scripts').glob('*.sh'))
        for forbidden in ("sed -i ''", 'date -v', 'base64 -D'):
            self.assertNotIn(forbidden, scripts)
        self.assertIn("tr -d '\\n'", scripts)
        agents = (ROOT / 'AGENTS.md').read_text()
        for pin in ('values.yaml', 'collector manifest', 'cluster configuration', 'apps/otel-demo/Dockerfile', 'metrics-server'):
            self.assertIn(pin, agents)
        self.assertIn('two-part tags', (ROOT / 'chart/langfuse-stack/templates/_helpers.tpl').read_text())

    def test_metrics_and_renovate(self):
        up = (ROOT / 'scripts/up.sh').read_text()
        self.assertIn('--version "$METRICS_SERVER_CHART_VERSION"', up)
        self.assertIn('--kubelet-insecure-tls', up)
        config = json.loads((ROOT / 'renovate.json').read_text())
        self.assertTrue(config['pinDigests'])
        matcher = config['customManagers'][0]['matchStrings'][0].replace('(?<depName>', '(?P<depName>').replace('(?<currentValue>', '(?P<currentValue>').replace('(?<currentDigest>', '(?P<currentDigest>')
        self.assertTrue(re.search(matcher, 'image: kindest/node:v1.36.4@sha256:' + 'a' * 64))
        self.assertEqual(config['customManagers'][1]['datasourceTemplate'], 'helm')
        result = subprocess.run(['python3', 'scripts/lib/check_versions.py'], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('metrics-server chart 3.13.1', result.stdout)
