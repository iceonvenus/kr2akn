#!/usr/bin/env bash
# Fetch and parse the initial 10-law corpus.
#
# Usage:
#   export LAWGO_OC='...'
#   ./scripts/fetch_major_laws.sh [data-dir]
#
# Raw data is written outside the repository by default (../data).
set -euo pipefail

: "${LAWGO_OC:?set LAWGO_OC to the law.go.kr OC key}"

DATA_DIR="${1:-${KR2AKN_DATA_DIR:-../data}}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

kr2akn pipeline \
  --ids-file "$ROOT/fixtures/major_laws.txt" \
  --data-dir "$DATA_DIR" \
  --out-dir "$DATA_DIR/normalized" \
  --oc "$LAWGO_OC"

kr2akn merge --data-dir "$DATA_DIR" --out-dir "$DATA_DIR/normalized"
