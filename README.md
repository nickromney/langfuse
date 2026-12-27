# langfuse

Run [Langfuse](https://langfuse.com) v4 on your own Kubernetes cluster, from one small [Helm](https://helm.sh) chart with exact image pins. Try it first on a local [kind](https://kind.sigs.k8s.io) cluster, with no cloud account:

```bash
git clone https://github.com/nickromney/langfuse.git
cd langfuse
make prereqs
make e2e
```

The chart runs Langfuse web and worker, ClickHouse, PostgreSQL, Redis or Valkey, and S3-compatible object storage. `make e2e` proves the stack end to end: a demo app sends a trace through an [OpenTelemetry collector](https://opentelemetry.io/docs/collector/), and a script reads it back from Langfuse.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/dark.svg">
  <img src="diagrams/light.svg" alt="The demo app sends a trace through the OpenTelemetry collector to Langfuse web, which puts it in object storage and queues a job in Redis or Valkey. The Langfuse worker takes the job and writes the trace to ClickHouse. PostgreSQL holds the settings.">
</picture>

The repo exists because the upstream Helm chart pulls dependency images from Bitnami's legacy registry, and because running Langfuse v4 on a small cluster turned up a set of defects that a chart should handle for you. Those defects are written up in [docs/lessons.md](docs/lessons.md).

## Prerequisites

Check that you have everything. For anything missing, this says how to get it:

```bash
make prereqs
```

To run the stack you need:

- [curl](https://curl.se), make, [OpenSSL](https://www.openssl.org) and [Python 3](https://www.python.org/downloads/)
- [Docker](https://docs.docker.com/get-started/get-docker/), with [6 GiB of memory or more](#memory-footprint)
- [Helm](https://helm.sh/docs/intro/install/), [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation) and [kubectl](https://kubernetes.io/docs/tasks/tools/)

To change it you also need:

- [Git](https://git-scm.com), [Node.js](https://nodejs.org), [Ruby](https://www.ruby-lang.org) and [uv](https://docs.astral.sh/uv/), for `make test`
- [Ruff](https://docs.astral.sh/ruff/), [shellcheck](https://www.shellcheck.net/) and [yamllint](https://yamllint.readthedocs.io/), for `make lint`
- [lefthook](https://lefthook.dev), for `make hooks`

Run `mise install` once and [mise](https://mise.jdx.dev) installs Helm, kind, kubectl, Ruff, shellcheck, uv and yamllint at the versions in `mise.toml`. The demo app image is built locally and loaded into kind; nothing is pushed to a registry.

## Quickstart

```bash
make e2e       # check the prerequisites, create the cluster, install, run the demo, verify, in one go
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

`make up` creates the cluster if it is missing and installs [metrics-server](https://github.com/kubernetes-sigs/metrics-server) (a Helm chart with its version pinned in `scripts/common.sh`, run with `--kubelet-insecure-tls`), so the memory check can run. `make install` creates the namespaces `langfuse` and `observability`, the Secret `langfuse-runtime` (in `langfuse`) and the Secret `langfuse-otlp-auth` (in `observability`), then installs the chart and applies the collector. `make demo` builds `otel-demo:dev` from `apps/otel-demo`, loads it into kind, and runs the Job. The Job sends five spans to the collector, and the collector forwards them to Langfuse over OTLP/HTTP with the project's keys.

### Commands

| Command | Does |
|---|---|
| `make check-versions` | Checks that every image has a tag and a digest, and that `VERSION` equals the chart version |
| `make demo` | Builds, loads and runs the demo app |
| `make diagrams` | Draws the README diagram. Needs [D2](https://d2lang.com/) |
| `make dist` | Builds the release files into `dist/` |
| `make down` | Deletes the cluster |
| `make e2e` | Runs `prereqs`, `up`, `install`, `demo` and `verify` |
| `make help` | Lists these commands |
| `make hooks` | Installs the Git hooks: quick checks of the staged files before a commit, and `make lint test check-versions` before a push |
| `make install` | Creates the Secrets, then installs or updates the stack |
| `make lint` | Runs shellcheck, Ruff, yamllint and `helm lint` |
| `make mutation` | Lists the mutants `make mutation-execute` would make in the scripts. Runs nothing |
| `make mutation-execute` | Changes the scripts one operator at a time, in a throwaway copy, and fails if the tests still pass. Takes minutes; the report goes to `.run/mutation/` |
| `make prereqs` | Checks that the tools you need are installed |
| `make release` | Prepares and commits a release on a branch. Needs `VERSION=X.Y.Z` |
| `make release-dry-run` | Previews `make release`. Needs `VERSION=X.Y.Z` |
| `make release-tag` | Tags a release on `main`. Needs `VERSION=X.Y.Z` |
| `make release-tag-dry-run` | Previews `make release-tag`. Needs `VERSION=X.Y.Z` |
| `make test` | Renders the chart for every overlay, engine, PostgreSQL mode and policy flavour, validates the values schema, and checks that the kind proof's files agree on names, ports and Secret keys, and tests the scripts, the release tooling, this README and the demo app |
| `make up` | Creates the cluster |
| `make verify` | Checks the running stack |

Run `make lint test check-versions` before pushing; `make hooks` makes Git do it. It needs [Helm](https://helm.sh/docs/intro/install/) and the tools for `make lint` and `make test`, but no cluster.

## What is and is not proven

| Target | Status | Evidence |
|---|---|---|
| AKS | The chart shape ran there in its previous home | Real clusters were deployed from the earlier private copy of this chart, before the portability changes in this repo. This repo has not deployed to AKS. `deploy/aks/values.yaml` has only been rendered. See [docs/aks.md](docs/aks.md). |
| EKS | Untested | `deploy/eks/values.yaml` has only been rendered. Nothing has run on EKS. See [docs/eks.md](docs/eks.md). |
| kind (local) | Proven | `make e2e` creates the cluster, installs the chart, runs the demo and runs the checks in `scripts/verify.sh`. See the result below. |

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

On 2026-12-08, with three checks added for [changing the password](#changing-the-password), all 16 passed on kind with Redis. On 2026-12-16, all 16 passed again from an empty cluster with Langfuse 4.99.0. The images now pinned, including Langfuse 4.101.0, have not been run on a cluster yet.

The 13-check result is one run on one machine. It does not cover Valkey under the 13 checks (the 7-check run covers it), persistence turned on, the TLS proxy, the smoke hook (`bootstrap.enabled`), the Cilium policy flavour, external PostgreSQL or Redis, Azure Blob storage, AKS or EKS.

Acceptance on kind says nothing about cloud object storage, managed databases, FQDN egress policy or disk behaviour after node eviction. The AKS and EKS documents list what stays unproven.

## Using a release

Releases publish the chart as a classic Helm repository.

```bash
helm repo add langfuse-stack https://nickromney.github.io/langfuse
helm install langfuse langfuse-stack/langfuse-stack --version 0.4.0 \
  --namespace langfuse --create-namespace -f my-values.yaml
```

The chart creates no Secret. Create the Secret `langfuse-runtime` in the release namespace before installing. [`scripts/create-secret.sh`](scripts/create-secret.sh) is the reference for its keys and for how the values are generated; the key names are under `secretKeys` in the chart's `values.yaml`. Always give an exact `--version`. Each GitHub Release attaches these files, which `make dist` also builds locally into `dist/`:

| File | Use |
|---|---|
| `langfuse-stack-X.Y.Z-images.txt` | Every image in the chart's `images` block, with its digest. Use it to preload nodes, mirror images or build a registry allow-list. |
| `langfuse-stack-X.Y.Z-kind.yaml` | The manifests rendered with the kind overlay. An example of rendered output, and a way to install without Helm. |
| `langfuse-stack-X.Y.Z-values.schema.json` | The values schema, to validate your values before installing. |
| `langfuse-stack-X.Y.Z.tgz` | The packaged chart. A build-provenance attestation covers it. |
| `langfuse-stack-X.Y.Z.tgz.sha256` | Its SHA-256 digest, which `bin/pin.sh` records in a lock file. |
| `SHA256SUMS` | Digests of the archive, the image list, the rendered manifests and the schema. |

For how releases are cut see [RELEASING.md](RELEASING.md) and [docs/versioning.md](docs/versioning.md). For wiring the chart into another repository see [docs/consuming.md](docs/consuming.md). For a worked example see [langfuse-apim-foundry](https://github.com/nickromney/langfuse-apim-foundry), which wires this chart to simulators of Azure API Management and AI Foundry.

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

This needs chart 0.3.0 or later.

Langfuse's "Forgot password" link needs email, which this chart does not set up, and Langfuse reads the Secret's password only when it first creates the user. With `init.syncUserPassword: true`, as in the kind overlay, each install or upgrade sets that user's password from the Secret:

1. Change `init-user-password` in the Secret. Use 8 characters or more, up to 72 bytes.
2. Run `helm upgrade`.

A hook Job updates the password, and that user has to sign in again everywhere. If the Job fails, the release fails. The Secret always wins: a password set in Langfuse itself is replaced at the next upgrade. Other users are not affected.

### Managing a few users

This needs chart 0.4.0 or later.

Sign-up is off and creating users through an API needs an Enterprise licence, so for a handful of people without an identity provider, list them under `init.users`. Each install or upgrade runs the same hook Job, which creates any missing organization (by name) and user, and sets each listed role:

```yaml
init:
  usersSecret: langfuse-users
  users:
    - {email: alice@example.test, name: Alice, organization: Demo, role: ADMIN, passwordKey: alice}
    - {email: alice@example.test, organization: Research, role: VIEWER, passwordKey: alice}
    - {email: bob@example.test, name: Bob, organization: Research, role: OWNER}
```

- Roles are `OWNER`, `ADMIN`, `MEMBER`, `VIEWER` and `NONE`. In open-source Langfuse an organization role covers every project in it. A person in two organizations has two entries.
- `passwordKey` names a key in `usersSecret`, a Secret you create and fill from wherever you keep secrets. The chart creates no Secret. Use 8 characters or more, up to 72 bytes. A password is written only when the user is created or when it differs, and a change signs that user out everywhere.
- Without a `passwordKey`, a new user gets no password, for an identity provider to sign them in, and an existing user's password is left alone.
- Nothing is removed. Members of a listed organization who are not listed are logged and left alone; remove them in Langfuse.
- A list that would leave an organization with no `OWNER` fails the release, as does a name shared by two organizations.
- All changes are made in one database transaction, so a failure changes nothing.
- The Job never prints a password.

`usersSecret` is separate from `existingSecret` so that whoever manages logins needs no access to the database and encryption keys, and only the hook Job reads it. You can point it at `existingSecret` instead.

The Job waits for Langfuse to make its own organization (`init.orgId`) first, so a listed organization of the same name is not made twice. With `init.syncUserPassword` on as well, the listed users are done first, then the first user's password. Langfuse keeps each organization role in two tables, and its database refuses a commit where they disagree; the Job writes both, as Langfuse 4.99 requires. Check this again when you move to a newer Langfuse.

## Layout

| Path | Purpose |
|---|---|
| `.github/workflows/helm-index.yml` | Runs on `main` after a release: rebuilds the Helm repository index from the published releases and deploys it to GitHub Pages. |
| `.github/workflows/release.yml` | Runs on a `vX.Y.Z` tag: checks the version, runs the offline checks, packages and attests the chart, and creates the GitHub Release. |
| `apps/otel-demo` | Synthetic demo app, run as a Job in namespace `demo`. Has its own README and tests. |
| `bin/pin.sh` | Writes and checks a `langfuse-stack.lock` file for repositories that consume a release. |
| `chart/langfuse-stack` | The Helm chart (appVersion 4.101.0). It creates no Secret. `values.schema.json` validates the switches. Its metadata sets a `kubeVersion` constraint (1.30 or later), `home` and `sources`, and a licence annotation. `NOTES.txt` prints the UI command after install, and the chart has its own [README](chart/langfuse-stack/README.md). |
| `deploy/aks/values.yaml` | Example overlay for AKS. Renders; not installed from this repo. |
| `deploy/eks/values.yaml` | Example overlay for EKS. Renders; untested. |
| `deploy/kind/otel-collector.yaml` | OpenTelemetry collector, its Service and network policy, in namespace `observability`. |
| `deploy/kind/values.yaml` | Values overlay for kind. Tested by `make e2e`. |
| `diagrams/` | The README diagram: [D2](https://d2lang.com/) source, and the SVGs `make diagrams` draws from it. |
| `docs/` | [AKS](docs/aks.md), [consuming the chart](docs/consuming.md), [EKS](docs/eks.md), [lessons](docs/lessons.md), [versioning](docs/versioning.md). |
| `kind/cluster.yaml` | kind cluster definition, node image pinned by digest. |
| `mise.toml` | Tool version pins, for [mise](https://mise.jdx.dev). |
| `RELEASING.md` | How to cut a release and how consumers use it. |
| `renovate.json` | [Renovate](https://docs.renovatebot.com) configuration. It proposes bumps of image tags and digests and of the metrics-server chart; `make e2e` decides. |
| `scripts/` | What each `make` command runs, and helpers in `scripts/lib/`. |
| `tests/` | Offline checks: `test_chart.py` (chart rendering and schema), `test_platform_contract.py` (labels, Pod Security and release files), `test_readme_pins.py` (README image pins), `test_release.py` (release tooling), `test_scripts.py` (scripts), `test_tooling.py` (`make help`, `make prereqs`, the README tables and the mutation tool) and `test_wiring.py` (names, ports and Secret keys shared between files). |
| `VERSION` | The version of record. It must equal the chart `version`. |

## Chart switches

| Value | Options |
|---|---|
| `*.storageClassName` | Omitted from the claim when empty, so the cluster's default StorageClass applies. Set it only to pick a specific class. |
| `bootstrap.enabled` | Off by default. When on, a post-install and post-upgrade hook Job sends one OTLP span and reads it back; a failure fails the release. |
| `init.syncUserPassword` | Off by default. When on, a post-install and post-upgrade hook Job sets the first user's password from the Secret. See [Changing the password](#changing-the-password). |
| `init.users`, `init.usersSecret` | Empty by default. When set, the same hook Job creates the listed organizations and users, sets their roles, and sets passwords from `usersSecret`. See [Managing a few users](#managing-a-few-users). |
| `network.externalPostgresCidrs`, `network.externalRedisCidrs` | CIDRs for external PostgreSQL and Redis. `externalPostgresCidrs` is required by the Cilium flavour in external mode. The Kubernetes flavour opens each listed CIDR on the database or Redis port. |
| `network.webIngressFromCIDRs` | CIDRs of a gateway outside the cluster. They reach the TLS proxy when `webTls.enabled`, and web on port 3000 otherwise. |
| `networkPolicy.allowedClientNamespaces` | Namespaces whose pods may reach web on port 3000. |
| `networkPolicy.egressExceptCidrs` | Kubernetes flavour only. Internet egress for web and worker (TCP 443 and the configured ports) excludes these ranges; the default is the private and link-local ranges. |
| `networkPolicy.flavor` | `kubernetes`, `cilium` or `none` |
| `objectStorage.inCluster.enabled` | Runs [SeaweedFS](https://github.com/seaweedfs/seaweedfs) (`mini` mode, S3 on port 8333) as an in-cluster S3 store. It creates its own bucket from the configured bucket name and defaults its own endpoint (`http://langfuse-object-store:8333`); any other endpoint value fails the render. Data is on an `emptyDir`. For kind only. |
| `objectStorage.inCluster.exposeInternalPorts` | Off by default: every SeaweedFS server listens on loopback, and an nginx container in the pod publishes S3 alone. When on, the master, volume, filer and S3 servers listen on every interface; the admin server stays on loopback. It changes the listen address only, and opens no Service port, container port or network policy. See [the ports](#object-store-ports) before you turn it on. |
| `objectStorage.mode` | `s3` or `azureBlob` |
| `oidc.enabled` | Off by default. Adds one generic OpenID Connect provider to the sign-in page, and lets web reach the issuer. See [Single sign-on](chart/langfuse-stack/README.md#single-sign-on). |
| `postgres.mode` | `inCluster` or `external` |
| `redis.engine` | `redis` or `valkey` (in-cluster only) |
| `redis.mode` | `inCluster` or `external` (`redis.port` defaults to 6379) |
| `webTls.enabled` | Puts a TLS proxy on port 8443 in front of web, for a gateway outside the cluster, with its own Service `langfuse-web-tls`. Allowed client namespaces still reach web on port 3000. |

### Object store ports

The in-cluster object store's pod listens on these ports. `kubectl port-forward deploy/langfuse-object-store 8888` reaches one on loopback: 8888 is the filer, and 12535 is the admin UI.

That is enough to look at a server, with no option set.

| Server | Ports | Default | With `exposeInternalPorts` |
| --- | --- | --- | --- |
| Admin | 12535, 22535, 23646, 33646 | loopback | loopback |
| Filer | 8888, 18888 | loopback | every interface |
| Master | 9333, 19333 | loopback | every interface |
| nginx (publishes S3) | 8333 | every interface | every interface |
| S3 | 8334, 18334 | loopback | every interface |
| Volume | 9340, 19340 | loopback | every interface |

Each server has an HTTP port, and a gRPC port 10000 above it. Admin answers on two pairs.

`exposeInternalPorts` is for a client in another pod, such as `weed shell`, that has to reach a server other than S3. It changes the listen address only, and with it the address the servers tell clients to use, from loopback to the pod's:

- The Service still has port 8333 alone, and the store's container still declares no port. Reach a server on the pod's IP address.
- With `networkPolicy.flavor` set to `kubernetes` or `cilium`, the chart's policy for the pod still admits only TCP 8333 from web and worker, so the option alone gives no other pod a way in. This holds where your cluster enforces network policies. Add a policy of your own that admits your client to the ports it needs.
- With `networkPolicy.flavor: none`, whatever policy you run decides. With no policy, every pod in the cluster can reach the ports in the last column that say "every interface".

What the servers ask of a caller:

- Master, volume and filer ask for no credentials, on HTTP or gRPC. Admit only clients you trust with everything in the store.
- S3 on 8333 and 8334 asks for the access key.
- S3's gRPC port, 18334, does not take the access key. Its calls manage users, policies and expired objects. They work from inside the pod and are refused from anywhere else, unless SeaweedFS has a signing key (`jwt.filer_signing.key`), which the chart does not set; then they need a token signed with it.

`tests/test_platform_contract.py` holds the pod, its Service and its policies to this section, for every policy flavour and with the option on and off. It takes the ports from the rendered arguments and, where no argument sets one, from its table of SeaweedFS defaults, which cites the upstream source. It fails for a SeaweedFS version that is not in that table. It does not start the image.

### Labels and Secrets

Every object carries the seven standard labels (`app.kubernetes.io/name`, `instance`, `component`, `part-of`, `version`, `managed-by` and `helm.sh/chart`). Pod templates omit `version` and `helm.sh/chart` on purpose, so an upgrade does not restart every pod, and selectors use name and component only. Add your own with `commonLabels`, `commonAnnotations`, `podLabels` and `podAnnotations`. The [chart README](chart/langfuse-stack/README.md) is the full consumer contract: the Secret keys, the service ports, the labels, and the flows to allow when you use your own policy with `networkPolicy.flavor: none`.

Every pod the chart renders meets the restricted Pod Security profile. The kind proof labels the namespaces `langfuse`, `observability` and `demo` with `pod-security.kubernetes.io/enforce: restricted`, and the first check confirms it. The in-cluster SeaweedFS store runs as uid 1000 with a read-only root filesystem and writable `emptyDir` volumes at `/data` and `/tmp`.

The chart creates no Secret. `scripts/create-secret.sh` generates `langfuse-runtime` for kind. For a real cluster, create the Secret yourself from your secret manager; the key names are under `secretKeys` in the chart's `values.yaml`.

`values.schema.json` rejects bad values for the mode, engine and flavour switches, the booleans and the CIDR lists at install and render time. The chart also refuses to render unless every entry under `images` has a dotted numeric tag (for example `1.37.0`) and a `@sha256:` digest, so a floating tag such as `:4` or `:latest`, or a tag without a digest, fails. See [docs/versioning.md](docs/versioning.md).

## Components and versions

Every image is pinned by exact tag and full `sha256:` digest. The table shortens each digest to its first 12 hex characters followed by `...`. `tests/test_readme_pins.py` fails if a pin in the files below is missing from this table or differs in repository, tag or digest prefix.

| Component | Pinned image | Pinned in | Constraint |
|---|---|---|---|
| ClickHouse | `docker.io/clickhouse/clickhouse-server:26.3.79.6@sha256:c85e612e088d...` | chart `values.yaml` | Langfuse v4 needs 25.12 or later; 26.3 is an LTS line |
| Demo app base | `python:3.13.18-slim-bookworm@sha256:f0fa218d5b06...` | `apps/otel-demo/Dockerfile` | `make check-versions` requires a dotted numeric tag and a digest |
| Dependency wait | `docker.io/library/busybox:1.37.0@sha256:5b0da975d434...` | chart `values.yaml` | Init container; `verify.sh` also uses it as a probe pod |
| Kubernetes node (kind) | `kindest/node:v1.36.4@sha256:099e049362a1...` | `kind/cluster.yaml` | Kubernetes 1.36.4 |
| Langfuse web | `docker.io/langfuse/langfuse:4.101.0@sha256:4992628a2ba6...` | chart `values.yaml` | Tag equals chart `appVersion`; no floating tag |
| Langfuse worker | `docker.io/langfuse/langfuse-worker:4.101.0@sha256:870d9eda1a14...` | chart `values.yaml` | Same tag as web |
| Object store | `docker.io/chrislusf/seaweedfs:4.58@sha256:f26673b1a6c7...` | chart `values.yaml` | Used only when `objectStorage.inCluster.enabled` |
| OpenTelemetry collector | `docker.io/otel/opentelemetry-collector-contrib:0.167.0@sha256:f563e1c93442...` | `deploy/kind/otel-collector.yaml` | kind proof only; tag and digest like every other pin |
| PostgreSQL | `docker.io/library/postgres:16.16-alpine@sha256:e7642ac3e515...` | chart `values.yaml` | Used only in `inCluster` mode; major 16 |
| Redis | `docker.io/library/redis:8.12.2-alpine@sha256:7c001f908c1f...` | chart `values.yaml` | Langfuse v4 needs Redis 7.0 or later |
| Smoke hook | `docker.io/curlimages/curl:8.24.0@sha256:7e4453d5b752...` | chart `values.yaml` | Used only when `bootstrap.enabled` |
| TLS proxy | `docker.io/nginx/nginx-unprivileged:1.31.11-alpine@sha256:7ed6972cf804...` | chart `values.yaml` | Used when `webTls.enabled`, and as the S3 proxy when `objectStorage.inCluster.enabled` |
| Valkey | `docker.io/valkey/valkey:8.1.13-alpine@sha256:082126f460d6...` | chart `values.yaml` | Langfuse v4 needs Valkey 8.0 or later |

The metrics-server Helm chart that `make up` installs is pinned by version in `scripts/common.sh`. `make check-versions` checks that it is set. The demo app's OpenTelemetry Python packages (`opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http`) are pinned at 1.46.2 in `apps/otel-demo/pyproject.toml`. Tool versions are in `mise.toml`.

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

The object store's pod has since gained a small nginx proxy (64 MiB limit), which these runs did not measure.

Those six containers add up to about 2.2 GiB. In an earlier run the same day the whole kind node, including Kubernetes system pods and the collector, used about 3.7 GiB.

Recommendation, not a measurement: give Docker 6 GiB or more, so that upgrades and spikes have room above the 3.7 GiB steady state. ClickHouse is the component to watch; see [docs/lessons.md](docs/lessons.md). `make up` installs metrics-server, so `make verify` runs its memory check on kind.

## Licence

MIT. See [LICENSE](LICENSE).
