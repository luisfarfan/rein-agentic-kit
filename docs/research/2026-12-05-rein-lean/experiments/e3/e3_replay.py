#!/usr/bin/env python3
"""E3 replay (no tokens): the 91 X2 runs under the current verification policy (C) and the proposed one (N).

Read-only on the X2 inputs copied to ../data. Reuses the X2 loader/classifier (scripts/x2lib, unchanged except
for the data path) so every C number reproduces X2. Everything declared as ASSUMPTION is a parameter in
N_CONFIG below; nothing is imputed for the failing tests that the logs do not record (they count AGAINST N).

Outputs (../out): e3_per_defect.csv, e3_per_run.csv, e3_summary.json
"""
import sys, os, re, json, csv, io, contextlib, collections, subprocess

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
E = os.path.dirname(HERE)
OUT = E + '/out'
sys.path.insert(0, HERE + '/x2lib')
with contextlib.redirect_stdout(io.StringIO()):
    import x2_final as XF          # noqa: re-runs the X2 pipeline from the copied raw data
RUNS, reds, esc, state = XF.RUNS, XF.reds, XF.esc, XF.state
slot_parts, is_whole, whole_s, tg = XF.slot_parts, XF.is_whole, XF.whole_s, XF.tg
fix_med, plan_med = XF.fix_med, XF.plan_med

# --------------------------------------------------------------------------------------------------
# N: the policy a project would DECLARE (ROUND-2 G.2). Derived from the repos' own test layout at HEAD.
# --------------------------------------------------------------------------------------------------
API_HEAD = E + '/repos/api-head'
ADMIN_HEAD = E + '/repos/admin-head'

N_CONFIG = {
    'taskTest': 'affected',   # task gate: affected tests (when the selector works) + the task's own Verification
    # proxima-api (pytest). alwaysRun = the repo's own `architecture` tier (pytest.mark.architecture, introduced by
    # the project on 2026-11-29, independent of REIN). Measured cost (this machine, load 9-17): see N_COST.
    'proxima-api': {
        'alwaysRun': ["uv run pytest -m architecture --noconftest -q -p no:cacheprovider <files carrying the marker>"],
        'areas': {"src/modules/<m>/infrastructure/persistence/**": ["pytest tests/integration/<m>"]},
        'note': 'one areas entry per module m that has tests/integration/<m>; only persistence changes trigger it (plan step 1c)',
    },
    # proxima-admin (Angular/vitest). alwaysRun = `pnpm run test:architecture` (the 38-40 static guards the project
    # itself split out of `ng test` on 2026-11-28, commit cfb3f50d5). No areas (no integration tier below Playwright e2e).
    'proxima-admin': {'alwaysRun': ['pnpm run test:architecture'], 'areas': {}},
    # intelligence-v2, builder-v2, app, pos, storefront-v2, engineering: nothing declared (no tier of their own was found).
}
# seconds added to EVERY executed task gate by alwaysRun (wall, includes process start). ASSUMPTION flagged in the report.
N_COST = {
    'primary': {'proxima-api': 80.0, 'proxima-admin': 31.0},      # measured: api architecture tier 80 s (1 run, load>=9), admin 31 s (3 runs)
    'narrow':  {'proxima-api': 17.0, 'proxima-admin': 31.0},      # api: one pytest process with a short invariant list (A's test: 17-21 s wall, 0.3 s of tests)
}

# ---- repo-declared invariant tiers at HEAD (what the project itself calls static guards) ------------------
def api_arch_files():
    out = subprocess.run(['grep', '-rlE', '--include=test_*.py', r'pytest\.mark\.architecture', 'tests/unit'],
                         cwd=API_HEAD, capture_output=True, text=True).stdout.split()
    return set(out)


API_ARCH = api_arch_files()
ADMIN_CHECKS = {f for f in os.listdir(ADMIN_HEAD + '/checks') if f.endswith('.spec.ts')}
# integration seconds per tests/integration/<module> (lab base junit, serial) -> cost of an areas match
INTEG_S = json.load(open(OUT + '/api_integration_dir_seconds.json'))


