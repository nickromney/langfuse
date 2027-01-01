# Running on EKS (UNTESTED)

**Nothing on this page has been run.** It is a plan. `deploy/eks/values.yaml` renders as an example and has never been installed on EKS. Where a point needs confirming, it is listed under open questions rather than asserted.

## Plan

### Object storage: S3

Set `objectStorage.mode: s3` and leave `objectStorage.s3.endpoint` empty, so the S3 client uses AWS's own endpoints. Set `objectStorage.s3.region` and `bucket`. `deploy/eks/values.yaml` sets `forcePathStyle: false` for AWS S3; the chart's default is `true`, which suits the in-cluster store. Create the bucket first, as Langfuse does not create it for you.

S3 mode reads its credentials from two keys in the Secret, `s3-access-key-id` and `s3-secret-access-key`; set both. Support for an IAM role through IRSA or EKS Pod Identity is planned. [Langfuse's storage page](https://langfuse.com/self-hosting/deployment/infrastructure/blobstorage) describes the role.

Make the keys for an IAM user that has this one policy and nothing else. It is what Langfuse documents:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::BUCKET" },
    { "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": "arn:aws:s3:::BUCKET/*" }
  ]
}
```

Add `s3:DeleteObject` on `BUCKET/*` only if you use Langfuse's data retention. A bucket encrypted with your own KMS key also needs rights on that key. Nothing in the chart creates a bucket or changes its settings, so it needs no rights for that.

### Storage class: gp3

`deploy/eks/values.yaml` sets `gp3` for ClickHouse, in-cluster PostgreSQL and in-cluster Redis. `gp3` is not necessarily a default StorageClass on a new cluster. Install the EBS CSI driver add-on, give it permission to manage volumes, and create a `gp3` StorageClass. Each claim is a billed volume.

### Network policy: `kubernetes` flavour

The example uses `networkPolicy.flavor: kubernetes`. The Amazon VPC CNI only enforces NetworkPolicy when its network policy feature is enabled; otherwise the objects are accepted and do nothing. Enable it on the VPC CNI add-on, and check enforcement with a test pod before trusting it. If you run Cilium instead, use the `cilium` flavour. Plain `NetworkPolicy` cannot allow egress by hostname. The rendered `kubernetes` policy does not try: when a dependency is external, or object storage is not the in-cluster store, it allows TCP 443 to any address for every pod labelled `app.kubernetes.io/name: langfuse`, plus `postgres.port` and `redis.port` to any address when those are external. It does not read `objectStorage.s3.endpoint`, so an S3-compatible endpoint on a port other than 443 is not opened. Tighten this with your own policy if you need address ranges.

### External PostgreSQL: RDS

Set `postgres.mode: external`, `postgres.host` to the RDS endpoint, and the full connection string in `database-url` with `sslmode=require`. Use PostgreSQL major 16 to match the in-cluster image. The `kubernetes` flavour ignores `network.externalPostgresCidrs` and allows `postgres.port` to any address. Only the `cilium` flavour reads that list, and it fails the render without it in external mode.

### External Redis: ElastiCache

Set `redis.mode: external`, `redis.host`, the port (6379 unless changed) and `redis.tls` to match the replication group's in-transit encryption. The chart's default `redis.port` is 6379, which matches ElastiCache. The eviction policy must be `noeviction`: ElastiCache defaults to `volatile-lru`, so set it in a parameter group. Use cluster mode disabled so that Langfuse sees a single endpoint. Valkey on ElastiCache is an option; Langfuse v4 needs Valkey 8.0 or later.

### Ingress

Left to the platform. An AWS Load Balancer Controller ALB or any other ingress is outside this chart. When you add a route, set `publicUrl` to the one canonical public URL (see [lessons.md](lessons.md)). To admit a gateway, see `webTls` and `network.webIngressFromCIDRs`.

### Nodes

The same sizing arithmetic applies as on any cluster: about 2.5 GiB for the Langfuse components, and about 3.7 GiB for the whole kind node, in the measurements in the README. Both are from kind, not EKS.

## Open questions

- Langfuse documents an IAM role for S3. How should the chart leave out the Secret keys, and does a role through IRSA or Pod Identity then work on EKS?
- Which S3 settings does AWS S3 need beyond endpoint, region, bucket and path style (for example, server-side encryption)?
- Is the open-to-any-address `kubernetes` egress acceptable for RDS and ElastiCache, or do you need your own address-range policy?
- Does TLS handling work unchanged against ElastiCache?
- Which Kubernetes version does EKS offer relative to the 1.36 line used on kind, and does the kind overlay's behaviour carry over?
- Does the PostgreSQL-only restart problem appear with RDS failover?
