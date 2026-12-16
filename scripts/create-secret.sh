#!/usr/bin/env bash
# shellcheck source=scripts/common.sh
source "$(dirname "$0")/common.sh"
assert_local_kind
umask 077
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

for namespace in langfuse observability; do
  k create namespace "$namespace" --dry-run=client -o yaml | k apply -f - >/dev/null
  k label namespace "$namespace" pod-security.kubernetes.io/enforce=restricted pod-security.kubernetes.io/enforce-version=latest --overwrite >/dev/null
done

read_secret() {
  k -n langfuse get secret langfuse-runtime -o "jsonpath={.data.$1}" 2>/dev/null |
    python3 -c 'import base64,sys; sys.stdout.buffer.write(base64.b64decode(sys.stdin.buffer.read()))'
}

get_or_generate() {
  local key=$1 value
  value=$(read_secret "$key" 2>/dev/null || true)
  if [[ -z "$value" ]]; then
    if [[ "$key" == s3-access-key-id ]]; then
      value=$(openssl rand -hex 8)
    elif [[ "$key" == init-project-secret-key ]]; then
      value=sk-lf-$(openssl rand -hex 32)
    else
      value=$(openssl rand -hex 32)
    fi
  fi
  printf '%s' "$value" > "$tmp/$key"
}

keys=(postgres-password nextauth-secret salt encryption-key clickhouse-password redis-auth
  blob-account-key init-user-password init-project-secret-key s3-access-key-id s3-secret-access-key)
for key in "${keys[@]}"; do
  get_or_generate "$key"
done
# Langfuse 4.99 does not start without this prefix. Langfuse keeps the key it
# stored first, so a new value here would not work in an existing cluster.
if [[ "$(cat "$tmp/init-project-secret-key")" != sk-lf-* ]]; then
  echo 'init-project-secret-key must start with sk-lf-. Recreate the cluster: make down, then make e2e' >&2
  exit 1
fi
if ! read_secret database-url > "$tmp/database-url" || [[ ! -s "$tmp/database-url" ]]; then
  printf 'postgresql://langfuse:%s@langfuse-postgres:5432/langfuse' \
    "$(cat "$tmp/postgres-password")" > "$tmp/database-url"
fi
args=()
for file in "$tmp"/*; do
  args+=("--from-file=$(basename "$file")=$file")
done
k -n langfuse create secret generic langfuse-runtime "${args[@]}" --dry-run=client -o yaml |
  k apply -f - >/dev/null
printf 'Basic %s' "$(printf 'pk-lf-demo:%s' "$(cat "$tmp/init-project-secret-key")" | base64 | tr -d '\n')" \
  > "$tmp/basic-auth"
k -n observability create secret generic langfuse-otlp-auth --from-file="basic-auth=$tmp/basic-auth" \
  --dry-run=client -o yaml | k apply -f - >/dev/null
