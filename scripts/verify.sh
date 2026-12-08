#!/usr/bin/env bash
# shellcheck source=scripts/common.sh
source "$(dirname "$0")/common.sh"
assert_local_kind
set +e
evidence=".evidence/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$evidence"
started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
ln -sfn "${evidence##*/}" .evidence/latest
failures=0
number=0

record() {
  number=$((number + 1))
  printf '%s %s %s\n' "$number" "$1" "$2" | tee -a "$evidence/summary.txt"
  if [[ "$1" == FAIL ]]; then failures=$((failures + 1)); fi
}
# shellcheck disable=SC2329
cleanup() {
  [[ -z "${pf_pid:-}" ]] || kill "$pf_pid" 2>/dev/null
  [[ -z "${login_tmp:-}" ]] || rm -rf "$login_tmp"
}
trap cleanup EXIT
secret() {
  k -n langfuse get secret langfuse-runtime -o "jsonpath={.data.$1}" |
    python3 -c 'import base64,sys; sys.stdout.buffer.write(base64.b64decode(sys.stdin.buffer.read()))'
}
check_pods() {
  k -n langfuse get pods -o wide > "$evidence/pods.txt" 2>&1
  if k -n langfuse wait --for=condition=Ready pod -l app.kubernetes.io/part-of=langfuse-stack,app.kubernetes.io/component!=user-password \
    --timeout=180s >> "$evidence/pods.txt" 2>&1 &&
    k -n observability rollout status deploy/otel-collector --timeout=60s >> "$evidence/pods.txt" 2>&1; then
    record PASS 'Pods ready'
  else
    record FAIL 'Pods ready'
  fi
}
start_port_forward() {
  k -n langfuse port-forward svc/langfuse-web 13000:3000 > "$evidence/port-forward.txt" 2>&1 &
  pf_pid=$!
  for _ in $(seq 1 30); do
    curl -fsS http://127.0.0.1:13000/api/public/health >/dev/null 2>&1 && break
    sleep 1
  done
}
read_trace() {
  local trace=$1 file=$2
  for _ in $(seq 1 60); do
    if curl -fsS -u "$pk:$sk" --max-time 5 \
      "http://127.0.0.1:13000/api/public/v2/observations?traceId=$trace&limit=20" > "$file" 2>/dev/null &&
      python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(not any(
          x.get("traceId")==sys.argv[1] for x in d.get("data",[])))' "$trace" < "$file"; then
      return 0
    fi
    sleep 3
  done
  return 1
}
check_ingestion() {
  pk=$(k -n langfuse get configmap langfuse-env -o 'jsonpath={.data.LANGFUSE_INIT_PROJECT_PUBLIC_KEY}')
  sk=$(secret init-project-secret-key)
  id=$(openssl rand -hex 16)
  local span now body
  span=$(openssl rand -hex 8)
  now=$(python3 -c 'import time; print(time.time_ns())')
  body=$(python3 -c 'import json,sys
trace, span, start = sys.argv[1], sys.argv[2], int(sys.argv[3])
print(json.dumps({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name",
    "value": {"stringValue": "verify"}}]}, "scopeSpans": [{"spans": [{"traceId": trace,
    "spanId": span, "name": "verify", "kind": 1, "startTimeUnixNano": str(start),
    "endTimeUnixNano": str(start + 5000000)}]}]}]}))' "$id" "$span" "$now")
  if curl -fsS -u "$pk:$sk" -H 'content-type: application/json' -d "$body" \
    http://127.0.0.1:13000/api/public/otel/v1/traces > "$evidence/ingest.json" 2>/dev/null &&
    read_trace "$id" "$evidence/observation.json"; then
    record PASS 'OTLP ingestion and read-back'
  else
    record FAIL 'OTLP ingestion and read-back'
  fi
}
check_demo() {
  local demo_id
  demo_id=$(k -n demo logs job/otel-demo 2>/dev/null | tail -n 1 | python3 -c \
    'import json,sys,re; x=json.load(sys.stdin)["trace_id"]; assert re.fullmatch("[0-9a-f]{32}",x); print(x)' \
    2>/dev/null)
  if [[ -n "$demo_id" ]] && read_trace "$demo_id" "$evidence/demo-observation.json"; then
    record PASS 'Demo trace read-back'
  else
    record FAIL 'Demo trace read-back'
  fi
}
check_clickhouse() {
  # Langfuse v4 writes OTLP spans to the events tables; `observations` stays empty.
  # shellcheck disable=SC2016
  if k -n langfuse exec langfuse-clickhouse-0 -- sh -c \
    'clickhouse-client --user clickhouse --password "$CLICKHOUSE_PASSWORD" --query "$1"' -- \
    "SELECT count() FROM events_full WHERE trace_id = '$id'" > "$evidence/clickhouse.txt" 2>&1 &&
    [[ $(tail -n 1 "$evidence/clickhouse.txt") =~ ^[1-9][0-9]*$ ]]; then
    record PASS 'ClickHouse contains the span'
  else
    record FAIL 'ClickHouse contains the span'
  fi
}
object_count() {
  k -n langfuse exec -i deploy/langfuse-web -c web -- node - < scripts/lib/list-events.js
}
check_object_store() {
  local count
  for _ in $(seq 1 60); do
    count=$(object_count 2>> "$evidence/objects.txt")
    if [[ "$object_baseline" =~ ^[0-9]+$ && "$count" =~ ^[0-9]+$ ]] && (( count > object_baseline )); then
      printf '%s -> %s\n' "$object_baseline" "$count" > "$evidence/objects.txt"
      record PASS 'Object store events increased'
      return
    fi
    sleep 1
  done
  record FAIL 'Object store events did not increase'
}
check_network_policy() {
  local probe_image namespace host port target ready healthy blocked allowed
  probe_image=$(python3 -c 'import re; print(re.search(r"^  wait: (.+)$", open("chart/langfuse-stack/values.yaml").read(),re.M).group(1))')
  for namespace in default observability; do
    k -n "$namespace" delete pod langfuse-policy-probe --ignore-not-found --wait=true >/dev/null 2>&1
    k -n "$namespace" run langfuse-policy-probe --image="$probe_image" --restart=Never --overrides='{"spec":{"automountServiceAccountToken":false,"securityContext":{"runAsNonRoot":true,"runAsUser":65532,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"langfuse-policy-probe","image":"'"$probe_image"'","command":["sh","-c","sleep 300"],"securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}}}]}}' --command -- sh -c 'sleep 300' >> "$evidence/policy.txt" 2>&1
    ready=false; healthy=false
    if k -n "$namespace" wait --for=condition=Ready pod/langfuse-policy-probe --timeout=120s >> "$evidence/policy.txt" 2>&1; then
      ready=true
      if k -n "$namespace" exec langfuse-policy-probe -- nslookup langfuse-web.langfuse.svc.cluster.local >> "$evidence/policy.txt" 2>&1 &&
        k -n "$namespace" exec langfuse-policy-probe -- nc -z -w 3 kubernetes.default.svc 443 >> "$evidence/policy.txt" 2>&1; then healthy=true; fi
    fi
    if "$healthy"; then record PASS "$namespace probe connectivity"; else record FAIL "$namespace probe connectivity"; fi
    blocked=true; allowed=false
    if "$ready" && "$healthy"; then
      for target in 'langfuse-web 3000' 'langfuse-clickhouse 8123' 'langfuse-postgres 5432' 'langfuse-redis 6379' 'langfuse-object-store 8333'; do
        read -r host port <<< "$target"
        if k -n "$namespace" exec langfuse-policy-probe -- nc -z -w 3 "$host.langfuse.svc" "$port" >> "$evidence/policy.txt" 2>&1; then
          if [[ "$namespace" == observability && "$host" == langfuse-web ]]; then allowed=true; else blocked=false; fi
        fi
      done
    else blocked=false
    fi
    if "$blocked"; then record PASS "$namespace protected services blocked"; else record FAIL "$namespace protected services blocked"; fi
    if [[ "$namespace" == observability ]]; then
      if "$allowed"; then record PASS 'Allowed client reaches web'; else record FAIL 'Allowed client reaches web'; fi
    fi
    k -n "$namespace" delete pod langfuse-policy-probe --ignore-not-found >/dev/null 2>&1
  done
}
pod_versions() {
  local format='{range .items[*]}{.metadata.name}{" "}{.metadata.uid}{" "}'
  format+='{range .status.containerStatuses[*]}{.name}{"="}{.restartCount}{" "}{end}{"\n"}{end}'
  local rows
  rows=$(k -n langfuse get pods -l app.kubernetes.io/part-of=langfuse-stack,app.kubernetes.io/component!=user-password -o "jsonpath=$format") || return 1
  printf '%s\n' "$rows" | sort
}
inventory_valid() {
  local component
  for component in web worker clickhouse postgres redis; do
    grep -Eq "^langfuse-${component}[- ]" "$1" || return 1
  done
}
check_upgrade() {
  if ! pod_versions > "$evidence/before.txt" || ! inventory_valid "$evidence/before.txt"; then
    record FAIL 'Upgrade inventory before'
    return
  fi
  if h upgrade langfuse chart/langfuse-stack -n langfuse --reuse-values --wait --timeout 15m \
    > "$evidence/upgrade.txt" 2>&1; then
    if ! pod_versions > "$evidence/after.txt" || ! inventory_valid "$evidence/after.txt"; then
      record FAIL 'Upgrade inventory after'
      return
    fi
    if diff -u "$evidence/before.txt" "$evidence/after.txt" > "$evidence/upgrade-diff.txt"; then
      record PASS 'Upgrade preserved pods'
    else
      record FAIL 'Upgrade replaced pods'
    fi
  else
    record FAIL 'Helm upgrade'
  fi
}
login() { python3 scripts/lib/check_login.py "$1" http://127.0.0.1:13000 "$email" "$2" 2>> "$evidence/password.txt"; }
check_password() {
  local email old new encoded refused ended
  email=$(k -n langfuse get configmap langfuse-env -o 'jsonpath={.data.LANGFUSE_INIT_USER_EMAIL}')
  old=$(secret init-user-password)
  new=$(openssl rand -hex 16)
  login_tmp=$(mktemp -d)
  if ! printf %s "$old" | login login "$login_tmp/old"; then
    record FAIL 'Sign in with the Secret password'
    return
  fi
  record PASS 'Sign in with the Secret password'
  encoded=$(printf %s "$new" | base64 | tr -d '\n')
  if ! printf '{"data":{"init-user-password":"%s"}}' "$encoded" |
    k -n langfuse patch secret langfuse-runtime --patch-file /dev/stdin >/dev/null ||
    ! h upgrade langfuse chart/langfuse-stack -n langfuse --reuse-values --wait --timeout 15m \
      >> "$evidence/password.txt" 2>&1 ||
    ! printf %s "$new" | login login "$login_tmp/new"; then
    record FAIL 'Changed Secret changes the password'
    return
  fi
  record PASS 'Changed Secret changes the password'
  login session "$login_tmp/old"; ended=$?
  printf %s "$old" | login login "$login_tmp/refused"; refused=$?
  # 1 is a refusal; 2 means the check could not run.
  if (( ended == 1 && refused == 1 )); then
    record PASS 'Old password and its session refused'
  else
    record FAIL 'Old password and its session refused'
  fi
}
check_memory() {
  local available=false
  for _ in $(seq 1 120); do
    if k -n langfuse top pods --containers --no-headers > "$evidence/metrics.txt" 2>&1 && [[ -s "$evidence/metrics.txt" ]]; then available=true; break; fi
    sleep 1
  done
  if "$available"; then
    k -n langfuse get pods -o json > "$evidence/pod-limits.json"
    if python3 scripts/check-memory.py "$evidence/pod-limits.json" "$evidence/metrics.txt" \
      > "$evidence/memory-check.txt" 2>&1; then
      record PASS 'Pod memory within limits'
    else
      record FAIL 'Pod memory exceeds limits or metrics missing'
    fi
  else
    record SKIP 'Metrics unavailable'
  fi
}
check_restricted() {
  local label
  label=$(k get namespace langfuse -o 'jsonpath={.metadata.labels.pod-security\.kubernetes\.io/enforce}')
  if [[ "$label" == restricted ]] && k label namespace langfuse pod-security.kubernetes.io/enforce=restricted --overwrite --dry-run=server > "$evidence/pod-security.txt" 2>&1 && ! grep -qi violate "$evidence/pod-security.txt"; then
    record PASS 'Namespaces enforce restricted Pod Security'
  else
    record FAIL 'Namespaces enforce restricted Pod Security'
  fi
}
check_restricted
check_pods
start_port_forward
object_baseline=$(object_count 2> "$evidence/objects.txt")
check_ingestion
check_demo
check_clickhouse
check_object_store
check_network_policy
check_password
check_upgrade
check_memory
finished_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
kubernetes_version=$(k version -o json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["serverVersion"]["gitVersion"])' 2>/dev/null || true)
redis_engine=$(h get values langfuse -n langfuse -a -o json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["redis"]["engine"])' 2>/dev/null || true)
python3 scripts/lib/write_summary.py "$evidence/summary.txt" "$evidence/summary.json" "$(cat VERSION)" "$(awk '/^appVersion:/ {gsub(/"/, "", $2); print $2}' chart/langfuse-stack/Chart.yaml)" "$CONTEXT" "$kubernetes_version" "$redis_engine" "$started_at" "$finished_at" || failures=$((failures + 1))
printf 'Evidence: %s\n' "$evidence"
exit "$((failures > 0))"
