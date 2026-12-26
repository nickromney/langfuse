"""Names, namespaces, ports and Secret keys that the kind proof's files must agree on.

The chart, the collector manifest, the demo app and the scripts each spell
these out for themselves. Only `make e2e` would otherwise notice a mismatch.
"""
import json
import re
import unittest

from test_platform_contract import CHART, ROOT, pod_template, render, yaml_docs

NAMESPACE = 'kubernetes.io/metadata.name'


def read(relative):
    return (ROOT / relative).read_text()


def one(objects, kind, name=None):
    found = [o for o in objects if o['kind'] == kind and name in (None, o['metadata']['name'])]
    assert len(found) == 1, f'expected one {kind} {name or ""}, found {len(found)}'
    return found[0]


def service_url(text):
    """Split http://NAME.NAMESPACE.svc:PORT into its three parts."""
    name, namespace, port = re.search(r'http://([a-z0-9-]+)\.([a-z0-9-]+)\.svc:(\d+)', text).groups()
    return name, namespace, int(port)


def admits(rules, namespace, port):
    """True when a NetworkPolicy ingress or egress rule list allows this namespace on this TCP port."""
    for rule in rules or []:
        peers = [p.get('namespaceSelector', {}).get('matchLabels', {}).get(NAMESPACE) for p in rule.get('from', rule.get('to', []))]
        ports = [p['port'] for p in rule.get('ports', []) if p.get('protocol', 'TCP') == 'TCP']
        if namespace in peers and port in ports:
            return True
    return False