def parse_name(repo, name):
    """-> (file, kind) of a recorded failing-test name."""
    if repo == 'proxima-api' or repo == 'proxima-intelligence-v2':
        return name.split('::')[0], 'py'
    m = re.match(r'proxima-\w+\s+(\S+\.spec\.ts)', name)
    return (m.group(1) if m else name.split(' > ')[0]), 'ts'


def n_catches_name(repo, task_touched, name):
    """Would N's task gate (alwaysRun + areas) run this failing test?  -> (bool, reason)"""
    f, kind = parse_name(repo, name)
    if repo == 'proxima-api':
        if f in API_ARCH:
            return True, 'alwaysRun(api architecture tier)'
        m = re.match(r'tests/integration/([^/]+)/', f)
        if m and any(t.startswith('src/modules/%s/infrastructure/persistence/' % m.group(1)) for t in task_touched):
            return True, 'areas(persistence -> integration/%s)' % m.group(1)
        if not os.path.exists(os.path.join(API_HEAD, f)):
            return False, 'not in alwaysRun/areas (file absent at HEAD)'
        return False, 'not in alwaysRun/areas'
    if repo == 'proxima-admin':
        if os.path.basename(f) in ADMIN_CHECKS:
            return True, 'alwaysRun(admin test:architecture)'
        return False, 'not in alwaysRun/areas'
    return False, 'repo declares nothing'


def touched_of(run_id, task):
    t = (state[run_id]['tasks'] or {}).get(task) or {}
    return t.get('touched') or []


# --------------------------------------------------------------------------------------------------
# 1. per-defect ledger: the 96 red task gates (+ the 23 red repo gates = C's certification catches)
# --------------------------------------------------------------------------------------------------
ledger = []
for x in reds:
    rec = dict(level='task_gate', run=x['run'], run_id=x['run_id'], month=x['month'], repo=x['repo'], task=x['task'],
               at=x['at'], cls=x['cls'], mode=x['mode'], reason=x['reason'] or '',
               req_py_false_positive=bool('requirements.py changed' in (x['reason'] or '')),
               failure_class=x.get('failure_class') or '', names_known=len(x.get('failing_names') or []),
               next_attempt=x['next_attempt'])
    cls = x['cls']
    if cls in ('lint_typecheck_red', 'targeted_test_red', 'other_slot_red', 'red_no_failed_slot'):
        rec.update(C_obs='task_gate', C_252='task_gate', N='task_gate', N_why='same checks run at the task gate')
    elif cls == 'WS_caught_by_verification':
        rec.update(C_obs='task_gate', C_252='task_gate', N='task_gate', N_why="the task's own Verification (taskTest: affected) was red in the same attempt")
    elif cls == 'WS_escape':
        names = x.get('failing_names') or []
        touched = touched_of(x['run_id'], x['task'])
        if names:
            res = [n_catches_name(x['repo'], touched, n) for n in names]
            caught_all = all(r[0] for r in res)
            caught_any = any(r[0] for r in res)
            rec['names_caught_any'] = caught_any
            if caught_all:
                N, why = 'task_gate', '; '.join(sorted({r[1] for r in res}))
            else:
                N, why = 'certification', 'known name(s) outside alwaysRun/areas: ' + '; '.join(sorted({r[1] for r in res if not r[0]}))
        else:
            N, why = 'certification_unknown', 'failing test not recorded in the logs: counted against N'
        # C_obs ran the whole suite at this gate. C_252 does too, except where the requirements.py false positive is gone
        c252 = 'task_gate' if not rec['req_py_false_positive'] else 'task_gate_unknown_selector'
        rec.update(C_obs='task_gate', C_252=c252, N=N, N_why=why)
    else:
        rec.update(C_obs='task_gate', C_252='task_gate', N='unclassified', N_why=cls)
    ledger.append(rec)

# repo-tier reds (identical in C and N: the certifier is the repo's full gate in both)
repo_reds = []
for r in RUNS:
    for e in r['gates']:
        if e['kind'] == 'repo' and e.get('decision') == 'red':
            failed = [s['slot'] for s in e['slots'] if s['outcome'] in ('failed', 'timeout')]
            rec = dict(level='repo_gate', run=r['meta']['change'], run_id=r['meta']['run_id'], month=r['meta']['month'], repo=e['repo'],
                       task='', at=e['at'], cls='repo_full_red:' + ','.join(failed), mode='', reason=e.get('reason') or '',
                       req_py_false_positive=False, failure_class='', names_known=0, next_attempt='',
                       C_obs='certification', C_252='certification', N='certification',
                       N_why='the repo full gate is the certifier in both policies; failing test not recorded: not claimed caught earlier')
            repo_reds.append(rec)
