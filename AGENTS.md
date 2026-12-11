# Langfuse standalone stack

This repository contains a Helm chart for Langfuse and a throwaway kind proof.
The chart supports in-cluster or external PostgreSQL, Redis, and object storage.

- `chart/langfuse-stack/`: chart templates and defaults.
- `deploy/`: kind, AKS, and EKS values; kind's OpenTelemetry collector.
- `kind/`: local cluster configuration. `scripts/`: lifecycle and verification.
- `tests/`: offline chart and repository checks. `apps/otel-demo/`: demo client.

Run `make lint test check-versions` for offline verification. Run `make e2e`
for the live proof on a host with Docker, kind, and the required tools.
Scripts must only operate against verified local kind contexts. Do not commit evidence or secrets.
Verified by: `tests/test_scripts.py` (`KindGuardTests`, `ClusterScriptTests`, `InstallScriptTests`).
Image pins live in chart `values.yaml`, the collector manifest, the kind
cluster configuration, and `apps/otel-demo/Dockerfile`. The metrics-server chart
version is pinned in `scripts/common.sh`; update version checks when changing pins.

Prepare a release on a clean non-main branch with `make release VERSION=X.Y.Z`
(or preview with `make release-dry-run VERSION=X.Y.Z`). After merging to clean
main, run `make release-tag VERSION=X.Y.Z` (or `make release-tag-dry-run
VERSION=X.Y.Z`), then push the tag explicitly. Move `VERSION` and the chart's
`version` together via `make release` only.
Verified by: `tests/test_release.py`. `make mutation-execute` checks that those tests notice a changed script.

Use `make dist VERSION=X.Y.Z` to build release assets. Every chart object carries
standard Langfuse, instance, component, version and chart labels; pod templates
omit version and chart labels, and selectors retain name and component only.
The kind proof enforces restricted Pod Security in its application namespaces.
Verified by: `tests/test_platform_contract.py` and `tests/test_wiring.py`.
