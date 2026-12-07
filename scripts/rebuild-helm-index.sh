#!/usr/bin/env bash
# Rebuild the Helm repository index from every published GitHub Release.
# Usage: rebuild-helm-index.sh OUTDIR   (needs gh, helm and a token in GH_TOKEN)
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$#" -eq 1 ] || { echo 'usage: rebuild-helm-index.sh OUTDIR' >&2; exit 1; }
out=$1
repo=${GITHUB_REPOSITORY:-nickromney/langfuse}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi
}

tags=$(gh release list --repo "$repo" --limit 1000 --exclude-drafts --json tagName --jq '.[].tagName' | sort -V)
index=
count=0
for tag in $tags; do
  [[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
  version=${tag#v}
  archive="langfuse-stack-$version.tgz"
  dir="$work/$tag"
  mkdir -p "$dir"
  gh release download "$tag" --repo "$repo" --dir "$dir" --pattern "$archive" --pattern "$archive.sha256"
  expected=$(awk '{print $1}' "$dir/$archive.sha256")
  actual=$(sha256_of "$dir/$archive")
  [ "$expected" = "$actual" ] || { echo "Checksum mismatch for $archive" >&2; exit 1; }
  rm "$dir/$archive.sha256"
  url="https://github.com/$repo/releases/download/$tag"
  if [ -n "$index" ]; then
    scripts/build-helm-index.sh "$dir" "$url" "$index"
  else
    scripts/build-helm-index.sh "$dir" "$url"
  fi
  index="$dir/index.yaml"
  count=$((count + 1))
done
[ "$count" -gt 0 ] || { echo 'No releases found' >&2; exit 1; }
cp "$index" "$out/index.yaml"
echo "Indexed $count release(s) into $out/index.yaml"
