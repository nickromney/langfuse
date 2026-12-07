import hashlib
import itertools
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHART = ROOT / 'chart/langfuse-stack'


def run(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, text=True, capture_output=True, check=True, **kwargs).stdout


def yaml_docs(text):
    return json.loads(run('ruby', '-e', 'require "yaml"; require "json"; puts YAML.load_stream(STDIN.read).compact.to_json', input=text))


def render(*args, chart=str(CHART)):
    return yaml_docs(run('helm', 'template', 'example', chart, *args))


def pod_template(obj):
    return obj['spec']['template'] if obj['kind'] in ('Deployment', 'StatefulSet', 'Job') else None


class PlatformContract(unittest.TestCase):
    def test_render_matrix_labels_and_security(self):
        for overlay, policy, tls, bootstrap in itertools.product(('kind', 'aks', 'eks'), ('kubernetes', 'cilium', 'none'), (False, True), (False, True)):
            with self.subTest(overlay=overlay, policy=policy, tls=tls, bootstrap=bootstrap):
                args = ['-f', f'deploy/{overlay}/values.yaml', '--set', f'networkPolicy.flavor={policy}',
                        '--set', f'webTls.enabled={str(tls).lower()}', '--set', 'webTls.secretName=tls',
                        '--set', f'bootstrap.enabled={str(bootstrap).lower()}',
                        '--set', 'commonLabels.consumer=yes', '--set', 'commonLabels.app\\.kubernetes\\.io/name=bad',
                        '--set', 'commonAnnotations.owner=team', '--set', 'podLabels.extra=yes', '--set', 'podAnnotations.note=yes']
                for obj in render(*args):
                    labels = obj['metadata']['labels']
                    for key in ('name', 'instance', 'component', 'part-of', 'version', 'managed-by'):
                        self.assertIn('app.kubernetes.io/' + key, labels, obj['kind'])
                    self.assertEqual(labels['app.kubernetes.io/name'], 'langfuse')
                    self.assertEqual(labels['app.kubernetes.io/instance'], 'example')
                    self.assertIn('helm.sh/chart', labels)
                    self.assertEqual(labels['consumer'], 'yes')
                    self.assertEqual(obj['metadata']['annotations']['owner'], 'team')
                    template = pod_template(obj)
                    if not template:
                        continue
                    pl = template['metadata']['labels']
                    self.assertEqual(pl['consumer'], 'yes')
                    self.assertEqual(pl['extra'], 'yes')
                    self.assertEqual(template['metadata']['annotations']['note'], 'yes')
                    self.assertNotIn('app.kubernetes.io/version', pl)
                    self.assertNotIn('helm.sh/chart', pl)
                    spec = template['spec']
                    self.assertIs(spec['automountServiceAccountToken'], False)
                    self.assertFalse(any(spec.get(k, False) for k in ('hostNetwork', 'hostPID', 'hostIPC')))
                    self.assertFalse(any('hostPath' in volume for volume in spec.get('volumes', [])))
                    podsec = spec.get('securityContext', {})
                    for container in spec.get('initContainers', []) + spec['containers']:
                        sec = container.get('securityContext', {})
                        self.assertTrue(sec.get('runAsNonRoot', podsec.get('runAsNonRoot', False)))
                        self.assertEqual(sec.get('seccompProfile', podsec.get('seccompProfile', {})).get('type'), 'RuntimeDefault')
                        self.assertIs(sec.get('allowPrivilegeEscalation'), False)
                        self.assertIn('ALL', sec.get('capabilities', {}).get('drop', []))
                        self.assertFalse(sec.get('privileged', False))
                    if obj['kind'] != 'Job':
                        selector = obj['spec']['selector']['matchLabels']
                        self.assertEqual(selector, {'app.kubernetes.io/name': 'langfuse', 'app.kubernetes.io/component': pl['app.kubernetes.io/component']})
                    if obj['metadata']['name'] == 'langfuse-object-store':
                        self.assertEqual(podsec['runAsUser'], 1000)
                        self.assertTrue(spec['containers'][0]['securityContext']['readOnlyRootFilesystem'])
                        self.assertIn('/tmp', [x['mountPath'] for x in spec['containers'][0]['volumeMounts']])

    def test_recorded_selectors(self):
        name = 'app.kubernetes.io/name'
        component = 'app.kubernetes.io/component'
        for policy in ('kubernetes', 'cilium'):
            objects = render('-f', 'deploy/kind/values.yaml', '--set', f'networkPolicy.flavor={policy}', '--set', 'webTls.enabled=true', '--set', 'webTls.secretName=tls', '--set', 'bootstrap.enabled=true')
            for obj in objects:
                kind, objname = obj['kind'], obj['metadata']['name']
                if kind == 'Service':
                    self.assertEqual(obj['spec']['selector'], {name: 'langfuse', component: objname.removeprefix('langfuse-')})
                if kind == 'NetworkPolicy':
                    selector = obj['spec']['podSelector']
                    if objname in ('langfuse-default-deny', 'langfuse-dns'):
                        expected = {}
                    elif objname == 'langfuse-internal':
                        expected = {'matchLabels': {name: 'langfuse'}}
                    elif objname == 'langfuse-app-external-egress':
                        expected = {'matchLabels': {name: 'langfuse'}, 'matchExpressions': [{'key': component, 'operator': 'In', 'values': ['web', 'worker']}]}
                    else:
                        target = objname.removeprefix('langfuse-allow-') if objname.startswith('langfuse-allow-') else ('web-tls' if objname == 'langfuse-client-ingress' else 'web')
                        expected = {'matchLabels': {name: 'langfuse', component: target}}
                    self.assertEqual(selector, expected, objname)
                if kind == 'CiliumNetworkPolicy':
                    selector = obj['spec']['endpointSelector']
                    if objname == 'langfuse-default-deny':
                        expected = {}
                    elif objname == 'langfuse-app-egress':
                        expected = {'matchExpressions': [{'key': component, 'operator': 'In', 'values': ['web', 'worker']}]}
                    elif objname == 'langfuse-object-store':
                        expected = {'matchLabels': {component: 'object-store'}}
                    else:
                        expected = {'matchLabels': {name: 'langfuse', component: objname.removeprefix('langfuse-')}}
                    self.assertEqual(selector, expected, objname)

    def test_version_bump_preserves_pod_templates(self):
        args = ['-f', 'deploy/kind/values.yaml', '--set', 'webTls.enabled=true', '--set', 'webTls.secretName=tls', '--set', 'bootstrap.enabled=true']
        with tempfile.TemporaryDirectory() as tmp:
            chart = pathlib.Path(tmp) / 'chart'
            shutil.copytree(CHART, chart)
            before = render(*args, chart=str(chart))
            meta = chart / 'Chart.yaml'
            meta.write_text(re.sub(r'^version: .+', 'version: 99.1.2', meta.read_text(), flags=re.M))
            after = render(*args, chart=str(chart))
            self.assertEqual([pod_template(x) for x in before if pod_template(x)], [pod_template(x) for x in after if pod_template(x)])

    def test_readme_secret_keys_and_metadata(self):
        values = yaml_docs((CHART / 'values.yaml').read_text())[0]
        table = set(re.findall(r'^\| `([^`]+)` \|', (CHART / 'README.md').read_text(), re.M))
        self.assertEqual(table, set(values['secretKeys'].values()))
        self.assertIn('kubeVersion:', run('helm', 'show', 'chart', str(CHART)))
        run('helm', 'lint', '--strict', str(CHART), '-f', 'deploy/kind/values.yaml')

    def test_release_assets(self):
        version = (ROOT / 'VERSION').read_text().strip()
        base = 'langfuse-stack-' + version
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for d in (a, b):
                run('scripts/build-release-assets.sh', version, d)
            paths = [base + x for x in ('.tgz', '-images.txt', '-kind.yaml', '-values.schema.json')]
            for name in paths:
                self.assertTrue((pathlib.Path(a) / name).is_file())
            sums = (pathlib.Path(a) / 'SHA256SUMS').read_text().splitlines()
            self.assertEqual(len(sums), 4)
            for line in sums:
                digest, name = line.split()
                self.assertEqual(digest, hashlib.sha256((pathlib.Path(a) / name).read_bytes()).hexdigest())
            self.assertTrue((pathlib.Path(a) / (base + '.tgz.sha256')).exists())
            values = yaml_docs((CHART / 'values.yaml').read_text())[0]
            self.assertEqual((pathlib.Path(a) / paths[1]).read_text().splitlines(), sorted(set(values['images'].values())))
            for name in paths[1:]:
                self.assertEqual((pathlib.Path(a) / name).read_bytes(), (pathlib.Path(b) / name).read_bytes())

    def test_summary_writer(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = pathlib.Path(d) / 'summary.txt', pathlib.Path(d) / 'summary.json'
            source.write_text('1 PASS First check\n2 FAIL Second check\n3 SKIP Third check\n')
            run('python3', 'scripts/lib/write_summary.py', str(source), str(dest), '1.2.3', '4.5.6', 'kind-test', 'v1.30', 'redis', '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z')
            result = json.loads(dest.read_text())
            self.assertEqual((result['passed'], result['failed'], result['skipped'], result['result']), (1, 1, 1, 'FAIL'))
            self.assertEqual(result['checks'][1], {'id': 2, 'name': 'Second check', 'status': 'FAIL'})

    def test_proof_enforces_security(self):
        self.assertIn('pod-security.kubernetes.io/enforce=restricted', (ROOT / 'scripts/create-secret.sh').read_text())
        self.assertIn('pod-security.kubernetes.io/enforce=restricted', (ROOT / 'scripts/demo.sh').read_text())
        verify = (ROOT / 'scripts/verify.sh').read_text()
        for part in ('--dry-run=server', 'Namespaces enforce restricted Pod Security', 'allowPrivilegeEscalation', 'summary.json', '.evidence/latest'):
            self.assertIn(part, verify)
