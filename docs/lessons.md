# Lessons

Defects and quirks met while running Langfuse v4 on small Kubernetes clusters, each as symptom, cause and what the chart does about it. They come from the kind proof in this repo (last run 2026-12-07) and from real AKS deploys of an earlier copy of this chart. Where a lesson comes only from those AKS deploys, it says so. Version numbers refer to Langfuse 4.89.0 unless stated.

Verified by: `tests/test_platform_contract.py` (`test_lessons_the_chart_acts_on`) and `tests/test_chart.py`, for what a render can show: `HOSTNAME`, the init containers, the rollout strategy, the ClickHouse and Redis memory settings, `NEXTAUTH_URL`, the LLM host check, DNS egress, object-storage egress and `storageClassName`. Symptoms and causes were seen on live clusters and are not re-checked offline.

## Ingestion and the API

### Legacy ingestion is dropped in v4

- **Symptom.** `POST /api/public/ingestion` returns success, but the trace never appears. `GET /api/public/traces/{id}` returns 404. A smoke test written for v3 fails.
- **Cause.** Langfuse v4 runs in an events-only mode. The legacy endpoint accepts events and then discards them.
- **What the chart does.** The smoke hook (when `bootstrap.enabled`), `make verify` and the demo app (through the collector) send OTLP to `/api/public/otel/v1/traces`. The smoke hook and `make verify` read back through `/api/public/v2/observations`. Clients on old SDKs need the same change.

### OTLP spans land in the `events` tables, not `observations`

- **Symptom.** After a span is accepted and the API returns it, `SELECT count() FROM observations` in ClickHouse is zero. A check that queries that table fails although ingestion works.
- **Cause.** Under Langfuse v4 the OTLP spans are written to the ClickHouse tables `events_full` and `events_core`. The `observations` table stays empty, although the HTTP API `/api/public/v2/observations` returns the spans.
- **What the chart does.** Nothing; this is upstream behaviour. `make verify` queries `events_full` for the ClickHouse check and the HTTP API for the read-back.

## Startup and rollout

### Next.js binds to `$HOSTNAME`

- **Symptom.** `kubectl port-forward` is refused or resets. Probes and the Service work.
- **Cause.** The Next.js standalone server binds to `$HOSTNAME`. Kubernetes sets that to the pod name, so web listens only on the pod IP. Port-forward dials localhost.
- **What the chart does.** Sets `HOSTNAME=0.0.0.0` on web, which is what Langfuse's own chart does.

### The worker must wait for web's migrations

- **Symptom.** The worker logs errors about missing tables at startup. Background migrations never run, and nothing says so later.
- **Cause.** Web runs the PostgreSQL and ClickHouse migrations as it starts. The worker started beside it, read tables that did not exist yet, and its single startup pass over background migrations failed. Waiting on web's health endpoint is not enough: on an upgrade the old web pod still answers it while the new schema is not applied.
- **What the chart does.** The worker has an init container, `wait-for-migrations`, that runs `prisma migrate status` from the web image until the database reports its schema up to date. It checks every 5 seconds with no overall timeout. A cluster deployed before this fix needs its worker restarted once.

### The `helm.sh/chart` label restarts every pod

- **Symptom.** Every `helm upgrade` restarts every pod, including the in-cluster PostgreSQL. With an `emptyDir` database that wipes the data.
- **Cause.** The standard `helm.sh/chart` label includes the chart version. Put on a pod template, it changes the template on every version bump.
- **What the chart does.** Every object carries the standard `helm.sh/chart` and `app.kubernetes.io/version` labels, but pod templates use a separate label helper (`langfuse.podLabels`) that leaves both out. Selectors use name and component only.

### Surge deadlock on small nodes

- **Symptom.** After an upgrade, ClickHouse stays Pending on a small node.
- **Cause.** The default rolling update starts a second web or worker pod before stopping the first. On an 8 GiB node, the surge pod took the memory ClickHouse needed.
- **What the chart does.** Web and worker use `maxSurge: 0` and `maxUnavailable: 1`. The old pod stops first, which costs a short outage on each upgrade.

