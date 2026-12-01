#!/usr/bin/env bash
# All local quality gates, the same as CI. Run before every commit: bash scripts/check.sh
set -uo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-.venv/bin/python}
rc=0
step() { local name=$1; shift; if out=$("$@" 2>&1); then echo "ok    $name"; else echo "FAIL  $name"; echo "$out" | tail -25; rc=1; fi; }
step "ruff check"        "$PY" -m ruff check src tests_py
step "ruff format"       "$PY" -m ruff format --check src tests_py
step "mypy --strict"     "$PY" -m mypy
step "import-linter"     "$(dirname "$PY")/lint-imports"
step "pytest"            "$PY" -m pytest tests_py
step "bash tests"        bash tests/run.sh
exit $rc
