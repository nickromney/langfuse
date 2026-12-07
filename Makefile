.PHONY: help up install demo verify down e2e lint test check-versions
help:
	@printf '%s\n' \
	  'up             Create the kind cluster' \
	  'install        Install the chart and collector' \
	  'demo           Run the demo application' \
	  'verify         Verify the running stack' \
	  'down           Delete the kind cluster' \
	  'e2e            Run the full live proof' \
	  'lint           Run shell, YAML, and Helm lint' \
	  'test           Run offline chart tests' \
	  'check-versions Check pinned image versions' \
	  'help           Show this help'
up demo verify down:
	@./scripts/$@.sh
install:
	@./scripts/create-secret.sh
	@./scripts/install.sh
e2e: up install demo verify
lint:
	@shellcheck scripts/*.sh bin/*.sh
	@yamllint -c .yamllint.yaml deploy kind .github
	@helm lint chart/langfuse-stack -f deploy/kind/values.yaml
test:
	@python3 -m unittest discover -s tests -v
check-versions:
	@./scripts/check-versions.sh

.PHONY: release release-dry-run release-tag release-tag-dry-run
release:
	@./scripts/release.sh --execute "$(VERSION)"
release-dry-run:
	@./scripts/release.sh --dry-run "$(VERSION)"
release-tag:
	@./scripts/release_tag.sh --execute "$(VERSION)"
release-tag-dry-run:
	@./scripts/release_tag.sh --dry-run "$(VERSION)"

.PHONY: dist
dist:
	@./scripts/build-release-assets.sh "$(if $(VERSION),$(VERSION),$(shell cat VERSION))" dist
