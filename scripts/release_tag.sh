#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=--dry-run
if [ "${1:-}" = --execute ] || [ "${1:-}" = --dry-run ]; then mode=$1; shift; fi
version=${1:-}
[ "$#" -eq 1 ] && [[ $version =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo 'usage: release_tag.sh [--dry-run|--execute] X.Y.Z' >&2; exit 1; }
[ "$(cat VERSION)" = "$version" ] && [ "$(awk '/^version: / {print $2}' chart/langfuse-stack/Chart.yaml)" = "$version" ] || { echo 'Version mismatch' >&2; exit 1; }
[ "$(git symbolic-ref --quiet --short HEAD)" = "${TAG_BRANCH:-main}" ] || { echo 'Wrong branch' >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo 'Working tree is dirty' >&2; exit 1; }
! git rev-parse -q --verify "refs/tags/v$version" >/dev/null || { echo 'Tag already exists' >&2; exit 1; }
echo "Plan: create annotated tag v$version"
if [ "$mode" = --execute ]; then git tag -a "v$version" -m "Release v$version"; fi
echo "next: git push origin v$version"
