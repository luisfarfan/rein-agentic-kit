#!/usr/bin/env python3
"""1c: failing set of B's pre-recovery head (this run) vs the base (lab junit, same area dirs) vs B's final head (lab junit)."""
import xml.etree.ElementTree as ET, collections, json, sys
E = '/private/tmp/claude-501/s/216109119386/scratchpad/e3'
L = '/private/tmp/claude-501/s/064636946651/scratchpad/bench/l2/integ-sub'
def fails(path):
    out = set(); n = 0; t = 0.0
    for tc in ET.parse(path).iter('testcase'):
        n += 1; t += float(tc.get('time') or 0)
        if tc.find('failure') is not None or tc.find('error') is not None:
            out.add((tc.get('classname') or '') + '::' + (tc.get('name') or ''))
    return out, n, t
base, nb, tb = fails(L + '/base.xml')
bfin, nf, tf = fails(L + '/B.xml')
bpre, npre, tpre = fails(E + '/out/v1c_B_pre.xml')
new_pre = sorted(bpre - base); new_fin = sorted(bfin - base)
def d(s): return collections.Counter('/'.join(x.split('::')[0].split('.')[2:4]) for x in s)
res = dict(base=dict(tests=nb, failed=len(base), test_seconds=round(tb)), B_final_lab=dict(tests=nf, failed=len(bfin), new_vs_base=len(new_fin), test_seconds=round(tf)),
           B_pre_recovery_this_run=dict(tests=npre, failed=len(bpre), new_vs_base=len(new_pre), test_seconds=round(tpre), new_by_file=dict(d(new_pre))),
           same_new_set_as_final=(set(new_pre) == set(new_fin)), only_in_pre=sorted(set(new_pre) - set(new_fin)), only_in_final=sorted(set(new_fin) - set(new_pre)),
           base_failing_not_failing_in_pre=sorted(base - bpre)[:10])
# structural area mapping (persistence-triggered): B touched commerce+pos persistence; invoicing not touched
res['structural_areas_commerce_pos_only'] = {'new_caught': sum(1 for x in new_pre if '.integration.commerce.' in x or '.integration.pos.' in x), 'new_total': len(new_pre)}
json.dump(res, open(E + '/out/v1c_result.json', 'w'), indent=1)
print(json.dumps(res, indent=1))