### Dependencies that are not ready yet

- **Symptom.** Web exits at start, or the worker logs Redis timeouts, because PostgreSQL or Redis was not ready.
- **Cause.** Web runs Prisma migrations at startup and exits if PostgreSQL is unreachable at that moment. The worker holds on to noisy Redis timeout state if Redis was late.
- **What the chart does.** Web and worker both have a `wait-for-dependencies` init container (the pinned `busybox` image). It runs `nc -z -w 2` in a loop, in this order, against PostgreSQL (`postgres.host` and `postgres.port`, or the in-cluster service on 5432), ClickHouse on 9000 and 8123, and Redis (`redis.host` and its port, or the in-cluster service on 6379). Each target is retried every 2 seconds with no overall timeout, so a dependency that never appears leaves the pod in `Init`. It checks only that a TCP connection opens. It does not log in, does not use TLS and does not check that a schema exists; the worker's separate `wait-for-migrations` init container handles the schema.

### A PostgreSQL-only restart in `inCluster` mode

- **Symptom.** After PostgreSQL alone restarts (an OOM kill, say), web and worker return 500 or 503 against an empty database. The worker restarts itself; web does not.
- **Cause.** The in-cluster database is ephemeral by default, and web does not recover from a database that lost its schema.
- **What the chart does.** Nothing automatic. This came from the earlier AKS deploys and was not reproduced in this repo. Run `kubectl -n langfuse rollout restart deploy/langfuse-web deploy/langfuse-worker`. Headless init then reseeds the same org, project and keys. An external PostgreSQL does not have this problem. Turn on `postgres.inCluster.persistence` to keep data across restarts.

### SeaweedFS cannot start as root under restricted Pod Security

- **Symptom.** In a namespace that enforces the restricted Pod Security profile, the in-cluster object store pod is rejected. Once it is made to run as a non-root user, the server fails at start when it tries to create unix sockets under `/tmp`.
- **Cause.** The SeaweedFS image entrypoint starts as root, fixes the ownership of `/data` and drops privileges. Running as root violates the restricted profile. Running the container directly as its `seaweed` user (uid 1000) works, because the entrypoint skips the root-only step. With a read-only root filesystem the server then cannot create its sockets under `/tmp`.
- **What the chart does.** Runs the object store as uid 1000 with a read-only root filesystem and writable `emptyDir` volumes at `/data` and `/tmp`. The kind proof labels its namespaces `pod-security.kubernetes.io/enforce: restricted`, and the first check in `scripts/verify.sh` confirms it.

### SeaweedFS servers share one bind address

- **Symptom.** Publishing S3 from `weed mini` also publishes the master, volume and filer servers, which ask for no credentials.
- **Cause.** `-ip.bind` applies to the master, volume, filer and S3 servers together, and there is no separate address for S3. Its S3 gRPC port follows the S3 address too, so splitting the gateway out does not leave S3 alone on the network either.
- **What the chart does.** Binds SeaweedFS to loopback and runs nginx in the same pod as a TCP proxy from port 8333 to its S3 server. TCP, not HTTP, so the signed `Host` header arrives unchanged. The store's readiness check runs inside its container, because the kubelet cannot reach loopback. With `objectStorage.inCluster.exposeInternalPorts` on, the master, volume, filer and S3 servers listen on every interface; the admin server stays on loopback. It changes the listen address only: the Service and the chart's policies still open 8333 alone. `tests/test_platform_contract.py` checks both renders and the README's port table.

## Stateful components

### ClickHouse memory, and no Keeper or operator

- **Symptom.** ClickHouse is OOM-killed on a node it shares with web and worker.
- **Cause.** ClickHouse sizes its caches against the node's RAM, not the container limit.
- **What the chart does.** Sets a hard server-wide cap (`clickhouse.maxServerMemoryBytes`, 1.5 GiB by default), a per-query cap and a low thread count, and sets container requests close to measured use (800 MiB measured on kind on 2026-12-07, against a 1 GiB request and a 2 GiB limit). It runs one ClickHouse StatefulSet, with no replication, no ClickHouse Keeper and no operator. That keeps the footprint small and suits a proof or a small deployment. Upstream's production setups use replicated ClickHouse with Keeper; this chart does not.

