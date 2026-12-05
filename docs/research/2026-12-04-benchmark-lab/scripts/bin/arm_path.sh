#!/bin/bash
# sourced: arm_path -> the PATH every arm session gets (printed on stdout).
#   shim-common (docker guard) : ${BENCH_PATH_PREFIX:-shim-norein} : caller PATH minus entries containing
#   "orca" (case-insensitive) or "labs/agents/rein". BENCH_PATH_PREFIX is set only for arm D (rein-bin).
arm_path() {
  local B=/path/to/bench
  printf '%s' "$B/shim-common:${BENCH_PATH_PREFIX:-$B/shim-norein}:"
  printf '%s' "$PATH" | tr ':' '\n' | grep -v -i -e 'orca' -e 'labs/agents/rein' | paste -sd: -
}
