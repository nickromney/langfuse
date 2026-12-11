.DEFAULT_GOAL := help
# Goals given together run in order, even under make -j.
.NOTPARALLEL:

# Every YAML file that is not a Helm template.
YAML := .github .yamllint.yaml apps/otel-demo/k8s chart/langfuse-stack/Chart.yaml chart/langfuse-stack/values.yaml deploy kind lefthook.yml

# `make help` is generated from the ## comments.
.PHONY: check-versions demo diagrams dist down e2e help hooks install lint mutation mutation-execute prereqs release release-dry-run release-tag release-tag-dry-run test up verify

check-versions: ## Check the pinned versions
	@./scripts/check-versions.sh

demo: ## Build, load and run the demo app
	@./scripts/demo.sh

diagrams: ## Draw the README diagram (needs D2)
	@set -e; for theme in light dark; do \
	  d2 --layout elk --pad 10 diagrams/$$theme.d2 diagrams/$$theme.svg; \
	done

dist: ## Build the release files into dist/
	@./scripts/build-release-assets.sh "$(if $(VERSION),$(VERSION),$(shell cat VERSION))" dist

down: ## Delete the cluster
	@./scripts/down.sh

e2e: prereqs up install demo verify ## Run prereqs, up, install, demo and verify

help: ## Show this help
	@echo 'Run Langfuse on Kubernetes, and prove it on a local kind cluster.'
	@echo
	@echo 'New here? Run make prereqs, then make e2e.'
	@echo
	@echo 'Targets:'
	@grep -hE '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | \
	  awk -F ':.*## ' '{ printf "  make %-19s  %s\n", $$1, $$2 }' | LC_ALL=C sort

hooks: ## Install the pre-commit and pre-push hooks (needs lefthook)
	@lefthook install

install: ## Create the Secrets, then install or update the stack
	@./scripts/create-secret.sh
	@./scripts/install.sh

lint: ## Lint the scripts, Python, YAML and chart (needs ruff, shellcheck and yamllint)
	@shellcheck -x scripts/*.sh bin/*.sh
	@ruff check --quiet .
	@yamllint -c .yamllint.yaml $(YAML)
	@helm lint chart/langfuse-stack -f deploy/kind/values.yaml

mutation: ## Plan the mutation tests of the scripts; runs nothing
	@./scripts/mutation-test.py $(MUTATION_ARGS)

mutation-execute: ## Run the mutation tests; fails if a mutant survives
	@./scripts/mutation-test.py --execute $(MUTATION_ARGS)

prereqs: ## Check that the tools you need are installed
	@./scripts/prereqs.sh

release: ## Prepare and commit a release on a branch (needs VERSION=X.Y.Z)
	@./scripts/release.sh --execute "$(VERSION)"

release-dry-run: ## Preview make release (needs VERSION=X.Y.Z)
	@./scripts/release.sh --dry-run "$(VERSION)"

release-tag: ## Tag a release on main (needs VERSION=X.Y.Z)
	@./scripts/release_tag.sh --execute "$(VERSION)"

release-tag-dry-run: ## Preview make release-tag (needs VERSION=X.Y.Z)
	@./scripts/release_tag.sh --dry-run "$(VERSION)"

test: ## Run the offline tests (needs no cluster)
	@python3 tests/parallel.py
	@cd apps/otel-demo && uv run --frozen pytest -q

up: ## Create the cluster
	@./scripts/up.sh

verify: ## Check the running stack
	@./scripts/verify.sh

.DEFAULT:
	@echo "Unknown target '$@'. Run 'make help' to list them." >&2; exit 2
