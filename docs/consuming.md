# Consuming the chart

A guide for wiring `langfuse-stack` into another repository. [versioning.md](versioning.md) has the version policy and the list of release assets.

## Release mode

Install the chart from the Helm repository at an exact version. Never use a range.

```bash
helm repo add langfuse-stack https://nickromney.github.io/langfuse
helm install langfuse langfuse-stack/langfuse-stack --version 0.2.0 \
  --namespace langfuse -f my-values.yaml
```

Record the release in a `langfuse-stack.lock` file, so that a later change to the tag or the archive shows up as drift. With this repository checked out and the release tag present locally:

```bash
bin/pin.sh --execute --version 0.2.0 path/to/langfuse-stack.lock
bin/pin.sh --check path/to/langfuse-stack.lock
```

`--execute` downloads the published `.sha256` file. Add `--sha256 HEX` or `--tgz FILE` to supply the digest yourself. For `--check`, `--tgz FILE` verifies a downloaded archive offline, and `--online` compares the lock with the published digest. `--dry-run` (the default) prints the plan and writes nothing. The lock has six lines, with a fake example here:

```text
chart langfuse-stack
version 0.2.0
origin github.com/nickromney/langfuse
ref v0.2.0
commit 0123456789abcdef0123456789abcdef01234567
sha256 langfuse-stack-0.2.0.tgz 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
```

## Sibling mode

To try unreleased changes, point at a local chart directory. Conventionally that is `../langfuse/chart/langfuse-stack`, when both repositories are checked out under the same parent directory.

Select it only through an environment variable or an untracked file, so that the choice cannot be committed. Do not make it a default in a tracked file.

```bash
bin/pin.sh --print-sibling-chart-dir
```

The first line is the chart directory. The second is a version string. It ends in `+dirty` when the checkout has local changes or is not exactly at the tag for `VERSION`. Show it wherever your tooling reports what is deployed, so a non-release chart is visible.

## What you must provide

- The namespace. The chart does not create it. If you enforce Pod Security, `restricted` works: every pod the chart renders meets it.
- The Secret `langfuse-runtime` (or the name you set in `existingSecret`) in that namespace. The chart creates no Secret. The keys, formats and the conditions that need each one are in the table in the [chart README](../chart/langfuse-stack/README.md#secret-contract). [`scripts/create-secret.sh`](../scripts/create-secret.sh) shows one way to generate the values.

## What you must decide

| Decision | Values | Notes |
|---|---|---|
| Object storage | `objectStorage.mode`: `s3` or `azureBlob`; `objectStorage.inCluster.enabled` | The in-cluster SeaweedFS store keeps data on an `emptyDir`. Use it for proofs only. Create an external bucket or container before installing. |
| PostgreSQL and Redis | `postgres.mode`, `redis.mode`: `inCluster` or `external`; `redis.engine`: `redis` or `valkey` | In-cluster PostgreSQL and Redis are single pods. Turn on persistence or use external services for anything you want to keep. |
| Network policy | `networkPolicy.flavor`: `kubernetes`, `cilium` or `none` | With `none`, allow the flows listed in the chart README yourself, in both directions. |
| Labels | `commonLabels`, `commonAnnotations`, `podLabels`, `podAnnotations` | Changing pod labels or annotations rolls the pods. Install one stack per namespace. |

The [README](../README.md#chart-switches) lists every switch. `values.schema.json` rejects bad values at install and render time.

## Without Helm at deploy time

If your deployment tool applies plain manifests, render the chart in your own pipeline with `helm template` at the pinned version, and commit or apply the output. The release asset `langfuse-stack-X.Y.Z-kind.yaml` is an example of that output (rendered with the kind overlay), useful for seeing what the chart creates. It is not a configuration for your cluster.

`langfuse-stack-X.Y.Z-images.txt` lists every image with its digest. Use it to preload nodes, to mirror images into a private registry and to build a registry allow-list. `langfuse-stack-X.Y.Z-values.schema.json` lets you validate your values without Helm. Check all the assets against `SHA256SUMS`.
