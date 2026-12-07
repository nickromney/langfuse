#!/usr/bin/env bash
# shellcheck source=scripts/common.sh
source "$(dirname "$0")/common.sh"
assert_local_kind
kind delete cluster --name "$CLUSTER_NAME"
