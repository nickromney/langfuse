# langfuse

A self-hosted [Langfuse](https://langfuse.com) v4 stack as one small Helm chart with exact image pins. It runs Langfuse web and worker, ClickHouse, PostgreSQL, Redis or Valkey, and S3-compatible object storage. It is proven end to end on a local kind cluster with no cloud account: an OpenTelemetry collector and a synthetic demo app send a trace, and a verify script reads it back.

The repo exists because the upstream Helm chart pulls dependency images from Bitnami's legacy registry, and because running Langfuse v4 on a small cluster turned up a set of defects that a chart should handle for you. Those defects are written up in [docs/lessons.md](docs/lessons.md).

## What is and is not proven

| Target | Status | Evidence |
|---|---|---|
| kind (local) | Proven | `make e2e` creates the cluster, installs the chart, runs the demo and runs the checks in `scripts/verify.sh`. See the result below. |
| AKS | The chart shape ran there in its previous home | Real clusters were deployed from the earlier private copy of this chart, before the portability changes in this repo. This repo has not deployed to AKS. `deploy/aks/values.yaml` has only been rendered. See [docs/aks.md](docs/aks.md). |
| EKS | Untested | `deploy/eks/values.yaml` has only been rendered. Nothing has run on EKS. See [docs/eks.md](docs/eks.md). |

### Live result on kind

Run on 2026-12-07 with kind v0.33.0 and a node running Kubernetes 1.36.4, from an empty cluster, with the default Redis engine. `make e2e` took 301 s. `scripts/verify.sh` ran 13 checks. All 13 passed and none was skipped:

| # | Check | Result |
|---|---|---|
| 1 | Namespaces enforce restricted Pod Security | Pass |
| 2 | Pods ready | Pass |
| 3 | OTLP ingestion and read-back | Pass |
| 4 | Demo trace read-back (demo Job, then collector, then Langfuse) | Pass |
| 5 | ClickHouse contains the span | Pass |
| 6 | Object store events increased | Pass |
| 7 | Default namespace probe connectivity (positive control) | Pass |
| 8 | Default namespace protected services blocked | Pass |
| 9 | Observability namespace probe connectivity (positive control) | Pass |
| 10 | Observability namespace protected services blocked | Pass |
| 11 | Allowed client reaches web | Pass |
| 12 | Upgrade preserved pods | Pass |
| 13 | Pod memory within limits | Pass |

A "blocked" check only counts when the probe pod in the preceding connectivity check proved that it could resolve names and open a connection. See [docs/lessons.md](docs/lessons.md).

Earlier the same day, the 7-check version of the proof passed from an empty cluster with `REDIS_ENGINE=valkey` (228 s) and with Redis (219 s). The 13-check version has been run with Redis only.

On 2026-12-08, with three checks added for [changing the password](#changing-the-password), all 16 passed on kind with Redis.

The 13-check result is one run on one machine. It does not cover Valkey under the 13 checks (the 7-check run covers it), persistence turned on, the TLS proxy, the smoke hook (`bootstrap.enabled`), the Cilium policy flavour, external PostgreSQL or Redis, Azure Blob storage, AKS or EKS.

Acceptance on kind says nothing about cloud object storage, managed databases, FQDN egress policy or disk behaviour after node eviction. The AKS and EKS documents list what stays unproven.

## Prerequisites

- Docker (or another container runtime kind supports)
- `kind`, `kubectl`, `helm`, `shellcheck` and `yamllint`, which [mise](https://mise.jdx.dev) installs at the versions in `mise.toml`
- `python3`, `curl` and `openssl`, which the scripts call directly
- `uv`, for the demo app's own tests (mise does not install it)

Run `mise install` once. The demo app image is built locally and loaded into kind; nothing is pushed to a registry. The kind node needs memory: see [Memory footprint](#memory-footprint).

## Quickstart

```bash
make help      # list targets
make e2e       # create the cluster, install, run the demo, verify, in one go
```

Or step by step:

```bash
make up        # kind cluster "langfuse-dev": one node, Kubernetes 1.36.4, default CNI, plus metrics-server
make install   # create the Secrets, install the chart with deploy/kind/values.yaml, apply the collector
make demo      # build and load the demo image, run the demo Job in "demo"
make verify    # run the checks; evidence goes to .evidence/<timestamp>/
make down      # delete the cluster
```

`verify.sh` writes its evidence to `.evidence/<UTC timestamp>/` and points `.evidence/latest` at the newest run. `summary.txt` has one line per check. `summary.json` is the machine-readable result: chart and app version, cluster, Kubernetes version, Redis engine, start and finish times, the status of each check and the totals. `.evidence/` is not committed.

`CLUSTER_NAME` changes the cluster name (the kubectl and helm context is `kind-<name>`). Every script refuses to act unless the context is `kind-<name>`, kind lists that cluster and the API server of that context is on loopback (127.0.0.1, localhost or [::1]). `REDIS_ENGINE=valkey` runs the queue cache on Valkey instead of Redis:

```bash
REDIS_ENGINE=valkey make e2e
```

`make up` creates the cluster if it is missing and installs metrics-server (a Helm chart with its version pinned in `scripts/common.sh`, run with `--kubelet-insecure-tls`), so the memory check can run. `make install` creates the namespaces `langfuse` and `observability`, the Secret `langfuse-runtime` (in `langfuse`) and the Secret `langfuse-otlp-auth` (in `observability`), then installs the chart and applies the collector. `make demo` builds `otel-demo:dev` from `apps/otel-demo`, loads it into kind, and runs the Job. The Job sends five spans to the collector, and the collector forwards them to Langfuse over OTLP/HTTP with the project's keys.

Offline targets, which need no cluster: `lint` (shellcheck, yamllint, `helm lint`), `test` (renders the chart for every overlay, engine, PostgreSQL mode and policy flavour, validates the values schema, tests the release and script tooling, and checks this README's image pins) and `check-versions`.

## Using a release

Releases publish the chart as a classic Helm repository. 

```bash
helm repo add langfuse-stack https://nickromney.github.io/langfuse
helm install langfuse langfuse-stack/langfuse-stack --version 0.1.0 \
  --namespace langfuse --create-namespace -f my-values.yaml
```

The chart creates no Secret. Create the Secret `langfuse-runtime` in the release namespace before installing. [`scripts/create-secret.sh`](scripts/create-secret.sh) is the reference for its keys and for how the values are generated; the key names are under `secretKeys` in the chart's `values.yaml`. Always give an exact `--version`. Each GitHub Release attaches these files, which `make dist` also builds locally into `dist/`:

| File | Use |
|---|---|
| `langfuse-stack-X.Y.Z.tgz` | The packaged chart. A build-provenance attestation covers it. |
| `langfuse-stack-X.Y.Z.tgz.sha256` | Its SHA-256 digest, which `bin/pin.sh` records in a lock file. |
| `langfuse-stack-X.Y.Z-images.txt` | Every image in the chart's `images` block, with its digest. Use it to preload nodes, mirror images or build a registry allow-list. |
| `langfuse-stack-X.Y.Z-kind.yaml` | The manifests rendered with the kind overlay. An example of rendered output, and a way to install without Helm. |
| `langfuse-stack-X.Y.Z-values.schema.json` | The values schema, to validate your values before installing. |
| `SHA256SUMS` | Digests of the archive, the image list, the rendered manifests and the schema. |

For how releases are cut see [RELEASING.md](RELEASING.md) and [docs/versioning.md](docs/versioning.md). For wiring the chart into another repository see [docs/consuming.md](docs/consuming.md).

## Opening the UI

The kind overlay has no ingress. Use a port-forward:

```bash
kubectl --context kind-langfuse-dev port-forward svc/langfuse-web 3000:3000 -n langfuse
```

Then open <http://localhost:3000>. Headless initialisation creates these on first start:

| Item | Value |
|---|---|
| Organisation | `demo` |
| Project | `demo` |
| Project public key | `pk-lf-demo` |
| User | `admin@example.test` |

The passwords and the project secret key are generated by `scripts/create-secret.sh` and stored in the `langfuse-runtime` Secret in namespace `langfuse`. They are never printed. Read them with `kubectl` when you need them.

### Changing the password

Langfuse's "Forgot password" link needs email, which this chart does not set up, and Langfuse reads the Secret's password only when it first creates the user. With `init.syncUserPassword: true`, as in the kind overlay, each install or upgrade sets that user's password from the Secret:

1. Change `init-user-password` in the Secret. Use 8 characters or more, up to 72 bytes.
2. Run `helm upgrade`.

A hook Job updates the password, and that user has to sign in again everywhere. If the Job fails, the release fails. The Secret always wins: a password set in Langfuse itself is replaced at the next upgrade. Other users are not affected.

## Layout

| Path | Purpose |
|---|---|
| `chart/langfuse-stack` | The Helm chart (appVersion 4.90.0). It creates no Secret. `values.schema.json` validates the switches. Its metadata sets a `kubeVersion` constraint (1.30 or later), `home` and `sources`, and a licence annotation. `NOTES.txt` prints the UI command after install, and the chart has its own [README](chart/langfuse-stack/README.md). |
| `deploy/kind/values.yaml` | Values overlay for kind. Tested by `make e2e`. |
| `deploy/kind/otel-collector.yaml` | OpenTelemetry collector, its Service and network policy, in namespace `observability`. |
| `deploy/aks/values.yaml` | Example overlay for AKS. Renders; not installed from this repo. |
| `deploy/eks/values.yaml` | Example overlay for EKS. Renders; untested. |
| `kind/cluster.yaml` | kind cluster definition, node image pinned by digest. |
| `apps/otel-demo` | Synthetic demo app, run as a Job in namespace `demo`. Has its own README and tests. |
| `scripts/` | `up`, `install`, `demo`, `verify`, `down`, `create-secret`, `check-versions`, `check-memory.py`, `release`, `release_tag`, `build-release-assets`, `build-helm-index`, and helpers in `scripts/lib/`. |
| `bin/pin.sh` | Writes and checks a `langfuse-stack.lock` file for repositories that consume a release. |
| `VERSION` | The version of record. It must equal the chart `version`. |
| `RELEASING.md` | How to cut a release and how consumers use it. |
| `tests/` | Offline checks: `test_chart.py` (chart rendering and schema), `test_scripts.py` (scripts), `test_release.py` (release tooling) and `test_readme_pins.py` (README image pins). |
| `docs/` | [lessons](docs/lessons.md), [AKS](docs/aks.md), [EKS](docs/eks.md), [versioning](docs/versioning.md), [consuming the chart](docs/consuming.md). |
| `.github/workflows/ci.yml` | Runs `make lint test check-versions`, and `make e2e` on a hosted runner. Actions are pinned to commit SHAs. |
| `.github/workflows/release.yml` | Runs on a `vX.Y.Z` tag: checks the version, runs the offline checks, packages and attests the chart, and creates the GitHub Release. |
| `.github/workflows/helm-index.yml` | Runs on `main` after a release: rebuilds the Helm repository index from the published releases and deploys it to GitHub Pages. |
| `mise.toml` | Tool version pins. |
| `renovate.json` | Renovate configuration. It proposes bumps of image tags and digests and of the metrics-server chart; `make e2e` decides. |

## Chart switches

| Value | Options |
|---|---|
| `objectStorage.mode` | `s3` or `azureBlob` |
| `objectStorage.inCluster.enabled` | Runs SeaweedFS (`mini` mode, S3 on port 8333) as an in-cluster S3 store. It creates its own bucket from the configured bucket name and defaults its own endpoint (`http://langfuse-object-store:8333`); any other endpoint value fails the render. Data is on an `emptyDir`. For kind only. |
| `postgres.mode` | `inCluster` or `external` |
| `redis.mode` | `inCluster` or `external` (`redis.port` defaults to 6379) |
| `redis.engine` | `redis` or `valkey` (in-cluster only) |
| `networkPolicy.flavor` | `kubernetes`, `cilium` or `none` |
| `network.externalPostgresCidrs`, `network.externalRedisCidrs` | CIDRs for external PostgreSQL and Redis. `externalPostgresCidrs` is required by the Cilium flavour in external mode. The Kubernetes flavour opens each listed CIDR on the database or Redis port. |
| `network.webIngressFromCIDRs` | CIDRs of a gateway outside the cluster. They reach the TLS proxy when `webTls.enabled`, and web on port 3000 otherwise. |
| `networkPolicy.egressExceptCidrs` | Kubernetes flavour only. Internet egress for web and worker (TCP 443 and the configured ports) excludes these ranges; the default is the private and link-local ranges. |
| `networkPolicy.allowedClientNamespaces` | Namespaces whose pods may reach web on port 3000. |
| `webTls.enabled` | Puts a TLS proxy on port 8443 in front of web, for a gateway outside the cluster, with its own Service `langfuse-web-tls`. Allowed client namespaces still reach web on port 3000. |
| `bootstrap.enabled` | Off by default. When on, a post-install and post-upgrade hook Job sends one OTLP span and reads it back; a failure fails the release. |
| `init.syncUserPassword` | Off by default. When on, a post-install and post-upgrade hook Job sets the first user's password from the Secret. See [Changing the password](#changing-the-password). |
| `*.storageClassName` | Omitted from the claim when empty, so the cluster's default StorageClass applies. Set it only to pick a specific class. |

Every object carries the seven standard labels (`app.kubernetes.io/name`, `instance`, `component`, `part-of`, `version`, `managed-by` and `helm.sh/chart`). Pod templates omit `version` and `helm.sh/chart` on purpose, so an upgrade does not restart every pod, and selectors use name and component only. Add your own with `commonLabels`, `commonAnnotations`, `podLabels` and `podAnnotations`. The [chart README](chart/langfuse-stack/README.md) is the full consumer contract: the Secret keys, the service ports, the labels, and the flows to allow when you use your own policy with `networkPolicy.flavor: none`.

Every pod the chart renders meets the restricted Pod Security profile. The kind proof labels the namespaces `langfuse`, `observability` and `demo` with `pod-security.kubernetes.io/enforce: restricted`, and the first check confirms it. The in-cluster SeaweedFS store runs as uid 1000 with a read-only root filesystem and writable `emptyDir` volumes at `/data` and `/tmp`.

The chart creates no Secret. `scripts/create-secret.sh` generates `langfuse-runtime` for kind. For a real cluster, create the Secret yourself from your secret manager; the key names are under `secretKeys` in the chart's `values.yaml`.

`values.schema.json` rejects bad values for the mode, engine and flavour switches, the booleans and the CIDR lists at install and render time. The chart also refuses to render unless every entry under `images` has a dotted numeric tag (for example `1.37.0`) and a `@sha256:` digest, so a floating tag such as `:4` or `:latest`, or a tag without a digest, fails. See [docs/versioning.md](docs/versioning.md).

## Components and versions

Every image is pinned by exact tag and full `sha256:` digest. The table shortens each digest to its first 12 hex characters followed by `...`. `tests/test_readme_pins.py` fails if a pin in the files below is missing from this table or differs in repository, tag or digest prefix.

| Component | Pinned image | Pinned in | Constraint |
|---|---|---|---|
| Langfuse web | `docker.io/langfuse/langfuse:4.90.0@sha256:7b150f234856...` | chart `values.yaml` | Tag equals chart `appVersion`; no floating tag |
| Langfuse worker | `docker.io/langfuse/langfuse-worker:4.90.0@sha256:1859ba880b19...` | chart `values.yaml` | Same tag as web |
| ClickHouse | `docker.io/clickhouse/clickhouse-server:26.3.76.2@sha256:91acb754af1a...` | chart `values.yaml` | Langfuse v4 needs 25.12 or later; 26.3 is an LTS line |
| Redis | `docker.io/library/redis:8.8.4-alpine@sha256:1273af45b299...` | chart `values.yaml` | Langfuse v4 needs Redis 7.0 or later |
| Valkey | `docker.io/valkey/valkey:8.1.12-alpine@sha256:c3b7a10e8080...` | chart `values.yaml` | Langfuse v4 needs Valkey 8.0 or later |
| PostgreSQL | `docker.io/library/postgres:16.16-alpine@sha256:f2f98726820d...` | chart `values.yaml` | Used only in `inCluster` mode; major 16 |
| Dependency wait | `docker.io/library/busybox:1.37.0@sha256:a7dbc319b143...` | chart `values.yaml` | Init container; `verify.sh` also uses it as a probe pod |
| Smoke hook | `docker.io/curlimages/curl:8.19.0@sha256:c03110c736db...` | chart `values.yaml` | Used only when `bootstrap.enabled` |
| TLS proxy | `docker.io/nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b7684...` | chart `values.yaml` | Used only when `webTls.enabled` |
| Object store | `docker.io/chrislusf/seaweedfs:4.54@sha256:4b42c212543a...` | chart `values.yaml` | Used only when `objectStorage.inCluster.enabled` |
| OpenTelemetry collector | `docker.io/otel/opentelemetry-collector-contrib:0.166.0@sha256:3e18fe04181d...` | `deploy/kind/otel-collector.yaml` | kind proof only; tag and digest like every other pin |
| Kubernetes node (kind) | `kindest/node:v1.36.4@sha256:099e049362a1...` | `kind/cluster.yaml` | Kubernetes 1.36.4 |
| Demo app base | `python:3.13.18-slim-bookworm@sha256:f0fa218d5b06...` | `apps/otel-demo/Dockerfile` | `make check-versions` requires a dotted numeric tag and a digest |

The metrics-server Helm chart that `make up` installs is pinned by version in `scripts/common.sh`. `make check-versions` checks that it is set. The demo app's OpenTelemetry Python packages (`opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http`) are pinned at 1.45.2 in `apps/otel-demo/pyproject.toml`. Tool versions are in `mise.toml`.

See [docs/versioning.md](docs/versioning.md) for how pins move. `make check-versions` requires a tag and a digest on every pin, and requires `VERSION` to equal the chart version.

## Memory footprint

In the 12-check run earlier on 2026-12-07 (before the Pod Security check was added), `kubectl top` reported this container memory against the limits the chart sets. The `Pod memory within limits` check passed for every container with a memory limit, and passed again in the 13-check run above. The figures were not re-measured in that run.

| Container | Measured | Limit |
|---|---|---|
| ClickHouse | 800 MiB | 2 GiB |
| Langfuse web | 838 MiB | 1536 MiB |
| Langfuse worker | 419 MiB | 1 GiB |
| Object store (SeaweedFS) | 161 MiB | 512 MiB |
| PostgreSQL | 52 MiB | 512 MiB |
| Redis | 14 MiB | 256 MiB |

Those six containers add up to about 2.2 GiB. In an earlier run the same day the whole kind node, including Kubernetes system pods and the collector, used about 3.7 GiB.

Recommendation, not a measurement: give Docker 6 GiB or more, so that upgrades and spikes have room above the 3.7 GiB steady state. ClickHouse is the component to watch; see [docs/lessons.md](docs/lessons.md). `make up` installs metrics-server, so `make verify` runs its memory check on kind.

## Licence

MIT. See [LICENSE](LICENSE).