ledger_all = ledger + repo_reds

# --------------------------------------------------------------------------------------------------
# 2. escapes to certification: counts at three granularities
# --------------------------------------------------------------------------------------------------
def key(rec, g):
    return {'gate': (rec['run_id'], rec['at']), 'run_task': (rec['run_id'], rec['task']), 'run_repo': (rec['run_id'], rec['repo'])}[g]


def count(recs, pred, g):
    return len({key(r, g) for r in recs if pred(r)})


is_cert_N = lambda r: r['N'].startswith('certification')
is_cert_Cobs = lambda r: r['C_obs'] == 'certification'
is_cert_C252 = lambda r: r['C_252'] == 'certification'
# extra: the C_252-unknown (requirements.py false positive) gates: under C_252 and N they run the SAME targeted selection
is_unk252 = lambda r: r['C_252'] == 'task_gate_unknown_selector'

esc_counts = {}
for g in ('gate', 'run_repo'):
    esc_counts[g] = {
        'C_obs': count(ledger_all, is_cert_Cobs, g),
        'C_252_strict(unknown selector counted as caught)': count(ledger_all, is_cert_C252, g),
        'C_252_symmetric(unknown selector counted as escape)': count(ledger_all, lambda r: is_cert_C252(r) or is_unk252(r), g),
        'N_total_conservative': count(ledger_all, is_cert_N, g),
        'N_best_case(unknown-name gates excluded)': count(ledger_all, lambda r: r['N'] == 'certification' or r['level'] == 'repo_gate', g),
    }
    esc_counts[g]['N_minus_C_obs'] = esc_counts[g]['N_total_conservative'] - esc_counts[g]['C_obs']
    esc_counts[g]['N_best_case_minus_C_obs'] = esc_counts[g]['N_best_case(unknown-name gates excluded)'] - esc_counts[g]['C_obs']
task_level = [r for r in ledger if r['level'] == 'task_gate']
esc_counts['task_level_only'] = {
    'gate': count(task_level, is_cert_N, 'gate'), 'run_task': count(task_level, is_cert_N, 'run_task'), 'run_repo': count(task_level, is_cert_N, 'run_repo'),
    'gate_known_uncaught': count(task_level, lambda r: r['N'] == 'certification', 'gate'),
    'gate_unknown_name': count(task_level, lambda r: r['N'] == 'certification_unknown', 'gate'),
    'gate_excl_requirements_py': count(task_level, lambda r: is_cert_N(r) and not r['req_py_false_positive'], 'gate'),
    'run_repo_excl_requirements_py': count(task_level, lambda r: is_cert_N(r) and not r['req_py_false_positive'], 'run_repo'),
    'by_repo_gate': dict(collections.Counter(r['repo'] for r in task_level if is_cert_N(r))),
}

# N caught-at-task split of the 68 whole-suite reds
ws = [r for r in ledger if r['cls'] in ('WS_escape', 'WS_caught_by_verification')]
split = collections.Counter(r['N'] for r in ws)
split_known = collections.Counter(r['N'] for r in ws if r['names_known'])
fc_split = collections.Counter((r['failure_class'] or 'no_failure_text', r['N']) for r in ws if r['cls'] == 'WS_escape')

# --------------------------------------------------------------------------------------------------
# 3. gate minutes (queue + run, cache hits excluded, as X2) per run, three policies
# --------------------------------------------------------------------------------------------------
def targ_med(repo):
    return XF.x2.targ_s(repo)  # seconds


