#!/usr/bin/env bash
# shellcheck source=scripts/common.sh
source "$(dirname "$0")/common.sh"
if ! kind_cluster_exists; then
  kind create cluster --name "$CLUSTER_NAME" --config kind/cluster.yaml
fi
assert_local_kind
k cluster-info >/dev/null
h upgrade --install metrics-server metrics-server --repo https://kubernetes-sigs.github.io/metrics-server/ \
  --version "$METRICS_SERVER_CHART_VERSION" --namespace kube-system \
  --set 'args={--kubelet-insecure-tls}' --wait
