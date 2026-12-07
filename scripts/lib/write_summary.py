#!/usr/bin/env python3
"""Convert the verification record into a portable, secret-free result."""
import json
import sys
from pathlib import Path

source, destination, chart, app, cluster, kubernetes, redis, started, finished = sys.argv[1:]
checks = []
for line in Path(source).read_text().splitlines():
    number, status, name = line.split(' ', 2)
    if status not in ('PASS', 'FAIL', 'SKIP'):
        raise ValueError(f'Invalid status: {status}')
    checks.append({'id': int(number), 'name': name, 'status': status})
counts = {status.lower() + ('ed' if status != 'SKIP' else 'ped'): sum(c['status'] == status for c in checks) for status in ('PASS', 'FAIL', 'SKIP')}
result = {'schema': 1, 'chart_version': chart, 'app_version': app, 'cluster': cluster,
          'kubernetes_version': kubernetes, 'redis_engine': redis, 'started_at': started,
          'finished_at': finished, 'checks': checks, **counts,
          'result': 'FAIL' if counts['failed'] else 'PASS'}
Path(destination).write_text(json.dumps(result, indent=2) + '\n')
