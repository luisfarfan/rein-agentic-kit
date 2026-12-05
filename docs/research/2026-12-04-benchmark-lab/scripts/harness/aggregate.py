#!/usr/bin/env python3
"""aggregate.py [--md] : one row per measured run under runs/ (task-arm-UTC ids), from the run's own files."""
import json,glob,os,sys,statistics,importlib.util
B=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec=importlib.util.spec_from_file_location('idle',os.path.join(B,'harness/idle.py')); idle=importlib.util.module_from_spec(spec); spec.loader.exec_module(idle)
def J(p):
    try: return json.load(open(p))
    except Exception: return None
rows=[]
for P in sorted(glob.glob(B+'/runs/t*-*-2026*')):
    run=os.path.basename(P); task,arm=run.split('-')[:2]
    m=J(P+'/metrics.json') or {}; t=m.get('totals',{}); a=J(P+'/audit.json') or {}
    c1=J(P+'/cert1r.json') or J(P+'/cert1.json') or {}; c2=J(P+'/cert2.json')
    fin=c2 or c1
    tok=t.get('tokens_by_model',{})
    g=lambda fam,k: sum(v.get(k,0) for mm,v in tok.items() if fam in mm)
    try:
        loads=[float(l.split('\t')[1]) for l in open(P+'/samples.tsv') if l.strip() and not l.startswith('ts')]
        lmed,lmax=round(statistics.median(loads),1),round(max(loads),1)
    except Exception: lmed=lmax=None
    comp=a.get('compliance',{})
    by={}
    for lf in sorted(glob.glob(f"{B}/logs/{run}.*.jsonl")):
        for l in open(lf):
            if l.startswith('{') and '"type":"result"' in l:
                e=json.loads(l); by[e.get('session_id')]=e.get('total_cost_usd') or 0
    cost=round(sum(by.values()),2)
    ct=J(P+'/contention.json') or {}; fo=ct.get('foreign',{})
    cis=[x.get('ci_s') for x in (c1,c2) if x and x.get('ci_s')]
    rows.append(dict(run=run,task=task,arm=arm,valid=not os.path.exists(P+'/invalid'),
        ttc_s=t.get('time_to_certified_s'),**{k+'_s':v for k,v in (t.get('components_s') or {}).items()},
        idle_s=idle.main(run)['idle_s'],
        cert1_ok=bool(c1.get('ci_ok')) and c1.get('discriminating_passed')==c1.get('discriminating_total') and c1.get('extra_rc')==0,
        recovery=c2 is not None,
        final_disc=f"{fin.get('discriminating_passed')}/{fin.get('discriminating_total')}",final_hidden=f"{fin.get('hidden_passed')}/{fin.get('hidden_total')}",
        final_ci_ok=fin.get('ci_ok'),final_extra_ok=fin.get('extra_rc')==0,
        opus_out=g('opus','output'),opus_cache_read=g('opus','cache_read'),opus_cache_create=g('opus','cache_creation'),opus_in=g('opus','input'),
        sonnet_out=g('sonnet','output'),sonnet_cache_read=g('sonnet','cache_read'),sonnet_cache_create=g('sonnet','cache_creation'),sonnet_in=g('sonnet','input'),
        dispatches=comp.get('dispatches'),send_message=comp.get('send_message'),
        contamination=a.get('verdict'),off_protocol=comp.get('off_protocol'),load_med=lmed,load_max=lmax,
        foreign_avg_workers=fo.get('avg_workers'),foreign_covered=fo.get('covered_frac'),foreign_jobs=fo.get('jobs'),
        engine_queue_s=(ct.get('ours') or {}).get('queue_s'),cost_usd=cost,cert_ci_s=cis[0] if cis else None))
# machine slowdown index: the certification runs the same suite for every run of a task, so its duration
# relative to the fastest certification of that task measures host pressure, not the architecture.
for task in {r['task'] for r in rows}:
    xs=[r['cert_ci_s'] for r in rows if r['task']==task and r['cert_ci_s']]
    for r in rows:
        if r['task']==task and r['cert_ci_s'] and xs: r['machine_index']=round(r['cert_ci_s']/min(xs),2)
if '--md' in sys.argv:
    keys=['run','valid','ttc_s','arm_s','cert1_s','recovery_s','cert2_s','idle_s','cert1_ok','final_disc','final_ci_ok','opus_out','sonnet_out','opus_cache_read','sonnet_cache_read','dispatches','contamination','off_protocol','load_med','load_max','foreign_avg_workers','foreign_covered','engine_queue_s','cert_ci_s','machine_index']
    print('| '+' | '.join(keys)+' |'); print('|'+'---|'*len(keys))
    for r in rows: print('| '+' | '.join(str(r.get(k,'')) for k in keys)+' |')
else:
    print(json.dumps(rows,indent=1))