### Redis must use `noeviction`

- **Symptom.** Ingestion jobs are lost under memory pressure, with no error.
- **Cause.** Langfuse keeps its queues in Redis. Any eviction policy can drop queued jobs.
- **What the chart does.** Starts the in-cluster Redis or Valkey with `noeviction` and `maxmemory` below the container limit. For an external cache, set the policy to no eviction yourself. If the managed service offers clustering modes, pick the one that presents a single endpoint; a mode that exposes node lists needs extra Langfuse settings.

### An empty `storageClassName` disables dynamic provisioning

- **Symptom.** Found on the first live kind run. The chart rendered without error, but a claim with an empty class does not bind to a dynamically provisioned volume, so it stays Pending and the pod that needs it does not start. ClickHouse always uses a claim.
- **Cause.** The chart wrote `storageClassName: ""` into each claim when no class was set. In Kubernetes an empty string is not the same as an omitted field: omitted means use the cluster's default StorageClass, while an empty string means no class, so dynamic provisioning is off and only a pre-created volume with no class could satisfy the claim.
- **What the chart does.** The templates omit `storageClassName` when the value is empty, so the cluster default applies. The AKS and EKS overlays set `managed-csi` and `gp3` explicitly. `tests/test_chart.py` checks that no `storageClassName` line is rendered for the default and kind values and that the overlay's class is rendered for every claim.

### A failed first install leaves a disk behind

- **Symptom.** After an atomic install rolls back, a PersistentVolumeClaim and a hook pod remain.
- **Cause.** Rollback uninstalls the release but keeps PVCs created by StatefulSet volume claim templates. On a cloud, that is a billed disk.
- **What the chart does.** Nothing. Delete the leftover PVC and hook pod by hand.

### The object-storage container must exist

- **Symptom.** With Azure Blob, uploads fail with `ContainerNotFound` (404).
- **Cause.** Langfuse 4.89.0 does not create a missing container on upload.
- **What the chart does.** Nothing for external storage. Create the container (or S3 bucket) before installing. The in-cluster SeaweedFS store (`objectStorage.inCluster.enabled`) creates its own bucket at start from the configured bucket name, so kind needs no separate step.

## Secrets and configuration

### Quote the numeric-looking encryption key

- **Symptom.** A GitOps tool using server-side apply rejects the Secret with `expected string`.
- **Cause.** The Langfuse encryption key is 64 hex characters. If every character is a digit, YAML parses it as a number.
- **What the chart does.** The chart creates no Secret. `scripts/create-secret.sh` writes values from files, so nothing is parsed as YAML. If you write Secret manifests yourself, quote the key.

### Project keys need their prefixes

- **Symptom.** `langfuse-web` runs but never becomes ready, and its health endpoint returns 500. The log says `Invalid environment variables` and names `LANGFUSE_INIT_PROJECT_SECRET_KEY` or `LANGFUSE_INIT_PROJECT_PUBLIC_KEY`.
- **Cause.** From a release after 4.95 and no later than 4.99, Langfuse requires the first project's keys to start with `sk-lf-` and `pk-lf-`. Earlier releases accepted any string.
- **What the chart does.** The values schema rejects an `init.projectPublicKey` without `pk-lf-`. The chart cannot see the secret key; `scripts/create-secret.sh` generates it with `sk-lf-`.
- **Replacing a key.** Langfuse stores the pair only when the public key is new to it. If you change only the secret key, Langfuse starts but the new key does not work. Set a new `init.projectPublicKey` and a new `init-project-secret-key` together, upgrade, move your clients to the new pair, then delete the old key in the Langfuse UI.

### One canonical `NEXTAUTH_URL`

