import itertools
import pathlib
import re
import subprocess
import unittest

from test_platform_contract import yaml_docs

ROOT = pathlib.Path(__file__).resolve().parent.parent


def render(*args):
    return subprocess.run(['helm', 'template', 'langfuse', 'chart/langfuse-stack', *args], cwd=ROOT, text=True, capture_output=True)


class ChartTests(unittest.TestCase):
    def test_matrix(self):
        for overlay, engine, postgres, policy in itertools.product(('kind', 'aks', 'eks'), ('redis', 'valkey'), ('inCluster', 'external'), ('kubernetes', 'cilium', 'none')):
            with self.subTest(overlay=overlay, engine=engine, postgres=postgres, policy=policy):
                result = render('-f', f'deploy/{overlay}/values.yaml', '--set', f'redis.engine={engine}', '--set', f'postgres.mode={postgres}', '--set', 'postgres.host=postgres.example', '--set', 'network.externalPostgresCidrs[0]=192.0.2.0/24', '--set', f'networkPolicy.flavor={policy}')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('kind: Secret\n', result.stdout)
                self.assertEqual('kind: CiliumNetworkPolicy' in result.stdout, policy == 'cilium')
                self.assertEqual('kind: NetworkPolicy' in result.stdout, policy == 'kubernetes')

    def test_floating_tag_refused(self):
        self.assertNotEqual(render('--set', 'images.web=example:latest').returncode, 0)

    def test_storage_and_defaults(self):
        s3 = render().stdout
        azure = render('-f', 'deploy/aks/values.yaml').stdout
        self.assertIn('LANGFUSE_USE_AZURE_BLOB: "false"', s3)
        self.assertIn('LANGFUSE_USE_AZURE_BLOB: "true"', azure)
        self.assertIn('s3-access-key-id', s3)
        self.assertIn('blob-account-key', azure)
        self.assertNotIn('kubernetes.azure.com/', s3)
        chart = (ROOT / 'chart/langfuse-stack/Chart.yaml').read_text()
        # Both Langfuse images carry the chart's appVersion as their tag.
        app_version = re.search(r'^appVersion: "(\d+\.\d+\.\d+)"$', chart, re.M).group(1)
        self.assertIn(f'langfuse/langfuse:{app_version}@sha256:', s3)
        self.assertIn(f'langfuse/langfuse-worker:{app_version}@sha256:', s3)

    def test_storage_classes(self):
        for overlay, expected in ((None, None), ('kind', None), ('aks', 'managed-csi'), ('eks', 'gp3')):
            args = ['--set', 'redis.persistence.enabled=true', '--set', 'postgres.inCluster.persistence.enabled=true']
            if overlay:
                args += ['-f', f'deploy/{overlay}/values.yaml']
            result = render(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = [line.strip() for line in result.stdout.splitlines() if 'storageClassName:' in line]
            if expected:
                self.assertEqual(lines, [f'storageClassName: "{expected}"'] * 3)
            else:
                self.assertEqual(lines, [])

    def test_external_cilium_requires_cidrs(self):
        args = ['--set', 'postgres.mode=external', '--set', 'postgres.host=postgres.example',
                '--set', 'networkPolicy.flavor=cilium']
        self.assertNotEqual(render(*args).returncode, 0)
        self.assertEqual(render(*args, '--set', 'network.externalPostgresCidrs[0]=192.0.2.0/24').returncode, 0)

    def test_publication_scrub(self):
        # Keep the search expressions split so this test does not match itself.
        terms = ['p' + 'ce', 'stage ' + '920', 'adr' + '-', 'ap' + 'im',
                 'terra' + 'form', 'aks ' + 'root', 'rust' + 'fs']
        result = subprocess.run(['grep', '-rnIiE', '|'.join(terms), '--exclude-dir=.git',
                                 '--exclude-dir=docs', '--exclude-dir=otel-demo', '--exclude=README.md',
                                 '--exclude=CHANGELOG.md', '--exclude=test_chart.py', '.'],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_tag_requires_digest(self):
        self.assertNotEqual(render('--set', 'images.web=example:1.2.3').returncode, 0)
        self.assertNotEqual(render('--set', 'images.web=example:latest@sha256:' + 'a' * 64).returncode, 0)

    def test_every_image_entry_must_be_pinned_even_when_unused(self):
        # docs/versioning.md: the render fails for any entry under images, including images the values do not use.
        values = (ROOT / 'chart/langfuse-stack/values.yaml').read_text()
        names = re.findall(r'^  (\w+): \S+@sha256:', values.split('\nimages:\n')[1].split('\n\n')[0], re.M)
        self.assertGreaterEqual(len(names), 10)
        digest = '@sha256:' + 'a' * 64
        for name in names:
            for image in ('example:1.2.3', 'example:latest' + digest):
                with self.subTest(image=name, value=image):
                    result = render('--set', f'images.{name}={image}')
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('must have an exact tag and sha256 digest', result.stderr)
            with self.subTest(image=name, value='pinned'):
                self.assertEqual(render('--set', f'images.{name}=example:1.2{digest}').returncode, 0)
        for image in ('example:4' + digest, 'example' + digest, 'example:v1.2.3' + digest, 'example:1.2.3@sha256:' + 'a' * 63, 'example:1.2.3' + digest + 'a'):
            with self.subTest(value=image):
                self.assertNotEqual(render('--set', f'images.smoke={image}').returncode, 0)

    def test_tls_and_ingress(self):
        for flavor in ('kubernetes', 'cilium'):
            args = ['--set', 'webTls.enabled=true', '--set', 'webTls.secretName=tls', '--set', f'networkPolicy.flavor={flavor}', '--set', 'network.webIngressFromCIDRs[0]=192.0.2.0/24', '--set', 'networkPolicy.allowedClientNamespaces[0]=observability']
            result = render(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('name: langfuse-web-tls', result.stdout)
            self.assertIn('192.0.2.0/24', result.stdout)
            self.assertIn('observability', result.stdout)

            def checksum(text):
                proxy = next(doc for doc in text.split('---') if 'kind: Deployment' in doc and 'name: langfuse-web-tls' in doc)
                return re.search(r'checksum/config: ([a-f0-9]{64})', proxy).group(1)

            changed = render(*args, '--set', 'webTls.maxBodySize=8m')
            self.assertNotEqual(checksum(result.stdout), checksum(changed.stdout))

    def test_in_cluster_object_endpoint(self):
        result = render('--set', 'objectStorage.inCluster.enabled=true', '--set', 'objectStorage.s3.forcePathStyle=false')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT: "http://langfuse-object-store:8333"', result.stdout)
        self.assertIn('LANGFUSE_S3_EVENT_UPLOAD_FORCE_PATH_STYLE: "true"', result.stdout)
        self.assertNotEqual(render('--set', 'objectStorage.inCluster.enabled=true', '--set', 'objectStorage.s3.endpoint=https://bad.example').returncode, 0)

    def test_external_egress(self):
        args = ['--set', 'postgres.mode=external', '--set', 'postgres.host=db.example', '--set', 'redis.mode=external', '--set', 'redis.host=redis.example', '--set', 'network.externalPostgresCidrs[0]=10.1.0.0/16', '--set', 'network.externalRedisCidrs[0]=10.2.0.0/16', '--set', 'llmEgressHosts[0]=llm.example', '--set', 'llmEgressPort=8444', '--set', 'objectStorage.s3.endpoint=https://store.example:9443']
        result = render(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        for value in ('10.1.0.0/16', '10.2.0.0/16', '169.254.0.0/16', 'port: 8444', 'port: 9443', 'values: [web, worker]'):
            self.assertIn(value, result.stdout)
        azure = render('--set', 'objectStorage.mode=azureBlob', '--set', 'objectStorage.azureBlob.accountName=test', '--set', 'objectStorage.azureBlob.endpoint=http://blob.example:10000')
        self.assertEqual(azure.returncode, 0, azure.stderr)
        self.assertIn('port: 10000', azure.stdout)

    def test_context_guard(self):
        result = subprocess.run(['bash', '-c', 'CLUSTER_NAME="bad/context"; source scripts/common.sh'], cwd=ROOT, capture_output=True)
        self.assertNotEqual(result.returncode, 0)

class UserPasswordTests(unittest.TestCase):
    ON = ('--set', 'init.syncUserPassword=true')

    def test_off_by_default(self):
        out = render().stdout
        self.assertNotIn('langfuse-user-password', out)
        self.assertNotRegex(out, r'(?m)^\s+- user-password$')

    def test_job(self):
        out = render(*self.ON).stdout
        job = next(d for d in out.split('\n---') if 'kind: Job' in d and 'name: langfuse-user-password' in d)
        for text in ('helm.sh/hook: post-install,post-upgrade', 'langfuse/langfuse:',
                     'key: init-user-password', 'key: database-url', 'runAsNonRoot: true',
                     'readOnlyRootFilesystem: true', 'async function syncPassword'):
            self.assertIn(text, job)

    def test_policies_let_it_reach_only_postgres(self):
        external = ('--set', 'postgres.mode=external', '--set', 'postgres.host=db.example',
                    '--set', 'network.externalPostgresCidrs[0]=192.0.2.0/24')
        docs = lambda *args: render(*self.ON, *args).stdout.split('\n---')
        inside = next(d for d in docs() if 'name: langfuse-allow-postgres\n' in d)
        self.assertIn('- user-password', inside)
        outside = next(d for d in docs(*external) if 'name: langfuse-user-password-egress\n' in d)
        self.assertIn('192.0.2.0/24', outside)
        self.assertNotIn('443', outside)
        cilium = ('--set', 'networkPolicy.flavor=cilium')
        own = lambda *args: next(d for d in docs(*cilium, *args) if 'kind: CiliumNetworkPolicy' in d and 'name: langfuse-user-password\n' in d)
        self.assertIn('component: postgres', own())
        self.assertIn('192.0.2.0/24', own(*external))
        ingress = next(d for d in docs(*cilium) if 'kind: CiliumNetworkPolicy' in d and 'name: langfuse-postgres\n' in d)
        self.assertIn('"user-password"', ingress)

    def test_sync(self):
        script = r"""
const assert = require('assert');
const { syncPassword } = require('./chart/langfuse-stack/files/sync-user-password.js');
const bcrypt = { compare: async (p, h) => h === `hash:${p}`, hash: async (p, cost) => { assert.equal(cost, 12); return `hash:${p}`; } };
const run = async (user, password) => {
  const updates = [];
  const users = { findUnique: async () => user, update: async (u) => updates.push(u) };
  const result = await syncPassword({ users, bcrypt, email: 'a@example.test', password, now: () => 'now' });
  return { result, updates };
};
(async () => {
  assert.deepEqual(await run({ id: '1', password: 'hash:old-password' }, 'new-password'),
    { result: 'changed', updates: [{ where: { id: '1' }, data: { password: 'hash:new-password', sessionsExpiredAt: 'now' } }] });
  assert.deepEqual(await run({ id: '1', password: 'hash:same-password' }, 'same-password'), { result: 'unchanged', updates: [] });
  assert.deepEqual(await run(null, 'new-password'), { result: 'missing', updates: [] });
  await assert.rejects(run({ id: '1', password: null }, 'new-password'), /identity provider/);
  await assert.rejects(run({ id: '1', password: 'x' }, 'short'), /at least 8/);
  await assert.rejects(run({ id: '1', password: 'x' }, 'x'.repeat(73)), /at most 72/);
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(['node', '-e', script], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class OidcTests(unittest.TestCase):
    ON = ('--set', 'oidc.enabled=true', '--set', 'oidc.issuer=https://id.example/tenant', '--set', 'oidc.clientId=client-1')
    INSIDE = ('--set', 'oidc.inClusterIssuer.namespace=idp', '--set', 'oidc.inClusterIssuer.podLabels.app=idp')

    def objects(self, *args):
        result = render(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {(o['kind'], o['metadata']['name']): o for o in yaml_docs(result.stdout)}

    def test_off_by_default(self):
        for flavor in ('kubernetes', 'cilium', 'none'):
            out = render('--set', f'networkPolicy.flavor={flavor}').stdout
            for text in ('AUTH_CUSTOM', 'AUTH_DISABLE_USERNAME_PASSWORD', 'oidc'):
                self.assertNotIn(text, out)

    def test_settings_reach_web_and_the_secret_is_only_referenced(self):
        objects = self.objects(*self.ON)
        env = objects['ConfigMap', 'langfuse-env']['data']
        self.assertEqual({k: v for k, v in env.items() if k.startswith('AUTH_')}, {
            'AUTH_DISABLE_SIGNUP': 'true', 'AUTH_DISABLE_USERNAME_PASSWORD': 'false',
            'AUTH_CUSTOM_NAME': 'SSO', 'AUTH_CUSTOM_ISSUER': 'https://id.example/tenant',
            'AUTH_CUSTOM_CLIENT_ID': 'client-1', 'AUTH_CUSTOM_SCOPE': 'openid email profile',
            'AUTH_CUSTOM_CLIENT_AUTH_METHOD': 'client_secret_basic', 'AUTH_CUSTOM_FETCH_USERINFO': 'false',
            'AUTH_CUSTOM_ALLOW_ACCOUNT_LINKING': 'false'})
        for name, expected in (('web', 1), ('worker', 0)):
            container = objects['Deployment', f'langfuse-{name}']['spec']['template']['spec']['containers'][0]
            refs = [e['valueFrom']['secretKeyRef'] for e in container['env'] if e['name'] == 'AUTH_CUSTOM_CLIENT_SECRET']
            self.assertEqual([(r['name'], r['key']) for r in refs], [('langfuse-runtime', 'oidc-client-secret')] * expected)

    def test_switches(self):
        env = self.objects(*self.ON, '--set', 'oidc.allowAccountLinking=true', '--set', 'oidc.disablePasswordLogin=true')['ConfigMap', 'langfuse-env']['data']
        self.assertEqual((env['AUTH_CUSTOM_ALLOW_ACCOUNT_LINKING'], env['AUTH_DISABLE_USERNAME_PASSWORD'], env['AUTH_DISABLE_SIGNUP']), ('true',) * 3)

    def test_egress_to_the_issuer_from_web_only(self):
        web = {'app.kubernetes.io/name': 'langfuse', 'app.kubernetes.io/component': 'web'}
        tcp = lambda port: [{'port': port, 'protocol': 'TCP'}]
        spec = lambda kind, *args: self.objects(*self.ON, *args)[kind, 'langfuse-oidc-egress']['spec']
        cilium = ('--set', 'networkPolicy.flavor=cilium')
        self.assertEqual(spec('CiliumNetworkPolicy', *cilium), {'endpointSelector': {'matchLabels': web}, 'egress': [
            {'toFQDNs': [{'matchName': 'id.example'}], 'toPorts': [{'ports': tcp('443')}]}]})
        self.assertEqual(spec('CiliumNetworkPolicy', *cilium, *self.INSIDE)['egress'], [
            {'toEndpoints': [{'matchLabels': {'k8s:io.kubernetes.pod.namespace': 'idp', 'app': 'idp'}}], 'toPorts': [{'ports': tcp('5556')}]}])
        plain = spec('NetworkPolicy')
        self.assertEqual(plain['podSelector'], {'matchLabels': web})
        self.assertEqual(plain['egress'][0]['ports'], tcp(443))
        self.assertIn('10.0.0.0/8', plain['egress'][0]['to'][0]['ipBlock']['except'])
        self.assertEqual(spec('NetworkPolicy', *self.INSIDE)['egress'], [
            {'to': [{'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'idp'}}, 'podSelector': {'matchLabels': {'app': 'idp'}}}], 'ports': tcp(5556)}])
        port = ('--set', 'oidc.issuer=https://id.example:8443/tenant')
        self.assertEqual(spec('CiliumNetworkPolicy', *cilium, *port)['egress'][0]['toPorts'], [{'ports': tcp('8443')}])
        self.assertNotIn('langfuse-oidc-egress', render(*self.ON, '--set', 'networkPolicy.flavor=none').stdout)

    def test_refused_settings(self):
        for message, args in (
            ('oidc.issuer is required', ('--set', 'oidc.issuer=')),
            ('oidc.clientId is required', ('--set', 'oidc.clientId=')),
            ('oidc.name is required', ('--set', 'oidc.name=')),
            ('must be an http(s) URL', ('--set', 'oidc.issuer=id.example')),
            ('must use https', ('--set', 'oidc.issuer=http://id.example')),
            ('/oidc/scope', ('--set', 'oidc.scope=email')),
            ('/oidc/clientAuthMethod', ('--set', 'oidc.clientAuthMethod=none')),
            ('/oidc/allowAccountLinking', ('--set', 'oidc.allowAccountLinking=yes')),
            ('allowLinking', ('--set', 'oidc.allowLinking=true')),
        ):
            with self.subTest(message=message):
                result = render(*self.ON, *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
        self.assertEqual(render(*self.ON, *self.INSIDE, '--set', 'oidc.issuer=http://idp.idp.svc:5556').returncode, 0)


class ConsumerCompatibilityTests(unittest.TestCase):
    def test_tls_ingress_routing(self):
        for flavor in ('cilium', 'kubernetes'):
            args = ['--set', 'webTls.enabled=true', '--set', 'webTls.secretName=tls',
                    '--set', f'networkPolicy.flavor={flavor}',
                    '--set', 'networkPolicy.allowedClientNamespaces[0]=client-space',
                    '--set', 'network.webIngressFromEndpoints[0].matchLabels.app=tunnel',
                    '--set', 'network.webIngressFromCIDRs[0]=192.0.2.0/24']
            result = render(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            docs = result.stdout.split('---')
            if flavor == 'cilium':
                web = next(d for d in docs if 'name: langfuse-web\n' in d and 'kind: CiliumNetworkPolicy' in d)
                self.assertIn('app: tunnel', web)
                self.assertIn('port: "3000"', web)
            else:
                web = next(d for d in docs if 'name: langfuse-client-web-ingress\n' in d)
                self.assertIn('client-space', web)
                self.assertIn('port: 3000', web)
            self.assertNotIn('192.0.2.0/24', web)
            cidr_docs = [d for d in docs if '192.0.2.0/24' in d]
            self.assertEqual(len(cidr_docs), 1)
            self.assertIn('8443', cidr_docs[0])
            self.assertNotIn('3000', cidr_docs[0].split('  egress:')[0])

    def test_plain_http_cidr_ingress(self):
        for flavor in ('cilium', 'kubernetes'):
            result = render('--set', f'networkPolicy.flavor={flavor}',
                            '--set', 'network.webIngressFromCIDRs[0]=192.0.2.0/24')
            self.assertEqual(result.returncode, 0, result.stderr)
            cidr_doc = next(d for d in result.stdout.split('---') if '192.0.2.0/24' in d)
            self.assertIn('3000', cidr_doc.split('  egress:')[0])
            self.assertNotIn('8443', cidr_doc.split('  egress:')[0])

    def test_schema_and_extension(self):
        for value in ('objectStorage.mode=bad', 'postgres.mode=bad', 'redis.mode=bad',
                      'redis.engine=bad', 'networkPolicy.flavor=bad', 'webTls.enabled=wrong', 'init.syncUserPassword=wrong',
                      'network.webIngressFromCIDRs=wrong'):
            self.assertNotEqual(render('--set', value).returncode, 0, value)
        self.assertEqual(render('--set', 'chartChecksum=legacy').returncode, 0)

    def test_generic_names_and_stable_render(self):
        args = ['--set', 'bootstrap.enabled=true']
        first = render(*args)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, render(*args).stdout)
        for expected in ('low-memory.xml', 'profile.xml', 'langfuse-stack.smoke'):
            self.assertIn(expected, first.stdout)
        for old in ('demo-low-memory.xml', 'demo-profile.xml', 'demo.langfuse.smoke', 'rollme:'):
            self.assertNotIn(old, first.stdout)
