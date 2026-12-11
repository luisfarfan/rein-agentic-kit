#!/bin/sh
# E1: 3 rounds; each round runs one session per arm concurrently, so arms share conditions.
out="$1"
for r in 1 2 3; do
  for arm in native current mes; do
    python3 "$(dirname "$0")/run_audit.py" "$arm" "r$r" "$out" > "$out.$arm.r$r.log" 2>&1 &
  done
  wait
done
