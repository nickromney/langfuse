# Langfuse stack

A standalone Langfuse installation with ClickHouse and optional in-cluster PostgreSQL, Redis and S3-compatible storage. See https://github.com/nickromney/langfuse for installation and operational guidance.

## Prerequisites

Kubernetes 1.30 or later, Helm, a storage class for ClickHouse and any enabled persistent claims, an existing runtime Secret, and reachable external services where configured. Network policies require a compatible CNI; the Cilium flavour requires Cilium. The in-cluster object store and ephemeral PostgreSQL are intended for proofs, not durable production storage.

## Secret contract

Create `existingSecret` in the release namespace. The names below are the defaults in `secretKeys`; override them when your Secret uses other names. `scripts/create-secret.sh` generates values for the local proof.

| Key | Used when | Format |
| --- | --- | --- |
| `database-url` | Always | PostgreSQL connection URL, including credentials and TLS options when needed |
| `postgres-password` | In-cluster PostgreSQL | Password matching the database URL |
| `nextauth-secret` | Always | Random secret string |
| `salt` | Always | Random secret string |
| `encryption-key` | Always | 64 hexadecimal characters |
| `clickhouse-password` | Always | Password string |
| `redis-auth` | Always | Redis or Valkey password string |
| `blob-account-key` | Azure Blob | Storage account key |
| `s3-access-key-id` | S3 | Access key ID |
| `s3-secret-access-key` | S3 | Secret access key |
| `init-user-password` | Always | First user's password, at least 8 characters. Read once, when the user is created, unless `init.syncUserPassword` is on; then it is applied on every install and upgrade, and must be at most 72 bytes |
| `init-project-secret-key` | Always | Initial project secret key. Must start with `sk-lf-`, or Langfuse does not start. Stored once, with `init.projectPublicKey`; see [the lesson](https://github.com/nickromney/langfuse/blob/main/docs/lessons.md#project-keys-need-their-prefixes) before you change it |
| `oidc-client-secret` | `oidc.enabled` | Client secret issued by the identity provider |

With `init.users`, each `passwordKey` is a key in a second Secret, `init.usersSecret`, which you also create. Only the hook Job reads it. Each password is at least 8 characters and at most 72 bytes.

## Values and services

`postgres.mode` and `redis.mode` select `inCluster` or `external`; `redis.engine` selects `redis` or `valkey`. `objectStorage.mode` selects `s3` or `azureBlob`; `objectStorage.inCluster.enabled` enables the S3-compatible proof store, whose pod publishes S3 only. With `objectStorage.inCluster.exposeInternalPorts` on, the master, volume, filer and S3 servers listen on every interface; the admin server stays on loopback. It changes the listen address only: the Service and the chart's network policies still open 8333 alone. Persistence can be enabled for PostgreSQL and Redis. `webTls.enabled` adds a TLS proxy and requires `webTls.secretName`. `bootstrap.enabled` adds the post-install smoke Job. `networkPolicy.flavor` selects `kubernetes`, `cilium` or `none`. Configure external hosts, CIDRs, LLM egress and allowed client namespaces to match your environment. See `values.yaml` and the schema for the complete values and pinned image list; release assets also include a complete image inventory.

| Service | TCP ports | Purpose |
| --- | --- | --- |
| langfuse-web | 3000 | UI and API |
| langfuse-worker | 3030 | Worker health |
| langfuse-web-tls | 8443 | Optional TLS proxy |
| langfuse-clickhouse | 8123, 9000 | HTTP and native queries |
| langfuse-postgres | 5432 | In-cluster PostgreSQL |
| langfuse-redis | 6379 | In-cluster Redis or Valkey |
| langfuse-object-store | 8333 | In-cluster S3-compatible storage |

## Labels and annotations

All objects have `app.kubernetes.io/name`, `instance`, `component`, `part-of`, `version`, `managed-by` and `helm.sh/chart` (the first six use the `app.kubernetes.io/` prefix). Pod templates omit version and chart labels. `commonLabels` and `commonAnnotations` apply to objects; `commonLabels`, `podLabels` and `podAnnotations` apply to pod templates. Standard labels take precedence. Changing pod labels or annotations rolls pods. Selectors remain based on name and component where used; they do not include the release instance. Consequently, install only one stack per namespace. The smoke Job has component `smoke`; its pod retains `bootstrap` for existing policy selectors.

## Networking

The Kubernetes flavour installs namespace default deny, DNS egress, unrestricted traffic between Langfuse-labelled pods, configured client ingress and port-limited external app egress. Its external IP rules cannot filter DNS names. The Cilium flavour uses default deny and explicit component, host, DNS, CIDR and FQDN rules. `none` installs no policies. With your own default deny, allow these flows in both directions as applicable:

| Source | Destination | Port/protocol |
| --- | --- | --- |
| All pods | Cluster DNS | 53 UDP and TCP |
| Clients, kubelet/host | web, or TLS proxy when enabled | 3000 TCP, or 8443 TCP |
| TLS proxy, smoke | web | 3000 TCP |
| kubelet/host | worker health | 3030 TCP |
| kubelet/host | ClickHouse health, Redis health | 8123, 6379 TCP |
| web and worker | ClickHouse | 8123 and 9000 TCP |
| web, worker and the user-password Job (`init.syncUserPassword` or `init.users`) | PostgreSQL | 5432 TCP in cluster, configured port externally |
| web and worker | Redis or Valkey | 6379 TCP in cluster, configured port externally |
| web and worker | S3 or Azure Blob | 8333 TCP in cluster, endpoint port externally (usually 443) |
| web and worker | Configured LLM hosts | `llmEgressPort` TCP |
| web | OIDC issuer, when `oidc.enabled` | the issuer URL's port externally (usually 443), or `oidc.inClusterIssuer.port` TCP |

## Single sign-on

`oidc.enabled` adds one generic OpenID Connect provider to the sign-in page. Set `oidc.issuer` and `oidc.clientId`, put the client secret in the Secret under `oidc-client-secret`, and register `<publicUrl>/api/auth/callback/custom` with the provider.

- **One issuer URL for two callers.** The browser follows it and the web pod calls its discovery, token and key endpoints. Both must reach the same URL, and nothing in front of it may demand a sign-in from the web pod.
- **Accounts come first.** Sign-up stays off, and Langfuse applies that to SSO too: a first-time user with no account is refused. Create the account, then set `oidc.allowAccountLinking` so the sign-in finds it by email.
- **Linking trusts the provider.** Langfuse does not check `email_verified`. Turn linking on only for a provider that verifies addresses or whose addresses you assign.
- **Passwords stay on** until `oidc.disablePasswordLogin`. Prove an SSO sign-in first.
- A provider that leaves `email` out of the ID token needs `oidc.fetchUserinfo`.

## Pod Security

The chart's pods meet the Kubernetes restricted Pod Security profile and do not mount service account tokens. The kind proof enforces restricted Pod Security on its application namespaces.
