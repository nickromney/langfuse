import copy
import hashlib
import itertools
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

# What `weed mini` does when no flag says otherwise, for each SeaweedFS version the chart is checked against: the
# default of each flag, and the line of weed/command/mini.go at that tag that sets it, for example
# https://github.com/seaweedfs/seaweedfs/blob/4.58/weed/command/mini.go#L61. This is the only place these numbers are
# written down. A new version needs an entry of its own: read the file at its tag, and look for new listeners too.
SEAWEEDFS_DEFAULTS = {
    (4, 54): {'-master.port': (9333, 449), '-filer.port': (8888, 475), '-volume.port': (9340, 504), '-s3.port': (8333, 537),
              '-admin.port': (12535, 61), '-admin.port.legacy': (23646, 62), 'GrpcPortOffset': (10000, 59),
              '-admin.allowInsecureBind': ('false', 607), '-admin.worker.ip': ('127.0.0.1', 608)},
    (4, 55): {'-master.port': (9333, 450), '-filer.port': (8888, 476), '-volume.port': (9340, 505), '-s3.port': (8333, 538),
              '-admin.port': (12535, 61), '-admin.port.legacy': (23646, 62), 'GrpcPortOffset': (10000, 59),
              '-admin.allowInsecureBind': ('false', 612), '-admin.worker.ip': ('127.0.0.1', 613)},
    (4, 56): {'-master.port': (9333, 451), '-filer.port': (8888, 477), '-volume.port': (9340, 507), '-s3.port': (8333, 540),
              '-admin.port': (12535, 61), '-admin.port.legacy': (23646, 62), 'GrpcPortOffset': (10000, 59),
              '-admin.allowInsecureBind': ('true', 615), '-admin.worker.ip': ('127.0.0.1', 616)},
    (4, 57): {'-master.port': (9333, 457), '-filer.port': (8888, 483), '-volume.port': (9340, 513), '-s3.port': (8333, 546),
              '-admin.port': (12535, 61), '-admin.port.legacy': (23646, 62), 'GrpcPortOffset': (10000, 59),
              '-admin.allowInsecureBind': ('true', 652), '-admin.worker.ip': ('127.0.0.1', 653)},
    (4, 58): {'-master.port': (9333, 457), '-filer.port': (8888, 483), '-volume.port': (9340, 514), '-s3.port': (8333, 547),
              '-admin.port': (12535, 61), '-admin.port.legacy': (23646, 62), 'GrpcPortOffset': (10000, 59),
              '-admin.allowInsecureBind': ('true', 654), '-admin.worker.ip': ('127.0.0.1', 655)},
}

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

    def test_every_rendered_image_is_a_pin_and_every_pin_is_rendered(self):
        pins = yaml_docs((CHART / 'values.yaml').read_text())[0]['images']
        used = set()
        for overlay, engine in itertools.product(('kind', 'aks', 'eks'), ('redis', 'valkey')):
            objects = render('-f', f'deploy/{overlay}/values.yaml', '--set', f'redis.engine={engine}', '--set', 'webTls.enabled=true', '--set', 'webTls.secretName=tls',
                             '--set', 'bootstrap.enabled=true', '--set', 'init.syncUserPassword=true', '--set', 'objectStorage.inCluster.enabled=true', '--set', 'objectStorage.mode=s3')
            for template in filter(None, map(pod_template, objects)):
                for container in template['spec'].get('initContainers', []) + template['spec']['containers']:
                    self.assertIn(container['image'], pins.values(), container['name'])
                    used.add(container['image'])
        self.assertEqual(used, set(pins.values()))

    def kind_render(self, *args):
        return render('-f', 'deploy/kind/values.yaml', *args)

    def test_chart_readme_service_ports(self):
        table = dict(re.findall(r'^\| (langfuse-[a-z-]+) \| ([0-9, ]+) \|', (CHART / 'README.md').read_text(), re.M))
        services = {o['metadata']['name']: [p['port'] for p in o['spec']['ports']] for o in self.kind_render('--set', 'webTls.enabled=true', '--set', 'webTls.secretName=tls') if o['kind'] == 'Service'}
        self.assertEqual({name: [int(p) for p in ports.split(', ')] for name, ports in table.items()}, services)
        self.assertEqual(len(services), 7)
        # README.md and NOTES.txt: the UI is the web Service on port 3000.
        for text in ((ROOT / 'README.md').read_text(), (CHART / 'templates/NOTES.txt').read_text()):
            self.assertIn('port-forward svc/langfuse-web 3000:3000', text)

    def test_readme_first_start_table(self):
        readme = (ROOT / 'README.md').read_text()
        table = dict(re.findall(r'^\| (Organisation|Project|Project public key|User) \| `([^`]+)` \|', readme, re.M))
        (config,) = [o['data'] for o in self.kind_render() if o['kind'] == 'ConfigMap' and 'LANGFUSE_INIT_ORG_ID' in o['data']]
        self.assertEqual(table, {'Organisation': config['LANGFUSE_INIT_ORG_ID'], 'Project': config['LANGFUSE_INIT_PROJECT_ID'],
                                 'Project public key': config['LANGFUSE_INIT_PROJECT_PUBLIC_KEY'], 'User': config['LANGFUSE_INIT_USER_EMAIL']})

    def test_readme_memory_limits(self):
        section = (ROOT / 'README.md').read_text().split('## Memory footprint')[1]
        table = {name: f'{number}{unit[0]}i' for name, number, unit in re.findall(r'^\| ([^|]+?) \| [^|]+ \| (\d+) ([MG])iB \|', section, re.M)}
        containers = {'ClickHouse': 'clickhouse', 'Langfuse web': 'web', 'Langfuse worker': 'worker', 'Object store (SeaweedFS)': 'object-store', 'PostgreSQL': 'postgres', 'Redis': 'redis'}
        self.assertEqual(sorted(table), sorted(containers))
        limits = {c['name']: c['resources']['limits']['memory'] for o in self.kind_render() if pod_template(o) for c in pod_template(o)['spec']['containers']}
        self.assertEqual({containers[name]: limit for name, limit in table.items()}, {name: limits[name] for name in containers.values()})

    def test_hooks_are_off_by_default_and_run_after_install_and_upgrade(self):
        jobs = lambda *args: {o['metadata']['name']: o['metadata']['annotations'].get('helm.sh/hook') for o in render(*args) if o['kind'] == 'Job'}
        self.assertEqual(jobs(), {})
        self.assertEqual(jobs('--set', 'bootstrap.enabled=true', '--set', 'init.syncUserPassword=true'),
                         {'langfuse-smoke': 'post-install,post-upgrade', 'langfuse-user-password': 'post-install,post-upgrade'})
        # The kind overlay turns the password hook on, as the README says.
        self.assertEqual(list(jobs('-f', 'deploy/kind/values.yaml')), ['langfuse-user-password'])

    def test_in_cluster_object_store_keeps_data_on_empty_dirs(self):
        (store,) = [o for o in self.kind_render() if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store']
        spec = store['spec']['template']['spec']
        volumes = {v['name']: v for v in spec['volumes']}
        mounts = {m['mountPath']: volumes[m['name']] for m in spec['containers'][0]['volumeMounts']}
        self.assertEqual(sorted(mounts), ['/data', '/tmp'])
        for volume in mounts.values():
            self.assertIn('emptyDir', volume)
        self.assertEqual([o['metadata']['name'] for o in render() if o['kind'] in ('Deployment', 'Service') and 'object-store' in o['metadata']['name']], [])

    def test_object_store_serves_no_unused_gateways(self):
        # mini turns these on by default and binds them to every interface; the chart uses S3 only.
        (store,) = [o for o in self.kind_render() if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store']
        args = store['spec']['template']['spec']['containers'][0]['args']
        for flag in ('-webdav=false', '-s3.port.iceberg=0', '-s3.port.lance=0'):
            self.assertIn(flag, args)

    def object_store(self, *args):
        objects = render('-f', 'deploy/kind/values.yaml', *args)
        (store,) = [pod_template(o)['spec'] for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store']
        (config,) = [o['data']['nginx.conf'] for o in objects if o['kind'] == 'ConfigMap' and o['metadata']['name'] == 'langfuse-object-store']
        (service,) = [o['spec'] for o in objects if o['kind'] == 'Service' and o['metadata']['name'] == 'langfuse-object-store']
        return {c['name']: c for c in store['containers']}, config, service

    def test_object_store_listens_on_loopback_behind_an_s3_proxy(self):
        # Every SeaweedFS server shares -ip.bind, so only a proxy can publish S3 without the rest.
        for flavor in ('kubernetes', 'cilium', 'none'):
            with self.subTest(flavor=flavor):
                containers, config, service = self.object_store('--set', f'networkPolicy.flavor={flavor}')
                self.assertEqual(sorted(containers), ['object-store', 'object-store-proxy'])
                store, proxy = containers['object-store'], containers['object-store-proxy']
                binds = [a for a in store['args'] if a.startswith(('-ip=', '-ip.bind='))]
                self.assertEqual(binds, ['-ip=127.0.0.1', '-ip.bind=127.0.0.1'])
                self.assertNotIn('0.0.0.0', ' '.join(store['args']))
                self.assertNotIn('ports', store)
                # The one port on the pod address is S3, and it leads to the store's S3 server.
                self.assertEqual(proxy['ports'], [{'name': 's3', 'containerPort': 8333}])
                self.assertEqual([(p['port'], p['targetPort']) for p in service['ports']], [(8333, 's3')])
                self.assertEqual(re.findall(r'listen (\S+);', config + proxy['command'][-1]), ['8333', '[::]:8333'])
                (upstream,) = re.findall(r'proxy_pass (\S+);', config)
                (s3_port,) = [a.split('=')[1] for a in store['args'] if a.startswith('-s3.port=')]
                self.assertEqual(upstream, f'127.0.0.1:{s3_port}')
                # The kubelet cannot reach loopback, and the proxy answers before the store does.
                self.assertEqual(store['readinessProbe']['exec']['command'], ['nc', '-z', '-w', '2', '127.0.0.1', s3_port])

    def test_object_store_internal_ports_can_be_exposed(self):
        containers, config, service = self.object_store('--set', 'objectStorage.inCluster.exposeInternalPorts=true')
        args = containers['object-store']['args']
        # Without -ip, SeaweedFS advertises the pod address, which other pods can reach.
        self.assertEqual([a for a in args if a.startswith('-ip')], ['-ip.bind=0.0.0.0'])
        default, default_config, default_service = self.object_store()
        self.assertEqual([a for a in args if not a.startswith('-ip')], [a for a in default['object-store']['args'] if not a.startswith('-ip')])
        self.assertEqual((config, service, containers['object-store-proxy']), (default_config, default_service, default['object-store-proxy']))

    def seaweedfs_defaults(self, image):
        version = re.search(r':(\d+)\.(\d+)[^:@]*@sha256:', image)
        self.assertIsNotNone(version, image)
        version = tuple(map(int, version.groups()))
        self.assertIn(version, SEAWEEDFS_DEFAULTS, f'no entry for {image}: read weed/command/mini.go at that tag, then add one')
        return version, {name: default for name, (default, _) in SEAWEEDFS_DEFAULTS[version].items()}

    def seaweedfs_binds(self, store):
        """Return {server: (ports, HTTP address, gRPC address)} for the rendered object-store container."""
        version, defaults = self.seaweedfs_defaults(store['image'])
        args = store['args']
        self.assertEqual(args[0], 'mini')
        flags = dict(a.split('=', 1) for a in args[1:])
        self.assertEqual(len(flags), len(args) - 1, 'a flag is given twice')
        value = lambda flag: type(defaults[flag])(flags.get(flag, defaults[flag]))
        bind = flags['-ip.bind']
        # Admin follows -ip.bind only when told to. Its gRPC address is a flag of its own.
        admin = (bind if value('-admin.allowInsecureBind') != 'false' else '127.0.0.1', value('-admin.worker.ip'))
        binds = {}
        for server, names in {'master': ['-master.port'], 'volume': ['-volume.port'], 'filer': ['-filer.port'], 'S3': ['-s3.port'],
                              'admin': ['-admin.port', '-admin.port.legacy']}.items():
            ports = [p for name in names for p in (value(name), value(name) + defaults['GrpcPortOffset'])]
            binds[server] = (ports, *(admin if server == 'admin' else (bind, bind)))
        return binds

    def store_objects(self, *args):
        return render('-f', 'deploy/kind/values.yaml', *args)

    def check_object_store(self, objects, exposed):
        """Hold everything that decides what the object store's pod listens on, and who can reach it, to a list.

        What is not on a list here fails, because it could open or move a listener: SeaweedFS reads flags,
        WEED_* variables and /etc/seaweedfs/*.toml alike. Add to a list only together with the README's port table.
        """
        (store,) = [pod_template(o)['spec'] for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store']
        for name in ('hostNetwork', 'hostPID', 'hostIPC', 'shareProcessNamespace'):
            self.assertIn(store.pop(name, False), (False,), name)
        self.assertEqual(set(store), {'automountServiceAccountToken', 'securityContext', 'containers', 'volumes'})
        self.assertEqual([c['name'] for c in store['containers']], ['object-store', 'object-store-proxy'])
        seaweed, proxy = store['containers']

        # No command, envFrom, ports or lifecycle hook: the image's entrypoint runs `weed` with these arguments alone.
        self.assertEqual(set(seaweed), {'name', 'image', 'args', 'env', 'readinessProbe', 'resources', 'securityContext', 'volumeMounts'})
        version, _ = self.seaweedfs_defaults(seaweed['image'])
        expected = ['mini', *(['-ip.bind=0.0.0.0'] if exposed else ['-ip=127.0.0.1', '-ip.bind=127.0.0.1']),
                    '-s3.port=8334', '-webdav=false', '-s3.port.iceberg=0', '-s3.port.lance=0']
        if version >= (4, 56):
            expected.append('-admin.allowInsecureBind=false')
        if version >= (4, 57):
            expected += ['-mq.broker=false', '-vector=false']
        self.assertEqual(seaweed['args'], expected)
        self.assertEqual([(e['name'], sorted(set(e) - {'name'})) for e in seaweed['env']],
                         [('AWS_ACCESS_KEY_ID', ['valueFrom']), ('AWS_SECRET_ACCESS_KEY', ['valueFrom']), ('S3_BUCKET', ['value'])])
        self.assertEqual({m['mountPath']: m['name'] for m in seaweed['volumeMounts']}, {'/tmp': 'tmp', '/data': 'data'})
        self.assertEqual(sorted(json.dumps(v, sort_keys=True) for v in store['volumes']), sorted(json.dumps(v, sort_keys=True) for v in (
            {'name': 'tmp', 'emptyDir': {}}, {'name': 'data', 'emptyDir': {}}, {'name': 'proxy-config', 'configMap': {'name': 'langfuse-object-store'}},
            {'name': 'proxy-tmp', 'emptyDir': {'sizeLimit': '16Mi'}})))

        # The proxy publishes S3 and nothing else, on 8333.
        self.assertEqual(set(proxy), {'name', 'image', 'command', 'ports', 'readinessProbe', 'resources', 'securityContext', 'volumeMounts'})
        self.assertEqual(proxy['ports'], [{'name': 's3', 'containerPort': 8333}])
        self.assertEqual(proxy['command'][:2], ['sh', '-c'])
        self.assertEqual(proxy['command'][2].splitlines(), ["if [ -f /proc/net/if_inet6 ]; then echo 'listen [::]:8333;' > /tmp/listen-ipv6.conf; fi",
                                                            "exec nginx -g 'daemon off;'"])
        self.assertEqual({m['mountPath']: m['name'] for m in proxy['volumeMounts']}, {'/etc/nginx/nginx.conf': 'proxy-config', '/tmp': 'proxy-tmp'})
        (config,) = [o['data'] for o in objects if o['kind'] == 'ConfigMap' and o['metadata']['name'] == 'langfuse-object-store']
        self.assertEqual(list(config), ['nginx.conf'])
        directives = re.sub(r'#.*', '', config['nginx.conf'])
        self.assertEqual(re.findall(r'\b(listen|include|proxy_pass)\s+([^;]+);', directives),
                         [('listen', '8333'), ('include', '/tmp/listen-ipv6*.conf'), ('proxy_pass', '127.0.0.1:8334')])

        # One Service leads to the pod, and it has the one port. A policy of the chart, where there is one, admits only that.
        labels = {'app.kubernetes.io/name': 'langfuse', 'app.kubernetes.io/component': 'object-store'}
        services = [o['spec'] for o in objects if o['kind'] == 'Service' and o['spec']['selector'].items() <= labels.items()]
        self.assertEqual(services, [{'selector': labels, 'ports': [{'name': 's3', 'port': 8333, 'targetPort': 's3'}]}])
        admitted = []
        for o in objects:
            if o['kind'] == 'NetworkPolicy' and 'Ingress' in o['spec']['policyTypes']:
                selector = o['spec']['podSelector']
                self.assertLessEqual(set(selector), {'matchLabels'}, o['metadata']['name'])
                if selector.get('matchLabels', {}).items() <= labels.items():
                    admitted += [(p['protocol'], str(p['port'])) for rule in o['spec'].get('ingress', []) for p in rule['ports']]
            if o['kind'] == 'CiliumNetworkPolicy' and o['spec']['endpointSelector'].get('matchLabels', {}).items() <= labels.items() \
                    and 'matchExpressions' not in o['spec']['endpointSelector']:
                admitted += [(p['protocol'], str(p['port'])) for rule in o['spec'].get('ingress', []) for to in rule.get('toPorts', []) for p in to['ports']]
        policies = any(o['kind'] in ('NetworkPolicy', 'CiliumNetworkPolicy') for o in objects)
        self.assertEqual(admitted, [('TCP', '8333')] if policies else [])

    def test_object_store_configuration_is_exactly_what_is_documented(self):
        for flavor, tls in itertools.product(('kubernetes', 'cilium', 'none'), ('false', 'true')):
            renders = []
            for exposed in ('false', 'true'):
                with self.subTest(flavor=flavor, tls=tls, exposed=exposed):
                    objects = self.store_objects('--set', f'networkPolicy.flavor={flavor}', '--set', f'webTls.enabled={tls}', '--set', 'webTls.secretName=tls',
                                                 '--set', f'objectStorage.inCluster.exposeInternalPorts={exposed}')
                    self.check_object_store(copy.deepcopy(objects), exposed == 'true')
                    renders.append(objects)
            # The option changes the listen address and nothing else in the whole chart: no Service, container port or policy.
            with self.subTest(flavor=flavor, tls=tls, differs='only in the listen address'):
                for objects in renders:
                    (store,) = [o for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store']
                    seaweed = store['spec']['template']['spec']['containers'][0]
                    seaweed['args'] = [a for a in seaweed['args'] if not a.startswith(('-ip=', '-ip.bind='))]
                self.assertEqual(*renders)

    def test_object_store_check_refuses_any_other_configuration(self):
        def pod(objects):
            return next(pod_template(o)['spec'] for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store')

        def spec(objects, kind, name):
            return next(o['spec'] for o in objects if (o['kind'], o['metadata']['name']) == (kind, name))
        flag = lambda *flags: lambda o: pod(o)['containers'][0]['args'].extend(flags)
        first = lambda **fields: lambda o: pod(o)['containers'][0].update(fields)
        changes = {
            'envFrom': first(envFrom=[{'configMapRef': {'name': 'settings'}}]),
            'command': first(command=['sh', '-c', 'exec /entrypoint.sh "$@" -filer.port=9999 -ip.bind=0.0.0.0', '--']),
            'hostNetwork': lambda o: pod(o).update(hostNetwork=True),
            'hostPID': lambda o: pod(o).update(hostPID=True),
            'hostIPC': lambda o: pod(o).update(hostIPC=True),
            'a WEED_ variable': lambda o: pod(o)['containers'][0]['env'].append({'name': 'WEED_IP_BIND', 'value': '0.0.0.0'}),
            'a container port': first(ports=[{'containerPort': 8888}]),
            'a host port': lambda o: pod(o)['containers'][1]['ports'][0].update(hostPort=8333),
            'a lifecycle hook': first(lifecycle={'postStart': {'exec': {'command': ['weed', 'filer']}}}),
            'another container': lambda o: pod(o)['containers'].append({'name': 'extra', 'image': 'x'}),
            'an init container': lambda o: pod(o).update(initContainers=[{'name': 'extra', 'image': 'x', 'restartPolicy': 'Always'}]),
            'a settings file': lambda o: pod(o)['containers'][0]['volumeMounts'].append({'name': 'tmp', 'mountPath': '/etc/seaweedfs'}),
            'a moved port': flag('-filer.port=9999'), 'a moved gRPC port': flag('-filer.port.grpc=9999'),
            'a flag twice': flag('-ip.bind=0.0.0.0'), 'an unknown flag': flag('-new.port=1'), 'a double dash': flag('--ip.bind=0.0.0.0'),
            'another nginx server': lambda o: next(x for x in o if x['kind'] == 'ConfigMap' and x['metadata']['name'] == 'langfuse-object-store')['data'].update(
                {'nginx.conf': 'stream { server { listen 8333; include /tmp/listen-ipv6*.conf; proxy_pass 127.0.0.1:8334; } server { listen 8888; proxy_pass 127.0.0.1:8888; } }'}),
            'a Service port': lambda o: spec(o, 'Service', 'langfuse-object-store')['ports'].append({'name': 'filer', 'port': 8888}),
            'a node port': lambda o: spec(o, 'Service', 'langfuse-object-store').update(type='NodePort'),
            'another Service': lambda o: o.append({'kind': 'Service', 'metadata': {'name': 'extra'}, 'spec': {'selector': {'app.kubernetes.io/component': 'object-store'}, 'ports': []}}),
            'a policy port': lambda o: spec(o, 'NetworkPolicy', 'langfuse-allow-object-store')['ingress'][0]['ports'].append({'port': 8888, 'protocol': 'TCP'}),
            'an unknown version': first(image='example/seaweedfs:4.60@sha256:' + 'a' * 64),
        }
        objects = self.store_objects()
        self.check_object_store(copy.deepcopy(objects), False)
        for name, change in changes.items():
            with self.subTest(change=name):
                changed = copy.deepcopy(objects)
                change(changed)
                self.assertNotEqual(changed, objects)
                with self.assertRaises(AssertionError):
                    self.check_object_store(changed, False)

    def test_seaweedfs_version_is_one_the_port_table_was_checked_against(self):
        images = yaml_docs((CHART / 'values.yaml').read_text())[0]['images']
        self.seaweedfs_defaults(images['objectStore'])
        for image in ('example/seaweedfs:4.60', 'example/seaweedfs:5.58', 'example/seaweedfs:4.5'):
            with self.subTest(image=image), self.assertRaisesRegex(AssertionError, 'no entry for'):
                self.seaweedfs_defaults(f"{image}@sha256:{'a' * 64}")

    def test_object_store_listeners_match_the_docs(self):
        on = ('--set', 'objectStorage.inCluster.exposeInternalPorts=true')
        words = {'127.0.0.1': 'loopback', '0.0.0.0': 'every interface'}
        columns = []
        for args in ((), on):
            containers, config, _ = self.object_store(*args)
            store = containers['object-store']
            binds = self.seaweedfs_binds(store)
            for server, (_, http, grpc) in binds.items():
                self.assertEqual(http, grpc, server)
            column = {server: (ports, words[http]) for server, (ports, http, _) in binds.items()}
            (listen,) = re.findall(r'^\s*listen (\d+);', config, re.M)
            column['nginx (publishes S3)'] = ([int(listen)], 'every interface')
            columns.append(column)
        default, exposed = columns
        opened = [server for server in default if default[server] != exposed[server]]
        kept = [server for server in binds if exposed[server][1] == 'loopback']
        self.assertEqual((opened, kept), (['master', 'volume', 'filer', 'S3'], ['admin']))

        rows = re.findall(r'^\| ([^|]+) \| ([0-9, ]+) \| (loopback|every interface) \| (loopback|every interface) \|$', (ROOT / 'README.md').read_text(), re.M)
        self.assertEqual({name.lower(): ([int(p) for p in ports.split(', ')], off, over) for name, ports, off, over in rows},
                         {server.lower(): (*default[server], exposed[server][1]) for server in default})
        self.assertEqual(len(rows), len(default))

        # Every other text that names the option says the same thing in the same words.
        said = [f"{', '.join(opened[:-1])} and {opened[-1]} servers listen on every interface", f'the {kept[0]} server stays on loopback',
                'It changes the listen address only']
        texts = {name: ' '.join(re.sub(r'^\s*# ?', '', (ROOT / name).read_text(), flags=re.M).split())
                 for name in ('README.md', 'chart/langfuse-stack/values.yaml', 'docs/lessons.md', 'chart/langfuse-stack/README.md')}
        # A released entry is history; only the one being written has to match.
        unreleased = re.search(r'^## \[Unreleased\]\n(.*?)(?=^## \[|\Z)', (ROOT / 'CHANGELOG.md').read_text(), re.M | re.S).group(1)
        if 'exposeInternalPorts' in unreleased:
            texts['CHANGELOG.md'] = ' '.join(unreleased.split())
        for name, text in texts.items():
            for words_ in said:
                with self.subTest(file=name, says=words_):
                    self.assertIn(words_, text)

    def test_object_store_at_every_known_version(self):
        digest = '@sha256:' + 'a' * 64
        for (major, minor), exposed in itertools.product(SEAWEEDFS_DEFAULTS, ('false', 'true')):
            with self.subTest(version=f'{major}.{minor}', exposed=exposed):
                objects = self.store_objects('--set', f'images.objectStore=example/seaweedfs:{major}.{minor}{digest}',
                                             '--set', f'objectStorage.inCluster.exposeInternalPorts={exposed}')
                self.check_object_store(copy.deepcopy(objects), exposed == 'true')
                store = next(o for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'langfuse-object-store')
                binds = self.seaweedfs_binds(pod_template(store)['spec']['containers'][0])
                self.assertEqual(binds['admin'][1:], ('127.0.0.1', '127.0.0.1'))
                for server in ('master', 'volume', 'filer', 'S3'):
                    self.assertEqual(set(binds[server][1:]), {'0.0.0.0' if exposed == 'true' else '127.0.0.1'}, server)

    def test_redis_password_is_not_a_process_argument(self):
        passwords = ('plain', 'a "quoted" \\ $HOME `id` \'pass\'', 'caf\u00e9', 'ends in newlines\n\n', 'ends in crlf\r\n', 'one\ntwo\rthree', '\n')
        for engine in ('redis', 'valkey'):
            redis = pod_template(next(o for o in render('--set', f'redis.engine={engine}') if o['metadata']['name'] == 'langfuse-redis' and o['kind'] == 'StatefulSet'))['spec']['containers'][0]
            # The kubelet expands $(NAME) into the argument list.
            self.assertNotIn('$(REDIS_AUTH)', json.dumps(redis.get('command', []) + redis['args']))
            for password in passwords:
                with self.subTest(engine=engine, password=password), tempfile.TemporaryDirectory() as directory:
                    # Stand in for the image's entrypoint: show the arguments and the config on stdin.
                    entrypoint = pathlib.Path(directory) / 'docker-entrypoint.sh'
                    entrypoint.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\necho ---\ncat\n')
                    entrypoint.chmod(0o755)
                    out = subprocess.run(redis['args'], env={'PATH': f'{directory}:/usr/bin:/bin', 'REDIS_AUTH': password}, capture_output=True, check=True).stdout.decode()
                    arguments, config = out.split('---\n')
                    self.assertEqual(arguments.splitlines()[:2], [f'{engine}-server', '-'])
                    if password.strip():
                        self.assertNotIn(password.strip(), arguments)
                    # One directive on one line, every byte as \xHH, so the server gets the exact Secret value.
                    quoted = re.fullmatch(r'requirepass "((?:\\x[0-9a-f]{2})+)"\n', config)
                    self.assertIsNotNone(quoted, config)
                    self.assertEqual(bytes.fromhex(quoted[1].replace('\\x', '')), password.encode())

    def test_redis_does_not_start_when_the_password_cannot_be_encoded(self):
        for engine in ('redis', 'valkey'):
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as directory:
                redis = pod_template(next(o for o in render('--set', f'redis.engine={engine}') if o['metadata']['name'] == 'langfuse-redis' and o['kind'] == 'StatefulSet'))['spec']['containers'][0]
                for name, body in (('docker-entrypoint.sh', 'echo started'), ('od', 'exit 127')):
                    stub = pathlib.Path(directory) / name
                    stub.write_text(f'#!/bin/sh\n{body}\n')
                    stub.chmod(0o755)
                result = subprocess.run(redis['args'], env={'PATH': f'{directory}:/usr/bin:/bin', 'REDIS_AUTH': 'secret'}, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('started', result.stdout)

    def test_chart_metadata(self):
        chart = yaml_docs((CHART / 'Chart.yaml').read_text())[0]
        self.assertEqual(chart['kubeVersion'], '>=1.30.0-0')
        self.assertEqual((chart['home'], chart['sources']), ('https://github.com/nickromney/langfuse', ['https://github.com/nickromney/langfuse']))
        self.assertEqual(chart['annotations']['artifacthub.io/license'], 'MIT')
        self.assertIn('MIT License', (ROOT / 'LICENSE').read_text())
        self.assertIn(f"appVersion {chart['appVersion']})", (ROOT / 'README.md').read_text())
        self.assertEqual(yaml_docs((CHART / 'values.yaml').read_text())[0]['redis']['port'], 6379)

    def test_lessons_the_chart_acts_on(self):
        # docs/lessons.md, "What the chart does", for the lessons a render can show.
        objects = render()
        named = {(obj['kind'], obj['metadata']['name']): obj for obj in objects}
        pods = {name: pod_template(obj)['spec'] for (kind, name), obj in named.items() if pod_template(obj)}
        web, worker = pods['langfuse-web'], pods['langfuse-worker']
        env = {item['name']: item.get('value') for item in web['containers'][0]['env']}
        self.assertEqual(env['HOSTNAME'], '0.0.0.0')
        for name in ('langfuse-web', 'langfuse-worker'):
            self.assertEqual(named['Deployment', name]['spec']['strategy']['rollingUpdate'], {'maxSurge': 0, 'maxUnavailable': 1})
            wait = pods[name]['initContainers'][0]
            self.assertEqual(wait['name'], 'wait-for-dependencies')
            self.assertIn('busybox:', wait['image'])
            script = wait['command'][-1]
            self.assertEqual(re.findall(r'"(langfuse-[a-z]+:\d+)"', script), ['langfuse-postgres:5432', 'langfuse-clickhouse:9000', 'langfuse-clickhouse:8123', 'langfuse-redis:6379'])
            self.assertIn('until nc -z -w 2 "${host}" "${port}"', script)
            self.assertIn('sleep 2\n', script)
        self.assertEqual([c['name'] for c in web['initContainers']], ['wait-for-dependencies'])
        migrations = worker['initContainers'][1]
        self.assertEqual(migrations['name'], 'wait-for-migrations')
        self.assertEqual(migrations['image'], web['containers'][0]['image'])
        self.assertIn('until prisma migrate status', migrations['command'][-1])
        self.assertIn('sleep 5\n', migrations['command'][-1])
        external = {(o['kind'], o['metadata']['name']): o for o in render('--set', 'postgres.mode=external', '--set', 'postgres.host=db.example.test', '--set', 'postgres.port=6432', '--set', 'redis.mode=external', '--set', 'redis.host=cache.example.test', '--set', 'redis.port=6380')}
        script = pod_template(external['Deployment', 'langfuse-web'])['spec']['initContainers'][0]['command'][-1]
        self.assertIn('"db.example.test:6432"', script)
        self.assertIn('"cache.example.test:6380"', script)
        # ClickHouse: a server-wide cap, one StatefulSet, no Keeper.
        configs = ''.join(value for obj in objects if obj['kind'] == 'ConfigMap' for value in obj['data'].values())
        self.assertIn('<max_server_memory_usage>1610612736</max_server_memory_usage>', configs)
        self.assertEqual(named['StatefulSet', 'langfuse-clickhouse']['spec']['replicas'], 1)
        self.assertNotIn('keeper', json.dumps(objects).lower())
        # Redis and Valkey: no eviction, and a memory cap below the container limit.
        for engine in ('redis', 'valkey'):
            redis = pod_template(next(o for o in render('--set', f'redis.engine={engine}') if o['metadata']['name'] == 'langfuse-redis' and o['kind'] == 'StatefulSet'))['spec']['containers'][0]
            args = redis['args']
            self.assertEqual(args[args.index('--maxmemory-policy') + 1], 'noeviction')
            cap = re.fullmatch(r'(\d+)mb', args[args.index('--maxmemory') + 1])
            limit = re.fullmatch(r'(\d+)Mi', redis['resources']['limits']['memory'])
            self.assertLess(int(cap.group(1)), int(limit.group(1)))
        # One public URL, and the LLM whitelist.
        custom = render('--set', 'publicUrl=https://langfuse.example.test', '--set', 'llmConnectionWhitelistedHost=llm.example.test')
        data = {key: value for obj in custom if obj['kind'] == 'ConfigMap' for key, value in obj['data'].items()}
        self.assertEqual(data['NEXTAUTH_URL'], 'https://langfuse.example.test')
        self.assertEqual(data['LANGFUSE_LLM_CONNECTION_WHITELISTED_HOST'], 'llm.example.test')
        default = {key: value for obj in objects if obj['kind'] == 'ConfigMap' for key, value in obj['data'].items()}
        self.assertEqual(default['NEXTAUTH_URL'], 'http://localhost:3000')
        for setting in ('llmConnectionWhitelistedHost=http://llm.example.test/v1', 'llmEgressHosts={llm.example.test:8443}'):
            failed = subprocess.run(['helm', 'template', 'example', str(CHART), '--set', 'networkPolicy.flavor=cilium', '--set', setting], cwd=ROOT, text=True, capture_output=True)
            self.assertNotEqual(failed.returncode, 0, setting)
            self.assertIn('must be a bare hostname', failed.stderr)
        # DNS under default-deny, in both flavours.
        dns = named['NetworkPolicy', 'langfuse-dns']['spec']
        self.assertEqual(dns['podSelector'], {})
        self.assertEqual(dns['egress'], [{'to': [{'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'kube-system'}}, 'podSelector': {'matchLabels': {'k8s-app': 'kube-dns'}}}], 'ports': [{'port': 53, 'protocol': 'UDP'}, {'port': 53, 'protocol': 'TCP'}]}])
        cilium = json.dumps(render('--set', 'networkPolicy.flavor=cilium'))
        self.assertIn('{"ports": [{"port": "53", "protocol": "ANY"}], "rules": {"dns": [{"matchPattern": "*"}]}}', cilium)
        self.assertIn('{"toFQDNs": [{"matchPattern": "*.amazonaws.com"}], "toPorts": [{"ports": [{"port": "443", "protocol": "TCP"}]}]}', cilium)
        for endpoint, port in (('http://minio.example.test:9000/x', '9000'), ('http://minio.example.test', '80'), ('https://minio.example.test/x', '443')):
            cilium = json.dumps(render('--set', 'networkPolicy.flavor=cilium', '--set', f'objectStorage.s3.endpoint={endpoint}'))
            self.assertIn(json.dumps({'toFQDNs': [{'matchName': 'minio.example.test'}], 'toPorts': [{'ports': [{'port': port, 'protocol': 'TCP'}]}]}), cilium)
            self.assertNotIn('amazonaws', cilium)

    def test_ingress_policies_exist_only_for_rendered_pods(self):
        external = ['--set', 'postgres.mode=external', '--set', 'postgres.host=db.example.test', '--set', 'network.externalPostgresCidrs={10.0.0.4/32}',
                    '--set', 'redis.mode=external', '--set', 'redis.host=cache.example.test', '--set', 'network.externalRedisCidrs={10.0.0.5/32}']
        cases = (([], {'web', 'clickhouse', 'postgres', 'redis'}),
                 (['--set', 'objectStorage.inCluster.enabled=true', '--set', 'objectStorage.s3.endpoint=http://langfuse-object-store:8333'], {'web', 'clickhouse', 'postgres', 'redis', 'object-store'}),
                 (external, {'web', 'clickhouse'}))
        for flavor, (args, expected) in itertools.product(('kubernetes', 'cilium'), cases):
            with self.subTest(flavor=flavor, args=args):
                objects = render('--set', f'networkPolicy.flavor={flavor}', *args)
                pods = {pod_template(obj)['metadata']['labels']['app.kubernetes.io/component'] for obj in objects if pod_template(obj)}
                self.assertEqual(pods - {'worker'}, expected)
                selected = set()
                for obj in objects:
                    spec = obj.get('spec', {})
                    if obj['kind'] == 'NetworkPolicy' and 'Ingress' in spec.get('policyTypes', []):
                        selected.add(spec['podSelector'].get('matchLabels', {}).get('app.kubernetes.io/component'))
                    if obj['kind'] == 'CiliumNetworkPolicy' and 'ingress' in spec:
                        selected.add(spec['endpointSelector'].get('matchLabels', {}).get('app.kubernetes.io/component'))
                # A policy for a pod the chart does not run would let web and worker reach
                # whatever else later carried that label.
                self.assertEqual(selected - {None, 'worker'}, expected)
                self.assertLessEqual(selected - {None}, pods)

    def test_proof_enforces_security(self):
        self.assertIn('pod-security.kubernetes.io/enforce=restricted', (ROOT / 'scripts/create-secret.sh').read_text())
        self.assertIn('pod-security.kubernetes.io/enforce=restricted', (ROOT / 'scripts/demo.sh').read_text())
        verify = (ROOT / 'scripts/verify.sh').read_text()
        for part in ('--dry-run=server', 'Namespaces enforce restricted Pod Security', 'allowPrivilegeEscalation', 'summary.json', '.evidence/latest'):
            self.assertIn(part, verify)
