#!/usr/bin/env bash
# Check for everything the other scripts need. Changes nothing.
# Does not source common.sh, so that it also runs on a machine with no tools.
set -euo pipefail

REQUIRED='curl docker helm kind kubectl openssl python3'
LINT='shellcheck yamllint'
TEST='git node ruby'
DEMO_TEST='uv'
MEMORY_GB=6
missing=()

# Stop a mise shim installing the tool it is asked about.
export MISE_AUTO_INSTALL=0 MISE_EXEC_AUTO_INSTALL=0 MISE_NOT_FOUND_AUTO_INSTALL=0

usage() {
  printf '%s\n' \
    "Usage: ${0##*/} [-h|--help]" \
    '' \
    'Check that the tools this repository needs are installed and that Docker is' \
    'running. Changes nothing. Exits 1 if anything required is missing.' \
    '' \
    "Required: $REQUIRED" \
    "Optional: $LINT (for make lint)" \
    "          $TEST (for make test)" \
    "          $DEMO_TEST (for the demo app's own tests)"
}

# Run the tool rather than look for it: a mise or asdf shim can be on PATH with
# no version behind it.
works() {
  case "$1" in
    helm | kind | openssl) "$1" version ;;
    kubectl) kubectl version --client ;;
    *) "$1" --version ;;
  esac >/dev/null 2>&1
}

have() { command -v "$1" >/dev/null 2>&1; }

hint() {
  local package=$1
  case "$1" in
    docker) echo 'https://docs.docker.com/get-started/get-docker/'; return ;;
    helm | kind | kubectl | shellcheck | yamllint) # pinned in mise.toml
      if have mise; then echo 'mise install'; else echo 'install mise (https://mise.jdx.dev), then run mise install'; fi
      return
      ;;
    python3) package=python ;;
  esac
  if have brew; then
    echo "brew install $package"
  else
    echo "install $1 with your system's package manager"
  fi
}

fail() { # NAME REASON HINT
  echo "FAIL $1 ($2)"
  missing+=("$1: $3")
}

check_required() {
  local tool
  echo 'Required:'
  for tool in $REQUIRED; do
    if works "$tool"; then echo "OK   $tool"; else fail "$tool" 'missing or not working' "$(hint "$tool")"; fi
  done
}

check_docker() {
  local bytes
  if ! works docker; then return; fi
  # Without buildx, docker build falls back to its deprecated builder.
  if docker buildx version >/dev/null 2>&1; then
    echo 'OK   docker buildx'
  else
    echo 'WARN docker buildx (missing): https://github.com/docker/buildx#installing'
  fi
  if ! bytes=$(docker info --format '{{.MemTotal}}' 2>/dev/null) || [[ ! "$bytes" =~ ^[1-9][0-9]*$ ]]; then
    fail 'docker daemon' 'not running' 'start Docker'
    return
  fi
  echo 'OK   docker daemon'
  if ((bytes < MEMORY_GB * 1000000000)); then
    echo "WARN docker memory (less than $MEMORY_GB GB; the cluster alone uses about 4 GB)"
  fi
}

check_optional() { # PURPOSE TOOL...
  local tool
  printf '\nOptional, for %s:\n' "$1"
  shift
  for tool in "$@"; do
    if works "$tool"; then echo "OK   $tool"; else echo "WARN $tool (missing or not working): $(hint "$tool")"; fi
  done
}

case "${1:-}" in
  '') ;;
  -h | --help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

# mise picks versions by directory.
if [[ "$0" == */* ]]; then cd "${0%/*}/.."; else cd ..; fi

check_required
check_docker
# shellcheck disable=SC2086
{
  check_optional 'make lint' $LINT
  check_optional 'make test' $TEST
  check_optional "the demo app's own tests" $DEMO_TEST
}
echo
if ((${#missing[@]} > 0)); then
  echo 'To fix:'
  printf '  %s\n' "${missing[@]}"
  exit 1
fi
echo 'Ready for make e2e'
