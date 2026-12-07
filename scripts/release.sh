#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=--dry-run
if [ "${1:-}" = --execute ] || [ "${1:-}" = --dry-run ]; then mode=$1; shift; fi
version=${1:-}
[ "$#" -eq 1 ] && [[ $version =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo 'usage: release.sh [--dry-run|--execute] X.Y.Z' >&2; exit 1; }
if git rev-parse -q --verify "refs/tags/v$version" >/dev/null || git log --all --format=%s | grep -Fxq "chore(release): bump version to $version"; then
  echo "Release $version already exists"; exit 0
fi
branch=$(git symbolic-ref --quiet --short HEAD) || { echo 'Detached HEAD' >&2; exit 1; }
[ "$branch" != main ] || { echo 'Release preparation requires a branch other than main' >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo 'Working tree is dirty' >&2; exit 1; }
echo "Plan: update VERSION, Chart.yaml and CHANGELOG.md, run checks and commit release $version"
[ "$mode" = --execute ] || exit 0
python3 - "$version" <<'PY'
import datetime
import pathlib
import re
import sys
version = sys.argv[1]
chart = pathlib.Path('chart/langfuse-stack/Chart.yaml')
text, count = re.subn(r'^version: .*$', 'version: ' + version, chart.read_text(), count=1, flags=re.M)
if count != 1:
    sys.exit('Chart version missing')
changelog = pathlib.Path('CHANGELOG.md')
content = changelog.read_text()
heading = '## [Unreleased]'
if content.count(heading) != 1 or re.search(r'^## \[' + re.escape(version) + r'\]', content, re.M):
    sys.exit('Invalid changelog headings')
content = content.replace(heading, heading + '\n\n## [' + version + '] - ' + datetime.date.today().isoformat(), 1)
pathlib.Path('VERSION').write_text(version + '\n')
chart.write_text(text)
changelog.write_text(content)
PY
if [ "${SKIP_CHECKS:-0}" != 1 ]; then make lint test check-versions; fi
git add VERSION chart/langfuse-stack/Chart.yaml CHANGELOG.md
git commit -m "chore(release): bump version to $version"
