#!/usr/bin/env bash
# shellcheck source=scripts/common.sh
source "$(dirname "$0")/common.sh"
assert_local_kind
docker build -t otel-demo:dev apps/otel-demo
kind load docker-image otel-demo:dev --name "$CLUSTER_NAME"
k apply -f apps/otel-demo/k8s/namespace.yaml >/dev/null
k label namespace demo pod-security.kubernetes.io/enforce=restricted pod-security.kubernetes.io/enforce-version=latest --overwrite >/dev/null
k -n demo delete job otel-demo --ignore-not-found --wait=true
k apply -f apps/otel-demo/k8s/
if ! k -n demo wait --for=condition=complete job/otel-demo --timeout=5m; then
  k -n demo logs job/otel-demo >&2 || true
  exit 1
fi
k -n demo logs job/otel-demo | tail -n 1
