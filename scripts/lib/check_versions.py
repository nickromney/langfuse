#!/usr/bin/env python3
"""Check the image pin locations and the chart's Langfuse version."""
import pathlib
import re
import sys

import version_of_record

values = pathlib.Path('chart/langfuse-stack/values.yaml').read_text()
chart = pathlib.Path('chart/langfuse-stack/Chart.yaml').read_text()
try:
    version = version_of_record.read()
except (ValueError, OSError) as error:
    sys.exit(str(error))
image_section = values.split('images:', 1)[1].split('\n\n')[0]
images = re.findall(r'^  [A-Za-z][A-Za-z0-9]*: (\S+)', image_section, re.MULTILINE)
for path in ('deploy/kind/otel-collector.yaml', 'kind/cluster.yaml'):
    images.extend(re.findall(r'^\s*(?:- )?image: (\S+)', pathlib.Path(path).read_text(), re.MULTILINE))

pin = re.compile(r':v?[0-9]+(?:\.[0-9]+)+(?:-[a-zA-Z0-9.-]+)?@sha256:[0-9a-f]{64}$')
errors = [image for image in images if not pin.search(image)]
for dockerfile in sorted(pathlib.Path('apps').glob('*/Dockerfile')):
    for base in re.findall(r'^FROM (\S+)', dockerfile.read_text(), re.MULTILINE):
        images.append(base)
        if not pin.search(base):
            errors.append(f'{dockerfile}: {base} needs an exact version tag and a digest')
app_version = re.search(r'^appVersion: "([^"]+)"', chart, re.MULTILINE).group(1)
for name in ('web', 'worker'):
    image = re.search(rf'^  {name}: (\S+)', image_section, re.MULTILINE).group(1)
    if not image.split('@')[0].endswith(':' + app_version):
        errors.append(f'{name} does not match appVersion')
if errors:
    print('Invalid versions:', ', '.join(errors), file=sys.stderr)
    sys.exit(1)
metrics = re.search(r'^METRICS_SERVER_CHART_VERSION=([0-9.]+)$', pathlib.Path('scripts/common.sh').read_text(), re.MULTILINE)
if not metrics:
    sys.exit('Missing metrics-server chart version')
print(f'Versions OK: chart {version}, {len(images)} pinned images, Langfuse {app_version}, metrics-server chart {metrics.group(1)}')