- **Symptom.** Sign-in redirects fail or loop when the UI is reachable on more than one hostname.
- **Cause.** NextAuth wants exactly one public URL per instance.
- **What the chart does.** One value, `publicUrl`, becomes `NEXTAUTH_URL`. It defaults to `http://localhost:3000` for port-forward use. When you add a route, change the value rather than serving two hostnames. A second environment means a second stack.

### LLM connection host whitelist

- **Symptom.** Saving an LLM connection that points at an in-cluster service fails with `Invalid baseURL: Blocked IP address detected`.
- **Cause.** Langfuse blocks internal addresses in the LLM connection API unless the host is whitelisted.
- **What the chart does.** `llmConnectionWhitelistedHost` sets `LANGFUSE_LLM_CONNECTION_WHITELISTED_HOST`. Hosts listed there, and in `llmEgressHosts`, are also opened in the egress policy for web and worker: by name on `llmEgressPort` with the `cilium` flavour, and with the `kubernetes` flavour, which cannot match names, as TCP 443 and `llmEgressPort` to any address outside `networkPolicy.egressExceptCidrs` (the private and link-local ranges by default). Entries must be bare hostnames; with the `cilium` flavour, which matches them by name, the chart fails the render otherwise. Leave both empty and no model endpoint is reachable, so the playground and LLM-as-a-judge evaluators fail. The playground runs from web, the evaluators from the worker.

### Web tries outbound HTTPS at startup

- **Symptom.** Under default-deny, the network log shows web connecting to two internet addresses about 13 seconds after start.
- **Cause.** Unidentified. Seen on the earlier AKS deploys, not reproduced in this repo. It happens even with `TELEMETRY_ENABLED=false`.
- **What the chart does.** Nothing. The policy drops the traffic and Langfuse works anyway.

## Network policy

### Default-deny needs DNS egress

- **Symptom.** Pods look healthy but fail with dependency timeouts. A debug pod cannot resolve service names.
- **Cause.** Allow rules between services are not enough under default-deny: names must resolve first. The failure appears as a timeout in the caller and never reaches the destination's logs.
- **What the chart does.** DNS egress is in both policy flavours, and allows TCP and UDP. With `kubernetes`, the `langfuse-dns` policy selects every pod in the release namespace and allows TCP and UDP 53 to pods labelled `k8s-app: kube-dns` in `kube-system`. With `cilium`, the DNS rule uses protocol `ANY` on port 53 (which covers both) with a `matchPattern: "*"` DNS rule, and it is attached to web, worker, the TLS proxy and the smoke hook, which are the pods given egress rules. The other pods have no egress. The collector's and the demo's own policies in this repo also allow TCP and UDP 53. When you add your own clients under default-deny, allow DNS for them too, and open both directions: egress from the client and ingress to Langfuse (`networkPolicy.allowedClientNamespaces`). Those namespaces, and the Cilium endpoint peers in `network.webIngressFromEndpoints`, reach web on port 3000 even when the TLS proxy is on; a gateway listed in `network.webIngressFromCIDRs` reaches only the proxy on 8443 when it is on.

### Object-storage egress with a port or path

- **Symptom.** The egress rule for object storage does nothing for an endpoint that has a port or path.
- **Cause.** An early rule kept the scheme-stripped URL and hardcoded port 443.
- **What the chart does.** The `cilium` flavour parses `objectStorage.s3.endpoint` (and the Azure Blob endpoint) into host and port, and writes a `toFQDNs` rule for that name and port. With no port in the URL it uses 80 for `http` and 443 otherwise; a path is ignored. With no S3 endpoint set it allows `*.amazonaws.com` on 443. Rendering `http://minio.example.test:9000/x` gives host `minio.example.test` on port 9000. The `kubernetes` flavour cannot match by name. When any dependency is external, or object storage is not the in-cluster store, or LLM hosts are set, it allows TCP 443 to any address outside `networkPolicy.egressExceptCidrs`, and adds the external PostgreSQL and Redis ports, the LLM port, and the port parsed from a custom S3 or Azure Blob endpoint, on the same address range. It also opens the CIDRs in `network.externalPostgresCidrs` and `network.externalRedisCidrs` on their ports. An object store on a private address is therefore blocked by the first rule; narrow `networkPolicy.egressExceptCidrs` to admit it, or use the `cilium` flavour.