def gate_min(r, always_s, with_areas=True, defer=None):
    """-> dict of minutes for C_obs, C_252, N (before escape penalty) for one run"""
    out = collections.defaultdict(float)
    exec_task = 0
    areas_min = 0.0
    areas_hits = 0
    for e in r['gates']:
        repo = e.get('repo')
        slots = e.get('slots') or []
        if e['kind'] == 'task':
            executed = e.get('decision') in ('green', 'red')
            deferred_repo = defer is None or repo in defer
            if executed and deferred_repo:
                exec_task += 1
                add_s = always_s.get(repo, 0.0)
                out['N_alwaysRun'] += add_s / 60.0
                out['N_alwaysRun_gates_%s' % repo] += 1
                out['by_repo_alwaysRun_min_%s' % repo] += add_s / 60.0
                if with_areas and repo == 'proxima-api':
                    touched = touched_of(r['meta']['run_id'], e.get('task'))
                    mods = {m.group(1) for t in touched for m in [re.match(r'src/modules/([^/]+)/infrastructure/persistence/', t)] if m}
                    for m in sorted(mods):
                        if m in INTEG_S:
                            areas_min += INTEG_S[m] / 60.0
                            areas_hits += 1
            for s in slots:
                rs, qs, cs = slot_parts(s)
                if rs == 0 and qs == 0:
                    continue                      # cache hits / skipped slots cost nothing (as X2)
                m = (rs + qs) / 60.0
                test = s['slot'] == 'test'
                whole = test and is_whole(e, s)
                out['C_obs'] += m
                if whole and 'requirements.py changed' in ((e.get('affected') or {}).get('reason') or ''):
                    out['C_252'] += targ_med(repo) / 60.0
                    out['N'] += targ_med(repo) / 60.0          # N runs the same targeted selection as 2.5.2
                elif whole and not deferred_repo:
                    out['C_252'] += m; out['N'] += m           # repo not under N: keeps the whole suite at the task gate
                elif whole:
                    out['C_252'] += m
                    out['whole_removed_by_N'] += m              # not run: the Verification stands in (taskTest: affected)
                else:
                    out['C_252'] += m
                    out['N'] += m
        else:
            for s in slots:
                rs, qs, cs = slot_parts(s)
                m = (rs + qs) / 60.0
                out['C_obs'] += m; out['C_252'] += m; out['N'] += m   # repo tier identical: the repo full gate is the certifier
    out['N_areas'] += areas_min
    out['N_areas_hits'] += areas_hits
    out['N'] += out['N_alwaysRun'] + areas_min
    out['exec_task_gates'] = exec_task
    return out


def totals(always_s, with_areas=True, defer=None):
    per = []
    for r in RUNS:
        d = gate_min(r, always_s, with_areas, defer)
        per.append((r, d))
    return per


# escape penalty (X2's pricing, unchanged) for the N escapes that are NOT counted as already priced in C
def penalty(recs, mode):
    if mode == 'optimistic':
        ev = collections.defaultdict(list)
        for r in recs:
            ev[key(r, 'run_repo')].append(r)
    elif mode == 'central':
        ev = collections.defaultdict(list)
        for r in recs:
            ev[key(r, 'run_task')].append(r)
    else:
        ev = {i: [r] for i, r in enumerate(recs)}
    return sum(XF.event_cost(v[0]['repo'], mode) for v in ev.values())


def policy_table(always_s, with_areas=True, label='', defer=None):
    per = totals(always_s, with_areas, defer)
    tot = collections.defaultdict(float)
    for r, d in per:
        for k, v in d.items():
            tot[k] += v
    # N escapes priced: gates N sends to certification (known-uncaught + unknown); the 22 requirements.py ones are
    # in both C_252 and N so they are priced for N-vs-C_obs only (they were caught in C_obs at the task gate)
    esc_N = [r for r in task_level if is_cert_N(r) and (defer is None or r['repo'] in defer)]
    pen = {m: penalty(esc_N, m) for m in ('optimistic', 'central', 'pessimistic', 'stress')}
    out = dict(label=label, always_s=always_s,
               C_obs=round(tot['C_obs'], 1), C_252=round(tot['C_252'], 1),
               N_before_penalty=round(tot['N'], 1), N_alwaysRun=round(tot['N_alwaysRun'], 1), N_areas=round(tot['N_areas'], 1),
               N_areas_hits=int(tot['N_areas_hits']), whole_removed_by_N=round(tot['whole_removed_by_N'], 1),
               exec_task_gates=int(tot['exec_task_gates']),
               penalty_min={k: round(v, 1) for k, v in pen.items()})
    out['N_after_penalty'] = {k: round(tot['N'] + v, 1) for k, v in pen.items()}
    out['N_saves_vs_C_obs_net'] = {k: round(tot['C_obs'] - tot['N'] - v, 1) for k, v in pen.items()}
    out['N_saves_vs_C_252_net'] = {k: round(tot['C_252'] - tot['N'] - v, 1) for k, v in pen.items()}
    # also when N escapes exclude the requirements.py ones (they hit C_252 identically)
    esc_N2 = [r for r in esc_N if not r['req_py_false_positive']]
    pen2 = {m: penalty(esc_N2, m) for m in ('optimistic', 'central', 'pessimistic', 'stress')}
    out['penalty_excl_req_py_min'] = {k: round(v, 1) for k, v in pen2.items()}
    out['N_saves_vs_C_252_net_excl_req_py'] = {k: round(tot['C_252'] - tot['N'] - v, 1) for k, v in pen2.items()}
    return out, per


