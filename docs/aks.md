# Running on AKS

The chart shape ran on AKS in its previous home, deployed through Terraform and Helm on small clusters, before this repo's portability changes. This repo has not deployed to AKS, and `deploy/aks/values.yaml` has only been rendered (by `tests/test_chart.py`). Treat this page as notes from real deploys, not as a tested recipe. The cluster, the node pools, the storage account and the secrets are yours to provision; nothing here creates Azure resources.

## What carries over

### Azure Blob mode

Set `objectStorage.mode: azureBlob` and fill `objectStorage.azureBlob.accountName` (and `container`, default `langfuse`). The account key goes in the Secret under `blob-account-key`. Authentication is by account key. Workload identity would need upstream Langfuse support, so it is not used.

Create the storage container before installing. Langfuse 4.89.0 does not create a missing container on upload and fails with 404 `ContainerNotFound`.

### Storage class

`deploy/aks/values.yaml` sets `managed-csi` (Azure Disk CSI) for ClickHouse, in-cluster PostgreSQL and in-cluster Redis. Each claim is a billed managed disk, including while a cluster is stopped. PostgreSQL and Redis persistence are off by default for that reason.

### Cilium flavour with FQDN egress

`networkPolicy.flavor: cilium` renders `CiliumNetworkPolicy` objects, including FQDN rules (`toFQDNs`) for object storage, so egress to Blob can be allowed by name. The chart parses the Blob endpoint into host and port for that rule. The cluster needs Cilium installed. The kind proof uses the `kubernetes` flavour, so none of the Cilium policies has run from this repo.

Two cautions:

- Cilium applies FQDN rules only to traffic leaving the cluster, and whether the rule follows the real Blob CNAME chain was not proven on kind. It is something to check on a live cluster.
- A `CiliumNetworkPolicy` applied before its CRD fails the install. See below.

Use `kubernetes` for clusters on the Azure CNI network policy engine, or `none` to supply your own policy.

### CiliumNetworkPolicy CRD race

With bring-your-own Cilium, Helm's wait on the Cilium DaemonSet counts it ready at `desired - maxUnavailable`. The Cilium chart's default `maxUnavailable` of 2 gives zero on a two-node cluster, so Helm returned before any agent was ready, the CRDs did not exist yet, and the Langfuse install failed with `no matches for kind "CiliumNetworkPolicy"`. Setting `maxUnavailable: 1` makes the wait need a ready agent, and an agent turns ready only once the CRDs exist. On one node no setting makes the wait meaningful, so wait for Cilium explicitly before installing Langfuse, for example by checking that the CRD is established.

### Spot nodes

The example overlay has commented `nodeSelector` and `tolerations` for a Spot pool. Caveats:

- A Spot eviction or a nightly stop restarts every pod on a single app node together. The stack recovers without help in that case, but an eviction that takes only PostgreSQL in `inCluster` mode does not (see [lessons.md](lessons.md)).
- Azure Disk reattach after an eviction, or after a stop and start, was not tested.
- Eviction mid-rollout on a small node interacts with the no-surge rollout strategy; expect a short outage.
- Size the node for the whole stack. The Langfuse components used about 2.5 GiB at steady state in an earlier proof, and the whole kind node about 3.7 GiB in the 2026-12-07 run (see the README). An 8 GiB node fits that alongside Cilium (the app node used about 4.2 GiB with Cilium in the earlier AKS proof), but upgrades and spikes leave little headroom. Keep the ClickHouse cap, or use a 16 GiB size.

### External PostgreSQL: Azure Database for PostgreSQL Flexible Server

Set `postgres.mode: external`, `postgres.host` to the server's FQDN, and put the full connection string in the Secret under `database-url`, for example `postgresql://USER:PASSWORD@HOST:5432/langfuse?sslmode=require`. The host is used by the dependency wait and the network policy; the connection itself always comes from the Secret.

With the `cilium` flavour, set `network.externalPostgresCidrs` (a list) to the CIDRs that hold the server, for example the subnet of its private endpoint. The chart fails the render without it in external mode and never guesses. The `kubernetes` flavour does not use this value: it allows TCP 443 and `postgres.port` to any address. Reaching the server through its private endpoint and private DNS was not proven here. External mode avoids the PostgreSQL-only restart problem of the in-cluster pod.

### External Redis: Azure Managed Redis

Set `redis.mode: external`, `redis.host`, `redis.port` (the default is 6379; 10000 is the usual Azure Managed Redis port, so set it) and `redis.tls: true`. The access key goes in the Secret under `redis-auth`. Create the cache with eviction policy `NoEviction` and the clustering policy that presents one endpoint (`EnterpriseCluster`). The other clustering policy needs `REDIS_CLUSTER_ENABLED=true` and a node list, which this chart does not set.

A managed cache bills even while the cluster is stopped. Using it with public network access means restricting it by firewall to the cluster's egress address; a private endpoint adds its own cost and DNS design.

### TLS proxy for a gateway

`webTls.enabled` puts an nginx proxy on 8443 with a `kubernetes.io/tls` Secret in front of web. Use it when a gateway outside the cluster calls Langfuse. `network.webIngressFromCIDRs` then admits the gateway to the proxy rather than to `langfuse-web:3000`. The Service needs `externalTrafficPolicy: Local` so the client address survives.

## Rollout and upgrade notes

- Helm's Terraform provider diffs a local chart by the `Chart.yaml` version, not by its templates. If you drive the release from Terraform, bump the chart version in step with template edits, or pass something that changes when the templates do. The chart has no value for this.
- `bootstrap.enabled` is off by default. When on, the smoke hook runs after every install and upgrade. If the hook fails, the release fails, and under Helm's `atomic` option it rolls back. That is right for evidence but noisy on a first boot. A successful hook Job is deleted; a failed one is kept until the next hook run. `make install` uses `--wait`, not `atomic`, and does not enable the hook.
- A failed first install leaves ClickHouse's disk behind, and a failed hook leaves its pod.

## What remains unproven from this repo

- Any deploy from this repo to AKS.
- Account-key authentication against real Azure Storage, and `toFQDNs` following the real Blob hostname chain.
- PostgreSQL Flexible Server through a private endpoint, and Azure Managed Redis from the cluster.
- Azure Disk attach and reattach after Spot eviction or a stop and start.
- Ingress, TLS certificates and DNS. The earlier proof used port-forward only; a gateway or ingress is left to your platform.
- Production sizing, ClickHouse replication and high availability. The chart has none of these.
