#!/usr/bin/env python3
"""Pivot tables for the report, from out/e3_per_defect.csv and out/e3_per_run.csv."""
import csv, collections, json, os
E = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rows = list(csv.DictReader(open(E + '/out/e3_per_defect.csv')))
tl = [r for r in rows if r['level'] == 'task_gate']
ws = [r for r in tl if r['cls'] in ('WS_escape', 'WS_caught_by_verification')]
def tab(title, counter):
    print('\n' + title)
    for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        print('  %-70s %d' % (k, v))
tab('red task gates by repo x class', collections.Counter((r['repo'].replace('proxima-', ''), r['cls']) for r in tl))
tab('whole-suite reds: repo x N catch point', collections.Counter((r['repo'].replace('proxima-', ''), r['N']) for r in ws))
tab('whole-suite reds: month x N', collections.Counter((r['month'], r['N']) for r in ws))
tab('whole-suite reds: requirements.py FP x N', collections.Counter((r['req_py_false_positive'], r['N']) for r in ws))
tab('N_why among known', collections.Counter(r['N_why'][:90] for r in ws if r['N'] in ('task_gate', 'certification') and r['cls'] == 'WS_escape'))
# hindsight best case: every repo-wide-scan test is in alwaysRun AND every unknown gate is assumed caught
rem = [r for r in ws if r['cls'] == 'WS_escape' and r['failure_class'] and r['failure_class'] != 'repo_wide_scan_or_contract_spec']
tab('hindsight+unknown-all-caught: residual gates by class', collections.Counter(r['failure_class'] for r in rem))
print('residual (run,repo) pairs', len({(r['run_id'], r['repo']) for r in rem}), 'gates', len(rem))
print('residual excl flake+inherited: gates', sum(1 for r in rem if r['failure_class'] == 'collateral_domain_test'))
# C-certification reds by repo
rr = [r for r in rows if r['level'] == 'repo_gate']
tab('C certification reds by repo', collections.Counter(r['repo'] for r in rr))
