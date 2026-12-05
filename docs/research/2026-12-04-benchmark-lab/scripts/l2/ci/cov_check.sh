#!/bin/bash
# For each escaped test: run it alone at the pre-recovery head under coverage restricted to the change's
# source files. If it executes changed lines, a coverage-based selection (testmon) would have selected it.
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench; C=$SB/l2ci-t3/proxima-api
cd "$C"; base=$(python3 -c "import json;print(json.load(open('$B/tasks/t3/meta.json'))['base'])")
export $(cat "$B/tasks/t3/env") MISE_TRUSTED_CONFIG_PATHS=$SB/l2ci-t3 PROXIMA_TEST_DB=proxima_test_l2ci_cov
check() { a=$1; h=$2; shift 2
  git checkout -q -f "$h"; UV_NO_PROGRESS=1 uv sync --frozen -q >/dev/null 2>&1
  changed=$(git diff --name-only "$base" "$h" -- 'src/*.py' | paste -sd, -)
  for t in "$@"; do
    rm -f .coverage
    sh scripts/with_test_db.sh --light uv run coverage run --include="$changed" -m pytest -q -p no:cacheprovider "$t" > "$B/l2/ci/cov-$a-$(basename "$t").log" 2>&1
    res=$(grep -E "[0-9]+ (passed|failed)" "$B/l2/ci/cov-$a-$(basename "$t").log" | tail -1)
    files=$(uv run coverage report --include="$changed" 2>/dev/null | awk 'NR>2 && $1!="TOTAL" && $1!~/^-/ && ($2-$3)>0 {print $1}' | paste -sd' ' -)
    echo "$a $t -> [$res] changed src files executed: ${files:-none}"
  done; }
check A 2fd73c8374dd0243f9bf6b703bca3a797a672305 tests/unit/core/test_datetime_query_params_are_normalised.py
check D d58ef3844ca62d4ff69e41d2b9720405f03cf407 tests/unit/commerce/test_order_status_with_linked_transfer.py tests/unit/commerce/test_order_stock_changes_refresh_storefront.py
