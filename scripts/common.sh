#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
CLUSTER_NAME=${CLUSTER_NAME:-langfuse-dev}
[[ "$CLUSTER_NAME" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || { echo 'Invalid cluster name' >&2; exit 1; }
CONTEXT="kind-$CLUSTER_NAME"
[[ "$CONTEXT" == kind-* ]] || { echo 'Refusing non-kind context' >&2; exit 1; }
# shellcheck disable=SC2034
METRICS_SERVER_CHART_VERSION=3.13.1
# Not grep -q: it stops reading at the first match, kind dies of SIGPIPE when it
# lists a second cluster, and pipefail reports no match.
kind_cluster_exists() { kind get clusters | grep -Fx "$CLUSTER_NAME" >/dev/null; }
assert_local_kind() {
  local cluster server
  kind_cluster_exists || { echo 'Kind cluster not found' >&2; return 1; }
  cluster=$(kubectl config view -o "jsonpath={.contexts[?(@.name==\"$CONTEXT\")].context.cluster}") || return 1
  [[ "$cluster" == "$CONTEXT" ]] || { echo 'Context cluster does not match kind cluster' >&2; return 1; }
  server=$(kubectl config view -o "jsonpath={.clusters[?(@.name==\"$cluster\")].cluster.server}") || return 1
  [[ "$server" =~ ^https?://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?/?$ ]] || { echo 'Refusing non-local API server' >&2; return 1; }
}
k() { kubectl --context "$CONTEXT" "$@"; }
h() { helm --kube-context "$CONTEXT" "$@"; }