def secret_refs(objects):
    refs = set()
    for obj in objects:
        template = pod_template(obj)
        for container in (template['spec'].get('initContainers', []) + template['spec']['containers']) if template else []:
            for env in container.get('env', []):
                ref = env.get('valueFrom', {}).get('secretKeyRef')
                if ref:
                    refs.add((ref['name'], ref['key']))
    return refs


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chart = render('-f', 'deploy/kind/values.yaml', '--set', 'bootstrap.enabled=true')
        cls.collector = yaml_docs(read('deploy/kind/otel-collector.yaml'))
        cls.demo = [doc for path in sorted((ROOT / 'apps/otel-demo/k8s').glob('*.yaml')) for doc in yaml_docs(path.read_text())]
        cls.secrets = read('scripts/create-secret.sh')
        cls.install = read('scripts/install.sh')
        cls.values = yaml_docs((CHART / 'values.yaml').read_text())[0]

    def test_collector_reaches_langfuse_web(self):
        config = yaml_docs(one(self.collector, 'ConfigMap')['data']['config.yaml'])[0]
        (exporter, settings), = config['exporters'].items()
        self.assertEqual(config['service']['pipelines']['traces']['exporters'], [exporter])
        name, namespace, port = service_url(settings['endpoint'])
        self.assertIn(port, [p['port'] for p in one(self.chart, 'Service', name)['spec']['ports']])
        self.assertIn(f'upgrade --install langfuse chart/langfuse-stack -n {namespace} ', self.install)
        policy = one(self.collector, 'NetworkPolicy')
        self.assertTrue(admits(policy['spec']['egress'], namespace, port), 'the collector may not reach Langfuse')
        home = policy['metadata']['namespace']
        ingress = one(self.chart, 'NetworkPolicy', 'langfuse-client-web-ingress')['spec'].get('ingress')
        self.assertTrue(admits(ingress, home, port), f'the chart does not admit namespace {home}')

    def test_collector_signs_in_with_the_chart_project_keys(self):
        deployment = one(self.collector, 'Deployment')
        (name, key), = secret_refs([deployment])
        namespace = deployment['metadata']['namespace']
        self.assertIn(f'k -n {namespace} create secret generic {name} --from-file="{key}=', self.secrets)
        public, secret = re.search(r"printf '([^:']+):%s' \"\$\(cat \"\$tmp/([a-z-]+)\"\)\"", self.secrets).groups()
        configured = [o['data'][k] for o in self.chart if o['kind'] == 'ConfigMap' for k in o['data'] if k == 'LANGFUSE_INIT_PROJECT_PUBLIC_KEY']
        self.assertEqual(configured, [public])
        self.assertEqual(secret, self.values['secretKeys']['initProjectSecretKey'])

    def test_demo_reaches_collector(self):
        default = re.search(r'^DEFAULT_ENDPOINT = "(.+)"$', read('apps/otel-demo/otel_demo/main.py'), re.M).group(1)
        name, namespace, port = service_url(default)
        service = one(self.collector, 'Service', name)
        deployment = one(self.collector, 'Deployment')
        pod = deployment['spec']['template']
        self.assertEqual(service['metadata']['namespace'], namespace)
        self.assertIn(port, [p['port'] for p in service['spec']['ports']])
        self.assertIn({'containerPort': port}, pod['spec']['containers'][0]['ports'])
        config = yaml_docs(one(self.collector, 'ConfigMap')['data']['config.yaml'])[0]
        self.assertEqual(config['receivers']['otlp']['protocols']['http']['endpoint'], f'0.0.0.0:{port}')
        policy = one(self.collector, 'NetworkPolicy')
        for selector in (service['spec']['selector'], deployment['spec']['selector']['matchLabels'], policy['spec']['podSelector']['matchLabels']):
            self.assertEqual(selector, pod['metadata']['labels'])
        job = one(self.demo, 'Job')
        self.assertTrue(admits(policy['spec']['ingress'], job['metadata']['namespace'], port), 'the collector does not admit the demo')
        egress = one(self.demo, 'NetworkPolicy', 'otel-demo-egress')['spec']['egress']
        self.assertTrue(admits(egress, namespace, port), 'the demo may not reach the collector')
        self.assertIn(f'k -n {namespace} rollout status deployment/{name} ', self.install)

    def test_script_creates_every_secret_key_the_chart_reads(self):
        created = set(re.search(r'^keys=\(([^)]+)\)', self.secrets, re.M).group(1).split())
        self.assertIn('read_secret database-url > "$tmp/database-url"', self.secrets)
        created.add('database-url')
        # The kind proof runs no identity provider, so it has no client secret to create.
        self.assertEqual(created | {'oidc-client-secret'}, set(self.values['secretKeys'].values()))
        name = self.values['existingSecret']
        self.assertIn(f'k -n langfuse create secret generic {name} "${{args[@]}}"', self.secrets)
        refs = secret_refs(self.chart)
        self.assertGreaterEqual(len(refs), 8)
        self.assertEqual({ref for ref in refs if ref[0] != name or ref[1] not in created}, set())

    def test_renovate_tracks_every_chart_image(self):
        matcher = json.loads(read('renovate.json'))['customManagers'][0]['matchStrings'][0]
        tracked = re.search(r'\(\?:image:\|\(\?:([A-Za-z|]+)\):\)', matcher).group(1).split('|')
        self.assertEqual(sorted(tracked), sorted(self.values['images']))

    def test_proof_workloads_pass_restricted_pod_security(self):
        enforced = set(re.search(r'^for namespace in (.+); do$', self.secrets, re.M).group(1).split())
        enforced.update(re.findall(r'k label namespace (\S+) pod-security\.kubernetes\.io/enforce=restricted', read('scripts/demo.sh')))
        workloads = [obj for obj in self.collector + self.demo if pod_template(obj)]
        self.assertEqual(len(workloads), 2)
        for obj in workloads:
            with self.subTest(workload=obj['metadata']['name']):
                self.assertIn(obj['metadata']['namespace'], enforced)
                spec = pod_template(obj)['spec']
                self.assertIs(spec['automountServiceAccountToken'], False)
                self.assertIs(spec['securityContext']['runAsNonRoot'], True)
                self.assertEqual(spec['securityContext']['seccompProfile'], {'type': 'RuntimeDefault'})
                self.assertFalse(any('hostPath' in volume for volume in spec.get('volumes', [])))
                for container in spec['containers']:
                    context = container['securityContext']
                    self.assertIs(context['allowPrivilegeEscalation'], False)
                    self.assertEqual(context['capabilities']['drop'], ['ALL'])
                    self.assertIs(context['readOnlyRootFilesystem'], True)
                    self.assertIn('limits', container['resources'])
        job = pod_template(one(self.demo, 'Job'))['spec']
        user = re.search(r'^USER (\d+):(\d+)$', read('apps/otel-demo/Dockerfile'), re.M).groups()
        self.assertEqual((str(job['securityContext']['runAsUser']), str(job['securityContext']['runAsGroup'])), user)
        self.assertEqual({obj['metadata'].get('namespace', obj['metadata']['name']) for obj in self.demo}, {one(self.demo, 'Namespace')['metadata']['name']})

    def test_demo_image_installs_from_the_lock_file(self):
        dockerfile = read('apps/otel-demo/Dockerfile')
        self.assertRegex(dockerfile, r'(?m)^COPY .*\buv\.lock\b')
        self.assertRegex(dockerfile, r'\buv sync --locked\b')
        # Anything pip itself installs is not in the lock, so it needs an exact version.
        for packages in re.findall(r'\bpip install ([^&\\\n]+)', dockerfile):
            for package in packages.split():
                if not package.startswith('-'):
                    self.assertRegex(package, r'^[\w-]+==\d+(\.\d+)+$')


if __name__ == '__main__':
    unittest.main()