### CiliumNetworkPolicy before its CRD

- **Symptom.** With `networkPolicy.flavor: cilium`, a first install fails with `no matches for kind "CiliumNetworkPolicy"`.
- **Cause.** Helm's wait on the Cilium DaemonSet counts it ready at `desired - maxUnavailable`. With the default `maxUnavailable: 2` on two nodes that is zero, so Helm returned before any agent, and so any CRD, existed.
- **What the chart does.** Nothing; this is a cluster-bootstrap issue. Make sure Cilium is Ready, with its CRDs present, before installing. See [aks.md](aks.md).

### busybox `nslookup` returns NXDOMAIN for `name.namespace.svc`

- **Symptom.** A connectivity control in `scripts/verify.sh` failed on a healthy cluster. In a busybox probe pod, `nslookup langfuse-web.langfuse.svc` returned NXDOMAIN, while `nc -z langfuse-web.langfuse.svc 3000` connected.
- **Cause.** `nc` uses the libc resolver, which applies the pod's resolver search list (`svc.cluster.local` and the others) to a short name. busybox `nslookup` does not apply the search list the same way, so it asked for exactly `langfuse-web.langfuse.svc` and got NXDOMAIN. The name was fine; the tool was the problem.
- **What the repo does.** The probe checks `nslookup` against the full name `langfuse-web.langfuse.svc.cluster.local`, and uses `nc` for the port checks. When you debug name resolution from a busybox pod, use the full `svc.cluster.local` name, or test with `nc` or `wget`, which behave as your application does.

### A "blocked" network-policy check needs a positive control

- **Symptom.** A check that a probe pod cannot reach the protected services reported PASS while the probe pod itself was broken (for example its image failed to pull, or DNS did not resolve).
- **Cause.** "Cannot connect" is also what a broken probe produces. A check that only looks for failure passes for the wrong reason and says nothing about the policy.
- **What the repo does.** `scripts/verify.sh` runs a positive control in each probe namespace before it records a "blocked" result: the pod must become Ready, resolve the full name of the web service and open a connection to the Kubernetes API Service. Only then are the protected services tried, and a failed control fails the "blocked" check as well. A third check, "Allowed client reaches web", proves that the allowed namespace gets through. When you write your own policy test, include a control that must succeed from the same pod.

## Why a hand-written chart

### The upstream chart's Bitnami legacy images

- **Symptom.** The upstream Langfuse chart's default dependencies (PostgreSQL, ClickHouse, Redis) resolve to `bitnamilegacy/*` images.
- **Cause.** Bitnami changed its registry, and upstream's values route the dependency subcharts through the legacy namespace. Those images are frozen, which is a poor base to build on.
- **What this repo does.** One small chart with explicit images from the projects' own repositories, all pinned exactly, with no subcharts. The cost is that you maintain the manifests. Upstream's Docker Compose file is a good inventory of the moving parts: web, worker, PostgreSQL, ClickHouse, object storage and Redis.

## Notes from Langfuse v3 (historical)

These came from an earlier v3 deployment and may not hold for v4.

- v3 web exposed `/api/public/health` and `/api/public/ready`, and the worker `/api/health` on port 3030. The chart's probes use `/api/public/health` and `/api/health` on 3000 and 3030; the pods became Ready on the 2026-12-07 kind run with 4.89.0. Re-check them when you bump Langfuse.
- v3 accepted the legacy ingestion endpoint. v4 does not (see above).
- Some hardened image variants shipped web only, with no worker. The official worker image is needed for the worker.
- The v3 images ran as particular users (web 65532, worker 1001 with group 65533). The chart sets matching UIDs (web 65532, worker 1001 with group 65533), and the pods started with them on the 2026-12-07 kind run. Re-check them against the images when you bump Langfuse.
- An alpine Redis image had no default non-root user, so `runAsNonRoot` needs an explicit UID (999) and a matching `fsGroup`.
