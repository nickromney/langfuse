# Releasing

On a clean checkout, prepare and merge a release:

```sh
git checkout -b chore/release-X.Y.Z
make release VERSION=X.Y.Z
# Open a PR and merge it, then update your main checkout.
git checkout main
make release-tag VERSION=X.Y.Z
git push origin vX.Y.Z
```

The release workflow validates the version, runs offline checks, packages and
attests the chart, and publishes these assets with generated release notes:
the chart archive (`langfuse-stack-X.Y.Z.tgz`) and its `.tgz.sha256`, the image
list with digests (`-images.txt`), the manifests rendered with the kind overlay
(`-kind.yaml`), the values schema (`-values.schema.json`) and `SHA256SUMS`.
`make dist` builds the same files locally (verified by `tests/test_release.py`, `AssetTests`). A second workflow, `.github/workflows/helm-index.yml`, runs on `main` once the release workflow succeeds. It rebuilds the Helm repository index from every published release, checking each archive against its checksum, and deploys it to https://nickromney.github.io/langfuse. It runs from `main` because the `github-pages` environment only accepts deployments from the default branch. It can also be started by hand.

Consumers in release mode use that Helm repository, chart `langfuse-stack` and
an exact `version`. Record the tag commit and archive digest in a
`langfuse-stack.lock` using `bin/pin.sh --execute --version X.Y.Z PATH`, and
check it with `bin/pin.sh --check PATH`. The tag must exist in the local checkout.
Use `--tgz FILE` for offline digest verification or `--online` to check the
published checksum. Verified by: `tests/test_release.py` (`PinTests`).

Consumers may instead select a local chart directory in sibling mode, commonly
`../langfuse/chart/langfuse-stack` relative to the consumer repository root.
Select this mode only through an environment variable or an untracked file,
never a committed default. Surface the version string from
`bin/pin.sh --print-sibling-chart-dir` so local changes are visible.
Consumers enforcing a seven-day minimum release age should apply it to this
chart just as they do to other releases.
