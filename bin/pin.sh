#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
mode=--dry-run
version='' sha='' tgz='' online=0
locks=()
while [ "$#" -gt 0 ]; do
  case $1 in
    --execute|--dry-run|--check|--print-sibling-chart-dir) mode=$1; shift ;;
    --version|--sha256|--tgz) opt=$1; [ "$#" -ge 2 ] || { echo "Missing argument for $opt" >&2; exit 1; }; case $opt in --version) version=$2 ;; --sha256) sha=$2 ;; --tgz) tgz=$2 ;; esac; shift 2 ;;
    --online) online=1; shift ;;
    -*) echo "Unknown option: $1" >&2; exit 1 ;;
    *) locks+=("$1"); shift ;;
  esac
done
valid_version() { [[ $1 =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; }
hash_file() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
resolve() { git -C "$root" rev-parse --verify "refs/tags/v$1^{commit}" 2>/dev/null; }
download_hash() {
  local v=$1 line hash file
  line=$(curl -fsSL "https://github.com/nickromney/langfuse/releases/download/v$v/langfuse-stack-$v.tgz.sha256") || return 1
  read -r hash file <<< "$line"
  [ "$file" = "langfuse-stack-$v.tgz" ] && [[ $hash =~ ^[0-9a-f]{64}$ ]] || return 1
  printf '%s\n' "$hash"
}
if [ "$mode" = --print-sibling-chart-dir ]; then
  ver=$(cat "$root/VERSION")
  suffix=
  if [ -n "$(git -C "$root" status --porcelain)" ] || ! git -C "$root" describe --exact-match --match "v$ver" HEAD >/dev/null 2>&1; then suffix=+dirty; fi
  printf '%s\n%s%s\n' "$root/chart/langfuse-stack" "$ver" "$suffix"
  exit 0
fi
if [ "$mode" = --check ]; then
  [ "${#locks[@]}" -gt 0 ] || { echo 'No lock files' >&2; exit 1; }
  result=0
  for lock in "${locks[@]}"; do
    reason=
    if [ ! -f "$lock" ]; then reason='lock missing'; else
      v=$(awk '$1=="version" && NF==2 {print $2}' "$lock")
      commit=$(awk '$1=="commit" && NF==2 {print $2}' "$lock")
      recorded=$(awk '$1=="sha256" && NF==3 {print $3}' "$lock")
      if ! valid_version "$v" || ! [[ $commit =~ ^[0-9a-f]{40}$ ]] || ! [[ $recorded =~ ^[0-9a-f]{64}$ ]] || [ "$(wc -l < "$lock" | tr -d ' ')" != 6 ] || ! grep -Fxq 'chart langfuse-stack' "$lock" || ! grep -Fxq 'origin github.com/nickromney/langfuse' "$lock" || ! grep -Fxq "ref v$v" "$lock" || ! grep -Fxq "sha256 langfuse-stack-$v.tgz $recorded" "$lock"; then reason='invalid lock';
      elif actual=$(resolve "$v"); then
        if [ "$actual" != "$commit" ]; then reason='tag commit changed';
        elif [ -n "$tgz" ]; then
          if ! actual=$(hash_file "$tgz") || [ "$actual" != "$recorded" ]; then reason='sha256 mismatch'; fi
        elif [ "$online" = 1 ]; then
          if ! actual=$(download_hash "$v") || [ "$actual" != "$recorded" ]; then reason='sha256 mismatch or download failed'; fi
        fi
      else reason='tag missing'; fi
    fi
    if [ -n "$reason" ]; then echo "DRIFT $lock: $reason"; result=1; else echo "OK $lock"; fi
  done
  exit "$result"
fi
if [ "${#locks[@]}" -ne 1 ] || ! valid_version "$version"; then echo 'usage: pin.sh [--execute|--dry-run] --version X.Y.Z [--sha256 HEX|--tgz FILE] LOCK' >&2; exit 1; fi
commit=$(resolve "$version") || { echo 'Release tag missing' >&2; exit 1; }
[ -z "$sha" ] || [ -z "$tgz" ] || { echo 'Choose --sha256 or --tgz' >&2; exit 1; }
if [ -n "$tgz" ]; then sha=$(hash_file "$tgz"); elif [ -z "$sha" ] && [ "$mode" = --execute ]; then sha=$(download_hash "$version"); fi
if [ -n "$sha" ] && ! [[ $sha =~ ^[0-9a-f]{64}$ ]]; then echo 'Invalid sha256' >&2; exit 1; fi
echo "Plan: pin v$version ($commit) in ${locks[0]}"
[ "$mode" = --execute ] || exit 0
[ -n "$sha" ] || { echo 'Missing sha256' >&2; exit 1; }
tmp="${locks[0]}.tmp"
trap 'rm -f "$tmp"' EXIT
printf 'chart langfuse-stack\nversion %s\norigin github.com/nickromney/langfuse\nref v%s\ncommit %s\nsha256 langfuse-stack-%s.tgz %s\n' "$version" "$version" "$commit" "$version" "$sha" > "$tmp"
mv "$tmp" "${locks[0]}"
