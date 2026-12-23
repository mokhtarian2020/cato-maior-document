#!/usr/bin/env bash
# Run the test suite in the service image with no network and read-only sources.
set -euo pipefail
D="$(cd "$(dirname "$0")/.." && pwd)"
docker run --rm --network none -e OLLAMA_HOST=http://127.0.0.1:9 \
  -v "$D/src:/app/src:ro" -v "$D/tests:/app/tests:ro" -v "$D/pyproject.toml:/app/pyproject.toml:ro" \
  --entrypoint python cmdoc:dev -m pytest -q -p no:cacheprovider -W ignore::FutureWarning -rfs "$@"
