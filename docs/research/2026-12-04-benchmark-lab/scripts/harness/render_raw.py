#!/usr/bin/env python3
"""render_raw.py > RAW-METRICS.md : every measured run, from l2/aggregate.json (harness/aggregate.py)."""
import json,sys
rows=json.load(open(sys.argv[1]))
def f(x):
    if x is None: return '–'
    if isinstance(x,float): return ('%.0f' % x) if x>=10 else ('%.2f' % x)
    if isinstance(x,bool): return 'yes' if x else 'no'
    return str(x)
def k(n): return '–' if not n else ('%.1fk' % (n/1000) if n<1e6 else '%.1fM' % (n/1e6))
print('# Raw metrics\n')
print('Every measured run, as computed by `harness/aggregate.py`, from the run\'s own files: stream logs and transcripts, certification JSONs, the engine job table and load samples. Times are seconds of wall clock on the owner\'s M5 Mac. Tokens are summed over the orchestrator and all its subagents. Runs marked invalid are kept but excluded from every comparison.\n')
print('## Time\n')
print('| run | valid | time to certified | arm | cert 1 | CI retry | recovery | cert 2 | idle in arm | active time to certified |')
print('|---|---|---|---|---|---|---|---|---|---|')
for r in rows:
    act=(r['ttc_s'] or 0)-(r['idle_s'] or 0) if r.get('ttc_s') else None
    print(f"| {r['run']} | {f(r['valid'])} | {f(r['ttc_s'])} | {f(r.get('arm_s'))} | {f(r.get('cert1_s'))} | {f(r.get('cert1b_s'))} | {f(r.get('recovery_s'))} | {f(r.get('cert2_s'))} | {f(r['idle_s'])} | {f(act)} |")
print('\n## Outcome\n')
print('| run | first certification passed | recovery round | final discriminating tests | final hidden tests | final CI | contamination audit | off protocol |')
print('|---|---|---|---|---|---|---|---|')
for r in rows:
    print(f"| {r['run']} | {f(r['cert1_ok'])} | {f(r['recovery'])} | {r['final_disc']} | {r['final_hidden']} | {f(r['final_ci_ok'])} | {f(r['contamination'])} | {f(r['off_protocol'])} |")
print('\n## Tokens and agents\n')
print('| run | API-equivalent cost (USD) | Opus output | Opus cache read | Opus cache write | Sonnet output | Sonnet cache read | Sonnet cache write | subagent dispatches | SendMessage continuations |')
print('|---|---|---|---|---|---|---|---|---|---|')
for r in rows:
    print(f"| {r['run']} | {('%.2f' % r['cost_usd']) if r.get('cost_usd') is not None else '–'} | {k(r['opus_out'])} | {k(r['opus_cache_read'])} | {k(r['opus_cache_create'])} | {k(r['sonnet_out'])} | {k(r['sonnet_cache_read'])} | {k(r['sonnet_cache_create'])} | {f(r['dispatches'])} | {f(r['send_message'])} |")
print('\n## Host contention\n')
print('| run | load median | load max | foreign engine jobs | window with ≥1 foreign job | avg foreign workers | own engine queue (s) | certification suite (s) | machine index |')
print('|---|---|---|---|---|---|---|---|---|')
for r in rows:
    l1=lambda x: '–' if x is None else '%.1f' % x
    print(f"| {r['run']} | {l1(r['load_med'])} | {l1(r['load_max'])} | {f(r.get('foreign_jobs'))} | {f(r.get('foreign_covered'))} | {f(r.get('foreign_avg_workers'))} | {f(r.get('engine_queue_s'))} | {f(r.get('cert_ci_s'))} | {f(r.get('machine_index'))} |")
