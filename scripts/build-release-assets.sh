#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $# == 2 && $1 =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo 'usage: build-release-assets.sh VERSION OUTDIR' >&2; exit 1; }
version=$1
out=$2
[[ "$version" == "$(cat VERSION)" && "$version" == "$(awk '/^version: / {print $2}' chart/langfuse-stack/Chart.yaml)" ]] || { echo 'Version does not match chart and VERSION' >&2; exit 1; }
mkdir -p "$out"
out=$(cd "$out" && pwd)
base="langfuse-stack-$version"
helm package chart/langfuse-stack -d "$out" >/dev/null
python3 - "$out/$base-images.txt" <<'PY'
import re
import sys
from pathlib import Path
text = Path('chart/langfuse-stack/values.yaml').read_text()
block = text.split('images:\n', 1)[1].split('\n\n', 1)[0]
images = re.findall(r'^  [A-Za-z][A-Za-z0-9]*: (\S+)$', block, re.M)
if not images:
    raise ValueError('No images found')
Path(sys.argv[1]).write_text(''.join(image + '\n' for image in sorted(set(images))))
PY
helm template langfuse chart/langfuse-stack -n langfuse -f deploy/kind/values.yaml > "$out/$base-kind.yaml"
cp chart/langfuse-stack/values.schema.json "$out/$base-values.schema.json"
if command -v sha256sum >/dev/null 2>&1; then hash=(sha256sum); else hash=(shasum -a 256); fi
(cd "$out" && "${hash[@]}" "$base.tgz" "$base-images.txt" "$base-kind.yaml" "$base-values.schema.json" > SHA256SUMS && "${hash[@]}" "$base.tgz" > "$base.tgz.sha256")
