#!/usr/bin/env bash
set -euo pipefail
[ "$#" -ge 2 ] && [ "$#" -le 3 ] || { echo 'usage: build-helm-index.sh DIST BASE_URL [EXISTING_INDEX]' >&2; exit 1; }
dist=$1
url=$2
if [ "$#" -eq 3 ]; then
  helm repo index "$dist" --url "$url" --merge "$3"
else
  helm repo index "$dist" --url "$url"
fi
