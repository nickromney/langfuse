#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=--dry-run
if [ "${1:-}" = --execute ] || [ "${1:-}" = --dry-run ]; then mode=$1; shift; fi
version=${1:-}
[ "$#" -eq 1 ] && [[ $version =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo 'usage: release.sh [--dry-run|--execute] X.Y.Z' >&2; exit 1; }
# Not grep -q: it stops reading at the first match, git log dies of SIGPIPE and pipefail reports no match.
if git rev-parse -q --verify "refs/tags/v$version" >/dev/null || git log --all --format=%s | grep -Fx "chore(release): bump version to $version" >/dev/null; then
  echo "Release $version already exists"; exit 0
fi
branch=$(git symbolic-ref --quiet --short HEAD) || { echo 'Detached HEAD' >&2; exit 1; }
[ "$branch" != main ] || { echo 'Release preparation requires a branch other than main' >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo 'Working tree is dirty' >&2; exit 1; }
echo "Plan: update VERSION, Chart.yaml and CHANGELOG.md, run checks and commit release $version"
[ "$mode" = --execute ] || exit 0
# All or nothing. The tree was clean above, so on any failure from here on,
# putting these files back to HEAD undoes everything this script did.
files=()
while read -r file; do files+=("$file"); done < <(python3 scripts/lib/version_of_record.py files)
[ "${#files[@]}" -gt 0 ] || { echo 'Cannot list the files that carry the version' >&2; exit 1; }
undo() {
  local status=$?
  [ "$status" -ne 0 ] || return 0
  git reset -q HEAD -- "${files[@]}"
  git checkout -q -- "${files[@]}"
  echo "Release $version was not prepared; nothing was changed" >&2
  exit "$status"
}
trap undo EXIT
python3 scripts/lib/version_of_record.py write "$version"
if [ "${SKIP_CHECKS:-0}" != 1 ]; then make lint test check-versions; fi
git add "${files[@]}"
git commit -m "chore(release): bump version to $version"
