# OTLP demo

This app emits one synthetic trace containing five spans: a run, preparation, a generation with a nested synthetic operation, and an assessment. Each span carries Langfuse trace attributes; the generation includes input, output and token counts. No model is called.

The app exports OTLP over HTTP, flushes before exiting and returns a non-zero status if export fails. Its final stdout line is a JSON object containing the 32-character lowercase hexadecimal `trace_id`. Diagnostic output goes to stderr.

## Configuration

- `OTEL_EXPORTER_OTLP_ENDPOINT`: OTLP base URL, default `http://otel-collector.observability.svc:4318`. The app appends `/v1/traces`.
- `OTEL_SERVICE_NAME`: service name, default `otel-demo`.
- `POD_NAME`: optional session identifier; otherwise a random identifier is generated.

## Local use

With Python 3.12 or later and uv installed, start an OTLP/HTTP collector and run:

```sh
uv run pytest
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 uv run python -m otel_demo.main
```

Build the image from this directory with `docker build -t otel-demo:dev .`. The build installs the exact versions in `uv.lock` and fails if the lock does not match `pyproject.toml`. The Kubernetes manifests create the `demo` namespace, a one-shot Job and network policies. Load the image into the cluster before applying them. Network policy enforcement depends on the cluster's networking implementation, and DNS must be reachable in `kube-system`.

The Docker base image is pinned to an exact version tag and a digest. `make check-versions` at the repository root enforces both.
