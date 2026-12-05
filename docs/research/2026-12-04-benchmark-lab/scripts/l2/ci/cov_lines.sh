#!/bin/bash
# Line-level version of cov_check.sh: does each escaped test execute a line the change ADDED or MODIFIED
# (inside a function body, not only import-time module statements)? Runs in the idle l2a-t3Dpre clone.
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench; C=$SB/l2a-t3Dpre/proxima-api
cd "$C"; base=$(python3 -c "import json;print(json.load(open('$B/tasks/t3/meta.json'))['base'])")
git fetch -q "$SB/archive/t3-A-202612050530.bundle" candidate:refs/heads/a-src 2>/dev/null
git fetch -q "$SB/archive/t3-D-202612050343.bundle" candidate:refs/heads/d-src 2>/dev/null
export $(cat "$B/tasks/t3/env") $(cat "$B/l2/audit/t3-dbenv") MISE_TRUSTED_CONFIG_PATHS=$SB/l2a-t3Dpre PROXIMA_TEST_DB=proxima_test_l2ci_lines
check() { a=$1; h=$2; shift 2
  git checkout -q -f "$h"; UV_NO_PROGRESS=1 uv sync --frozen -q >/dev/null 2>&1
  git diff -U0 "$base" "$h" -- 'src/*.py' > "$B/l2/ci/lines-$a.diff"
  changed=$(git diff --name-only "$base" "$h" -- 'src/*.py' | paste -sd, -)
  for t in "$@"; do
    rm -f .coverage cov.json
    sh scripts/with_test_db.sh --light uv run coverage run --include="$changed" -m pytest -q -p no:cacheprovider "$t" > /dev/null 2>&1
    uv run coverage json -q -o cov.json --include="$changed" >/dev/null 2>&1
    python3 "$B/l2/ci/cov_lines.py" "$B/l2/ci/lines-$a.diff" cov.json "$a $t"
  done; rm -f cov.json .coverage; }
check A a-src tests/unit/core/test_datetime_query_params_are_normalised.py
check D d58ef3844ca62d4ff69e41d2b9720405f03cf407 tests/unit/commerce/test_order_status_with_linked_transfer.py tests/unit/commerce/test_order_stock_changes_refresh_storefront.py
git checkout -q -f candidate; git reset -q --hard 956d0b766; git branch -q -D a-src d-src
