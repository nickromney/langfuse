#!/usr/bin/env bash
# shellcheck source=scripts/common.sh
source "$(dirname "$0")/common.sh"
assert_local_kind
if ! h upgrade --install langfuse chart/langfuse-stack -n langfuse \
  -f deploy/kind/values.yaml --set "redis.engine=${REDIS_ENGINE:-redis}" --wait --timeout 15m; then
  k get pods,pvc -n langfuse >&2 || true
  k get events -n langfuse --sort-by=.lastTimestamp >&2 || true
  exit 1
fi
k apply -f deploy/kind/otel-collector.yaml
k -n observability rollout status deployment/otel-collector --timeout=5m
