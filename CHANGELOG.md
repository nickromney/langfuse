# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/) as described in [docs/versioning.md](docs/versioning.md).

## [Unreleased]

### Changed

- **Before you upgrade:** new images and arguments replace every in-cluster pod once, and a pod that keeps its data on an `emptyDir` starts empty.
  - The in-cluster object store always does. It loses every stored event and media file, including events that are queued but not yet processed.
  - PostgreSQL does unless `postgres.inCluster.persistence.enabled` is on; it is off by default. It loses users, projects, API keys and settings. Langfuse makes the first user and project again from the Secret.
  - Redis or Valkey does unless `redis.persistence.enabled` is on; it is off by default. It loses queued jobs.
  - ClickHouse keeps its data on a volume. External PostgreSQL, Redis and object storage are not affected.
- Langfuse web and worker move from 4.99.0 to 4.101.0, both pinned by tag and digest. The chart `appVersion` follows. PostgreSQL migrations run on start.
- Redis 8.12.2, Valkey 8.1.13, ClickHouse 26.3.79.6, SeaweedFS 4.58, curl 8.24.0 (smoke hook), OpenTelemetry collector 0.167.0 (kind proof), and rebuilt digests for PostgreSQL 16.16 and BusyBox 1.37.0.
- The TLS proxy image moves from `nginxinc/nginx-unprivileged` 1.31.7 to `nginx/nginx-unprivileged` 1.31.11. A registry allow-list or mirror needs the new name. The in-cluster object store now uses this image too, so a cluster that runs that store must be able to pull `images.webTls` even with `webTls.enabled` off.
- The in-cluster object store turns off the admin UI's network bind, the message queue broker and the vector engine, which SeaweedFS 4.58 would otherwise start or expose. A values file that still pins SeaweedFS 4.54 keeps working: the chart passes each flag only to versions that need it.
- Tools: helm 4.3.3, uv 0.14.0, ruff 0.17.8, shellcheck 0.12.0, kubectl 1.37.4; metrics-server chart 3.14.0; demo app OpenTelemetry 1.46.2, pytest 9.2.0, setuptools 84.2.1.

### Fixed

- The in-cluster object store no longer starts the SeaweedFS WebDAV, Iceberg and Lance gateways. The chart uses only S3, and WebDAV answered on every interface without authentication. The changed arguments replace the store's pod, which empties it; see **Before you upgrade** above.
- The in-cluster object store publishes only S3, on port 8333 as before. Every SeaweedFS server now listens on loopback, behind a small nginx proxy in the same pod that forwards S3. Reach one with `kubectl port-forward deploy/langfuse-object-store 8888` (the filer; 12535 is the admin UI). With `objectStorage.inCluster.exposeInternalPorts: true`, the master, volume, filer and S3 servers listen on every interface; the admin server stays on loopback. It changes the listen address only: the Service, the container ports and the chart's network policies still open 8333 alone, so the other ports can be reached only under `networkPolicy.flavor: none` or a policy of your own. The README lists the ports and what each server asks of a caller.
- The in-cluster Redis and Valkey password is no longer a process argument. The server reads it from standard input. With Valkey it stayed readable in the process list for as long as the pod ran. The Redis pod restarts once on upgrade; see **Before you upgrade** above.
- The demo image installs the versions in `uv.lock`. It used to resolve transitive packages again at each build.

### Security

- The bumps of nginx, Redis, Valkey, curl, the OpenTelemetry collector, helm, uv, pytest and setuptools take in upstream security fixes.

## [0.4.0] - 2026-12-16

### Added

- `oidc`, off by default: sign-in through one generic OpenID Connect provider (`AUTH_CUSTOM_*`), with the client secret read from `oidc-client-secret` in the Secret and an egress policy from web to the issuer, external or in the cluster. Account linking by email and turning password sign-in off are separate switches, both off. Sign-up stays off. With `oidc` off, the rendered manifests do not change.
- `init.users` and `init.usersSecret`, empty by default. The user-password hook Job creates the listed organizations and users, sets their roles, and sets the passwords named by `passwordKey` from a Secret you create, in one transaction. It removes nobody, refuses a list that would leave an organization with no OWNER, signs out a user whose password changes, and never prints a password. With the list empty the chart renders as before.
- `make mutation` and `make mutation-execute`, which change the release, pin and install scripts one operator at a time in a throwaway copy and report any change the tests do not notice.