T_primary, per_primary = policy_table(N_COST['primary'], True, 'primary: api architecture tier 80 s + areas; admin test:architecture 31 s')
T_narrow, _ = policy_table(N_COST['narrow'], True, 'narrow api list 17 s; admin 31 s')
T_noareas, _ = policy_table(N_COST['primary'], False, 'primary without areas')
T_zero, _ = policy_table({}, False, 'no alwaysRun cost, no areas (lower bound of N minutes)')
VARIANTS = {}
for name, defer in (('defer_api_only', {'proxima-api'}), ('defer_admin_only', {'proxima-admin'}), ('defer_api_admin', {'proxima-api', 'proxima-admin'})):
    VARIANTS[name] = {'primary': policy_table(N_COST['primary'], True, name + ' primary', defer)[0],
                      'narrow': policy_table(N_COST['narrow'], True, name + ' narrow', defer)[0]}
# whole-suite task minutes removed / alwaysRun added, per repo (primary)
byrepo = collections.defaultdict(lambda: collections.defaultdict(float))
for r in RUNS:
    for e in r['gates']:
        if e['kind'] != 'task':
            continue
        rp = e.get('repo')
        if e.get('decision') in ('green', 'red'):
            byrepo[rp]['task_gates_executed'] += 1
            byrepo[rp]['alwaysRun_min_primary'] += N_COST['primary'].get(rp, 0) / 60.0
            byrepo[rp]['alwaysRun_min_narrow'] += N_COST['narrow'].get(rp, 0) / 60.0
        for s_ in e.get('slots') or []:
            if s_['slot'] == 'test' and is_whole(e, s_) and 'requirements.py changed' not in ((e.get('affected') or {}).get('reason') or ''):
                rs, qs, _ = slot_parts(s_)
                byrepo[rp]['whole_suite_task_min_removed'] += (rs + qs) / 60.0
                byrepo[rp]['whole_suite_task_gates'] += 1
BYREPO = {k: {a: round(b, 1) for a, b in v.items()} for k, v in byrepo.items()}

# --------------------------------------------------------------------------------------------------
# 4. hindsight upper bound: alwaysRun also holds EVERY known repo-wide-scan test (what the best possible invariants list would catch)
# --------------------------------------------------------------------------------------------------
hind = collections.Counter()
for r in ws:
    if r['cls'] != 'WS_escape':
        continue
    hind['gates'] += 1
    if r['N'] == 'task_gate' or r['failure_class'] == 'repo_wide_scan_or_contract_spec':
        hind['caught_best_case'] += 1
    elif r['N'] == 'certification_unknown':
        hind['unknown'] += 1
hind_caught_by_class = collections.Counter(r['failure_class'] or 'no_failure_text' for r in ws
                                           if r['cls'] == 'WS_escape' and (r['N'] == 'task_gate' or r['failure_class'] == 'repo_wide_scan_or_contract_spec'))

# --------------------------------------------------------------------------------------------------
# 5. CSV + JSON
# --------------------------------------------------------------------------------------------------
cols = ['level', 'run', 'run_id', 'month', 'repo', 'task', 'cls', 'mode', 'req_py_false_positive', 'failure_class', 'names_known',
        'C_obs', 'C_252', 'N', 'N_why', 'next_attempt', 'reason']
