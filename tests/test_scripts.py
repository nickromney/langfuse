import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


class ScriptTests(unittest.TestCase):
    def test_context_server_and_kind_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            config = tmp / 'config'
            config.write_text(json.dumps({'contexts': [{'name': 'kind-langfuse-dev', 'context': {'cluster': 'kind-langfuse-dev'}}], 'clusters': [{'name': 'kind-langfuse-dev', 'cluster': {'server': 'https://example.invalid:443'}}]}))
            (tmp / 'kind').write_text('#!/bin/sh\necho langfuse-dev\n')
            (tmp / 'kubectl').write_text('''#!/usr/bin/env python3
import json, os, sys
c = json.load(open(os.environ['KUBECONFIG']))
print(c['contexts'][0]['context']['cluster'] if '.contexts[' in sys.argv[-1] else c['clusters'][0]['cluster']['server'])
''')
            for tool in ('kind', 'kubectl'):
                (tmp / tool).chmod(0o755)
            env = dict(os.environ, PATH=f'{tmp}:' + os.environ['PATH'], KUBECONFIG=str(config))
            def run():
                return subprocess.run(['bash', '-c', 'source scripts/common.sh; assert_local_kind'], cwd=ROOT, env=env, capture_output=True)
            self.assertNotEqual(run().returncode, 0)
            data = json.loads(config.read_text())
            data['clusters'][0]['cluster']['server'] = 'https://127.0.0.1:6443'
            config.write_text(json.dumps(data))
            self.assertEqual(run().returncode, 0)
            (tmp / 'kind').write_text('#!/bin/sh\necho other\n')
            self.assertNotEqual(run().returncode, 0)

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
