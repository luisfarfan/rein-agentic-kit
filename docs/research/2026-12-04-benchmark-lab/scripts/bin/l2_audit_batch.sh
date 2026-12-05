#!/bin/bash
# l2_audit_batch.sh : 8 candidates x {sonnet, opus}. One job per clone runs its two audits back to back
# (they share the clone); the model order alternates by clone; 4 clones run in parallel.
B=/path/to/bench
job() { id=$1; first=$2; second=$3
  "$B/bin/l2_audit_run.sh" "$id" "$first" > "$B/l2/audit/$id-$first.out" 2>&1
  "$B/bin/l2_audit_run.sh" "$id" "$second" > "$B/l2/audit/$id-$second.out" 2>&1; }
export -f job; export B
printf '%s\n' "clean sonnet opus" "s1 opus sonnet" "s2 sonnet opus" "s3 opus sonnet" \
              "A sonnet opus" "B opus sonnet" "D sonnet opus" "E opus sonnet" \
  | xargs -P 4 -L 1 bash -c 'job $0 $1 $2'
echo "batch done"
