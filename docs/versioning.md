# Versioning

## Version of record

The file `VERSION` is the version of record. The chart `version` in `chart/langfuse-stack/Chart.yaml` must equal it, and `make check-versions` fails if they differ. Git tags are `vX.Y.Z` and match both. A tag with a different chart version is a mistake, and the release workflow rejects it.

Do not edit `VERSION` or the chart `version` by hand. `make release` moves them together, with the changelog heading, or changes nothing. One module, `scripts/lib/version_of_record.py`, reads and writes these files for the release scripts and `make check-versions`.

Verified by: `tests/test_release.py` (`VersionOfRecordTests`, `ReleaseTests`, `VersionCheckTests`, and `DocumentationTests` for the workflow's tag check).

## How a release is cut

[RELEASING.md](../RELEASING.md) has the commands. In outline:

1. On a clean branch other than `main`, run `make release VERSION=X.Y.Z` (or `make release-dry-run VERSION=X.Y.Z` to preview). It updates `VERSION` and the chart `version`, moves the entries under `## [Unreleased]` in [CHANGELOG.md](../CHANGELOG.md) under a new `## [X.Y.Z] - date` heading, runs `make lint test check-versions` and commits.
2. Merge that branch to `main`.
3. On a clean `main`, run `make release-tag VERSION=X.Y.Z` (or `make release-tag-dry-run VERSION=X.Y.Z`). It creates the annotated tag `vX.Y.Z` after checking that `VERSION` and the chart agree. Push the tag yourself with `git push origin vX.Y.Z`.
4. The tag triggers `.github/workflows/release.yml`. It validates the version, runs the offline checks, builds the release assets with `scripts/build-release-assets.sh` (the same script as `make dist`), attests the build provenance of the archive, creates the GitHub Release with generated notes. When that succeeds, `.github/workflows/helm-index.yml` runs on `main`, rebuilds the Helm repository index at `https://nickromney.github.io/langfuse` from every published release and deploys it to GitHub Pages.

Write release notes into `## [Unreleased]` as you work, so step 1 has something to move.

## Release assets

Each GitHub Release carries these files. `make dist` builds the same set into `dist/`.

| File | Use |
|---|---|
| `langfuse-stack-X.Y.Z.tgz` | The packaged chart, covered by a build-provenance attestation. |
| `langfuse-stack-X.Y.Z.tgz.sha256` | Its SHA-256 digest. `bin/pin.sh` records it in a lock file. |
| `langfuse-stack-X.Y.Z-images.txt` | Every image in the chart's `images` block, with its digest, one per line. For preloading nodes, mirroring images and registry allow-lists. |
| `langfuse-stack-X.Y.Z-kind.yaml` | The manifests rendered with `deploy/kind/values.yaml`. An example of rendered output for deploying without Helm. |
| `langfuse-stack-X.Y.Z-values.schema.json` | The chart's values schema, for validating values outside Helm. |
| `SHA256SUMS` | Digests of the archive, the image list, the rendered manifests and the schema. |

Verified by: `tests/test_release.py` (`AssetTests`, `DocumentationTests`).

## What consumers use

[consuming.md](consuming.md) is the step-by-step guide. A consumer repository uses the chart in one of two modes.

- **Release mode.** The consumer installs chart `langfuse-stack` from the Helm repository `https://nickromney.github.io/langfuse` at an exact `version`. It does not install from a git tag or from the release archive directly, and it does not use a version range. It records the tag commit and the archive digest in a `langfuse-stack.lock` file, written with `bin/pin.sh --execute --version X.Y.Z PATH` and verified with `bin/pin.sh --check PATH`. The tag must exist in the local checkout. `--tgz FILE` verifies the digest of a downloaded archive offline, and `--online` compares the lock with the published `.sha256` file. A consumer that enforces a seven-day minimum release age applies it to this chart as it does to any other release.
- **Sibling mode.** The consumer uses a local chart directory, conventionally `../langfuse/chart/langfuse-stack` relative to the consumer's repository root, to try unreleased changes. It is selected only by an environment variable or an untracked file, never by a committed default. `bin/pin.sh --print-sibling-chart-dir` prints the chart directory and a version string that ends in `+dirty` when the checkout has local changes or is not exactly at the tag for `VERSION`, so the consumer can show that it is not running a release.

## appVersion

`appVersion` always equals the Langfuse web and worker image tag. The two images use the same tag. `make check-versions` (which runs `scripts/check-versions.sh`) fails if they disagree.

## Image pins

Every image is pinned by exact tag and sha256 digest, with no floating tags such as `:4` or `:latest` and no tag without a digest. Image pins live in four places only:

- the `images` block of `chart/langfuse-stack/values.yaml`;
- `deploy/kind/otel-collector.yaml`;
- `kind/cluster.yaml` (the kind node image);
- the `FROM` line of `apps/otel-demo/Dockerfile`.

`make check-versions` checks all four, and that `VERSION` equals the chart version. Each image must carry a dotted numeric tag (a leading `v` is allowed, as in the kind node's `v1.36.4`) and a digest. The README's component table must show every one of these pins with its tag and the first 12 hex characters of its digest; `tests/test_readme_pins.py` fails if it does not, so change the table in the same commit as a pin.

The chart enforces the same rule at render time. `helm template` fails for any entry under `images`, including images the current values do not use, unless it has a dotted numeric tag and a `@sha256:` digest. `tests/test_chart.py` covers every entry, with a tag without a digest and with a `:latest` tag with a digest.

The metrics-server Helm chart that `make up` installs is pinned by version in `scripts/common.sh`, and `make check-versions` checks that the version is set. The demo app's OpenTelemetry Python packages are pinned with `==` in `apps/otel-demo/pyproject.toml` (1.45.2), with `apps/otel-demo/uv.lock` beside it. GitHub Actions in `.github/workflows` are pinned to commit SHAs with the release in a comment.

Verified by: `tests/test_release.py` (`VersionCheckTests`), `tests/test_platform_contract.py` (every rendered image is one of the pins) and `tests/test_tooling.py` (`DocumentedPinsTests`).

## Bump rules

| Change | Chart bump |
|---|---|
| Image pin bumps with no values change | patch |
| New values, or a Langfuse minor release | minor |
| Breaking values change, or a Langfuse major release | major |

While the chart is below 1.0.0, treat the minor number as the place for breaking values changes and say so in the changelog.

Record every release in [CHANGELOG.md](../CHANGELOG.md). Release notes are written under `## [Unreleased]` and `make release` moves them under the version heading.

## Bumping Langfuse

1. Read the upstream release notes between the old and new version, looking for database migrations, removed endpoints, new environment variables and changed minimum versions.
2. Change `images.web` and `images.worker` to the same new tag and digest, and set `appVersion` in `Chart.yaml` to match.
3. Check the minimum ClickHouse, Redis, Valkey and PostgreSQL versions for the new release. ClickHouse minimums move with Langfuse majors, so a major bump may need a ClickHouse bump first.
4. Re-check the probe paths and container UIDs against the new images (see [lessons.md](lessons.md)).
5. Run `make check-versions` and `make test` (the README table must change with the pins), then `make e2e`. Run `REDIS_ENGINE=valkey make e2e` as well if you touched the queue cache.
6. Update the changelog under `## [Unreleased]`, then cut a release with `make release` as described above. That moves the chart version.

## Kubernetes

The Kubernetes version follows what AKS and EKS offer. The kind node image in `kind/cluster.yaml` is pinned by tag and digest (Kubernetes 1.36.4 on kind v0.33.0 at the last live run), and moves to the nearest published kind image when the target clusters move. The kind version and the cloud version can differ by a patch release; say so in the changelog when they do.

## Tools

Tool versions for helm, kind, kubectl, ruff, shellcheck, uv and yamllint are pinned in `mise.toml`. The metrics-server chart version is pinned in `scripts/common.sh`.

Verified by: `tests/test_tooling.py` (`DocumentedPinsTests`).

## Who decides

Renovate proposes bumps using `renovate.json`, with `pinDigests` on. One custom manager reads every `values.yaml`, `deploy/kind/otel-collector.yaml` and `kind/cluster.yaml`, matches image references whose tag starts with a digit or `v` (so it covers the kind node tag `v1.36.4`), and updates the tag together with its digest. A second custom manager reads `METRICS_SERVER_CHART_VERSION` in `scripts/common.sh` and looks it up as a Helm chart. The demo app's Dockerfile is not matched by either manager; Renovate's built-in Dockerfile manager is the expected route for it, which this repository has not confirmed. Renovate's behaviour has not been run against this repository. A proposal is not a decision. `make e2e` decides: a bump merges only when it passes. A passing run on kind does not prove a cloud target; see [aks.md](aks.md) and [eks.md](eks.md).
