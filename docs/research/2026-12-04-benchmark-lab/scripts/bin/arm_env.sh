#!/bin/bash
# sourced: arm_env <run> <arm> <task>  -> sets MODEL, EXTRA (array), SB, R, BENCH_ENV; exports/unsets BENCH_PATH_PREFIX.
# BENCH_PATH_PREFIX (rein-bin) exists only for arm D; every other arm gets the shim-norein `rein`.
arm_env() {
  local run=$1 arm=$2 task=$3 B=/path/to/bench
  SB=$HOME/Developer/sandbox/bench; R=$SB/$run
  MODEL=opus; [ "$arm" = E ] && MODEL=sonnet
  EXTRA=()
  unset BENCH_PATH_PREFIX
  if [ "$arm" = D ]; then
    EXTRA+=(--plugin-dir "$B/rein-2.5.2/plugins/rein")
    export BENCH_PATH_PREFIX="$B/rein-bin"
  fi
  local db; db=proxima_test_bench_$(echo "$run" | tr -c 'a-zA-Z0-9\n' '_' | tr 'A-Z' 'a-z')
  export BENCH_ENV="MISE_TRUSTED_CONFIG_PATHS=$R PROXIMA_TESTMON_SEED_DIR=$R/.testmon-seeds PROXIMA_TEST_DB=$db $(cat "$B/tasks/$task/env" 2>/dev/null)"
}