with open(OUT + '/e3_per_defect.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
    w.writeheader()
    for r in sorted(ledger_all, key=lambda r: (r['run'], r['at'])):
        w.writerow(r)

run_cols = ['run', 'run_id', 'month', 'repos', 'task_gates_executed', 'C_obs_min', 'C_252_min', 'N_min_before_penalty', 'N_alwaysRun_min', 'N_areas_min',
            'whole_suite_task_min_removed', 'red_task_gates', 'red_repo_gates', 'WS_red', 'N_to_certification_gates', 'N_to_certification_unknown']
rows_out = []
for r, d in per_primary:
    rid = r['meta']['run_id']
    rt = [x for x in task_level if x['run_id'] == rid]
    rows_out.append(dict(run=r['meta']['change'], run_id=rid, month=r['meta']['month'], repos='+'.join(x.replace('proxima-', '') for x in r['meta']['repos']),
                         task_gates_executed=int(d['exec_task_gates']), C_obs_min=round(d['C_obs'], 3), C_252_min=round(d['C_252'], 3),
                         N_min_before_penalty=round(d['N'], 3), N_alwaysRun_min=round(d['N_alwaysRun'], 3), N_areas_min=round(d['N_areas'], 3),
                         whole_suite_task_min_removed=round(d['whole_removed_by_N'], 3), red_task_gates=len(rt),
                         red_repo_gates=sum(1 for x in repo_reds if x['run_id'] == rid),
                         WS_red=sum(1 for x in rt if x['cls'] in ('WS_escape', 'WS_caught_by_verification')),
                         N_to_certification_gates=sum(1 for x in rt if is_cert_N(x)),
                         N_to_certification_unknown=sum(1 for x in rt if x['N'] == 'certification_unknown')))
with open(OUT + '/e3_per_run.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=run_cols)
    w.writeheader()
    for x in rows_out:
        w.writerow(x)

# red/caught-point table for the CURRENT policy (task 1)
c_catch = collections.Counter()
for r in task_level:
    c_catch[('task_gate', r['cls'])] += 1
c_by_cls = collections.Counter(r['cls'] for r in task_level)
months = collections.Counter(r['month'] for r in task_level if r['cls'] == 'WS_escape')

summary = dict(
    inputs=dict(runs=len(RUNS), task_gates_executed=sum(1 for r in RUNS for e in r['gates'] if e['kind'] == 'task' and e.get('decision') in ('green', 'red')),
                repo_gates=sum(1 for r in RUNS for e in r['gates'] if e['kind'] == 'repo')),
    N_config=N_CONFIG, N_cost=N_COST, api_arch_files=len(API_ARCH), admin_checks=len(ADMIN_CHECKS),
    C_totals=dict(red_task_gates=len(task_level), red_task_by_cls=dict(c_by_cls), red_repo_full_gates=len(repo_reds),
                  red_repo_distinct_run_repo=len({key(r, 'run_repo') for r in repo_reds}),
                  minutes_obs=T_primary['C_obs'], minutes_p252=T_primary['C_252']),
    escapes_to_certification=esc_counts,
    N_split_of_68_whole_suite_reds=dict(split), N_split_of_the_31_with_names=dict(split_known),
    N_split_by_failure_class={'%s | %s' % k: v for k, v in sorted(fc_split.items())},
    variants=VARIANTS, by_repo_minutes=BYREPO,
    minutes=dict(primary=T_primary, narrow=T_narrow, no_areas=T_noareas, zero_cost_lower_bound=T_zero),
    hindsight_best_case_alwaysRun=dict(hind), hindsight_best_case_by_class=dict(hind_caught_by_class),
)
json.dump(summary, open(OUT + '/e3_summary.json', 'w'), indent=1)
print(json.dumps({k: summary[k] for k in ('C_totals', 'escapes_to_certification', 'N_split_of_68_whole_suite_reds', 'N_split_by_failure_class', 'hindsight_best_case_alwaysRun')}, indent=1))
for k in ('primary', 'narrow', 'no_areas', 'zero_cost_lower_bound'):
    print(k, json.dumps(summary['minutes'][k]))