### Changed

- Langfuse web and worker move from 4.95.0 to 4.99.0, both pinned by tag and digest. The chart `appVersion` follows.
- **Breaking:** Langfuse 4.99 does not start unless `init-project-secret-key` in the Secret starts with `sk-lf-` and `init.projectPublicKey` starts with `pk-lf-`. Check both before you upgrade. To replace a key, change both at once, as described in [docs/lessons.md](docs/lessons.md#project-keys-need-their-prefixes). The values schema now checks the public key, and `scripts/create-secret.sh` generates the secret key with its prefix and refuses one without it.
- `make test` runs the tests in up to eight processes (`tests/parallel.py`); the same tests, each once.

### Fixed

- `make release`, `make up` and the kind context check no longer miss a match that is followed by more output. They piped into `grep -q`, which stops reading at the first match; the writer then died of SIGPIPE and `pipefail` reported no match. A second `make release` for a version already prepared failed with `Invalid changelog headings`, and with two kind clusters the scripts could report `Kind cluster not found`.
- `make check-versions` now checks an image written as `- image:`, the first key of a container.
- `make release` refuses a `Chart.yaml` with more than one `version` line.
- `make release` is all or nothing. When a check or the commit failed, it left `VERSION`, `Chart.yaml` and `CHANGELOG.md` changed; it now puts them back and says so.
- With the `kubernetes` policy flavour, the chart rendered `langfuse-allow-postgres`, `langfuse-allow-redis` and `langfuse-allow-object-store` even when it ran no such pod. It now renders an ingress policy only for a pod it runs, as the `cilium` flavour already did.

## [0.3.0] - 2026-12-10

### Added

- `init.syncUserPassword`, off by default. When on, a post-install and post-upgrade hook Job sets the first user's password from `init-user-password` in the Secret, so the password can be changed without email. A change ends that user's open sessions.
- `make prereqs`, which checks for the tools this repository needs and says how to install any that are missing. `make e2e` runs it first.

### Changed

- Langfuse web and worker move from 4.90.0 to 4.95.0, both pinned by tag and digest. The chart `appVersion` follows.

## [0.2.0] - 2026-12-07

### Changed

- Langfuse web and worker move from 4.89.0 to 4.90.0, both pinned by tag and digest. The chart `appVersion` follows.

### Fixed

- The Helm repository index is now published by a separate workflow that runs on `main` after a release and rebuilds the index from the published releases. The 0.1.0 release workflow could not deploy to GitHub Pages from a tag.
- The release tests no longer assume the repository is at 0.1.0, which made `make release` fail for any later version.
- CI no longer runs twice for pull requests or again for tags.

## [0.1.0] - 2026-12-07

First public version: a Helm chart for a self-hosted Langfuse v4 stack, with a local kind proof and release tooling.

### Added

- Helm chart `chart/langfuse-stack` (version 0.1.0, appVersion 4.89.0). It runs Langfuse web and worker, ClickHouse, PostgreSQL, Redis or Valkey, and S3-compatible object storage, with no subcharts. The chart creates no Secret; it reads the Secret named by `existingSecret` (default `langfuse-runtime`), with key names under `secretKeys`.
- Image pinning. Every image is pinned by exact tag and sha256 digest in the chart values, the OpenTelemetry collector manifest, the kind node image and the demo app base image. The chart refuses to render an image without both.
- Values switches, checked by `values.schema.json`:
  - `objectStorage.mode` (`s3` or `azureBlob`) and an in-cluster SeaweedFS store (`objectStorage.inCluster.enabled`) that creates its own bucket and endpoint;
  - `postgres.mode` and `redis.mode` (`inCluster` or `external`), and `redis.engine` (`redis` or `valkey`);
  - `networkPolicy.flavor` (`kubernetes`, `cilium` or `none`), `networkPolicy.allowedClientNamespaces` and `networkPolicy.egressExceptCidrs`;
  - `network.externalPostgresCidrs`, `network.externalRedisCidrs`, `network.webIngressFromCIDRs` and `network.webIngressFromEndpoints`;
  - `llmConnectionWhitelistedHost`, `llmEgressHosts` and `llmEgressPort`;
  - `webTls.enabled`, an optional TLS proxy on port 8443 with its own Service, for a gateway outside the cluster;
  - `bootstrap.enabled`, an optional post-install and post-upgrade hook that sends one OTLP span and reads it back;
  - persistence for in-cluster PostgreSQL and Redis, and `*.storageClassName`, omitted from claims when empty so the cluster default applies.
- Network policy in two flavours. Both default-deny, allow DNS over TCP and UDP, allow only the traffic the stack needs, and let allowed client namespaces reach web on port 3000. The `kubernetes` flavour limits internet egress to web and worker and excludes private ranges. The `cilium` flavour matches external services by hostname.
- Reliability defaults: the worker waits for web's database migrations, web and worker wait for their dependencies, pod templates carry no chart-version label so an upgrade does not restart every pod, web and worker roll out without surge, web binds to all interfaces, ClickHouse has hard memory caps, and Redis and Valkey run with `noeviction`.
- Overlays: `deploy/kind/values.yaml` (tested), and `deploy/aks/values.yaml` and `deploy/eks/values.yaml` (examples that render, not installed from this repo).
- A kind proof run by `make e2e`: a one-node kind cluster pinned by digest, metrics-server, an OpenTelemetry collector and a synthetic demo app that sends a trace over OTLP. Every script refuses to act unless the kube context's API server is on loopback and kind lists the cluster.
- `scripts/verify.sh`, which runs 13 checks: namespaces enforce restricted Pod Security; pods ready; OTLP ingestion and read-back; demo trace read-back; ClickHouse contains the span; object store events increased; connectivity of a probe pod in the `default` and `observability` namespaces (positive controls); protected services blocked from each of those namespaces; an allowed client reaching web; an upgrade that preserves pods; and pod memory within limits. On 2026-12-07 on kind v0.33.0 (Kubernetes 1.36.4), from an empty cluster, all 13 passed and none was skipped (301 s for `make e2e`). It writes `summary.json` beside the other evidence and keeps `.evidence/latest` pointing at the newest run.
- Restricted Pod Security. Every pod the chart renders meets the restricted profile, including the in-cluster SeaweedFS store (uid 1000, read-only root filesystem, writable `emptyDir` volumes at `/data` and `/tmp`). The kind proof enforces it on the `langfuse`, `observability` and `demo` namespaces.
- Standard labels on every object, with `commonLabels`, `commonAnnotations`, `podLabels` and `podAnnotations` for consumers. The chart README documents the Secret keys, ports, labels and network flows.
- Chart metadata: a `kubeVersion` constraint, `home`, `sources`, a licence annotation, `NOTES.txt` and a packaged chart README.
- Release tooling: `VERSION` as the version of record, `make release` and `make release-tag`, `make dist`, and a tag-triggered workflow that packages `langfuse-stack-X.Y.Z.tgz` with a SHA-256 file, an image list, the kind manifests, the values schema, `SHA256SUMS` and a build-provenance attestation, creates a GitHub Release and publishes a classic Helm repository index on GitHub Pages at `https://nickromney.github.io/langfuse`, and `bin/pin.sh` for consumer lock files. See [RELEASING.md](RELEASING.md).
- Offline checks: `make lint`, `make test` (chart rendering for every overlay, engine, PostgreSQL mode and policy flavour, the schema, the scripts, the release tooling, and the README image pins) and `make check-versions`.
- Tool pins in `mise.toml`, a Renovate configuration for image tags and digests and the metrics-server chart, and CI actions pinned to commit SHAs.
- Documentation: lessons learned, AKS notes, an untested EKS plan, the versioning policy and a guide to consuming the chart from another repository.

### Known limitations

- Only kind is proven by this repo, and only with the default Redis engine under the 13 checks. Valkey passed an earlier 7-check version of the proof. Persistence, the TLS proxy, the smoke hook, the Cilium flavour, external PostgreSQL and Redis, Azure Blob storage, AKS and EKS are not covered by a live run. A chart of the same shape ran on AKS before this repository existed; this repository has not deployed to AKS. The AKS and EKS overlays have only been rendered.
- The `kubernetes` network policy flavour cannot match by hostname. When a dependency is external, object storage is not the in-cluster store, or LLM hosts are set, it allows web and worker to reach any non-excluded address on TCP 443 and the configured ports.
- The in-cluster PostgreSQL, Redis and object store are single pods with no replication. The object store keeps its data on an `emptyDir`. ClickHouse runs as a single StatefulSet with no Keeper.
- The EKS example uses static S3 keys from the Secret. Workload identity is a follow-up.
- The Helm repository URL does not resolve until the first release is published.
