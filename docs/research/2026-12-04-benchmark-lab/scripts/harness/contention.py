#!/usr/bin/env python3
"""contention.py <runs/<run>> [snapshot.json] : how busy the host was with OTHER work during a run.
Source: the PROXIMA execution engine's host-wide job table (`execution_engine.py snapshot --history N`),
which records every admitted test/CI job on this machine (cwd, queued, started, ended, queue_s, run_s,
workers). Window = arm start .. last certification end. Jobs whose cwd is under this run's sandbox dir
are "ours"; everything else is foreign (other PROXIMA work on the same machine). Also folds in the
run's 60 s load samples. Writes runs/<run>/contention.json."""
import json,os,sys,subprocess,statistics
B=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENG=os.path.expanduser('~/Developer/sandbox/bench/_engineering/scripts/execution_engine.py')
def rd(p):
    try: return float(open(p).read().strip())
    except Exception: return None
def main(P, snap=None):
    run=os.path.basename(P.rstrip('/'))
    w0=rd(P+'/start'); ends=[rd(P+'/'+f) for f in ('end','cert1.end','recovery.end','cert2.end')]
    w1=max([e for e in ends if e] or [w0])
    if snap: hist=json.load(open(snap))
    else:
        hist=json.loads(subprocess.run(['python3',ENG,'snapshot','--history','3000'],capture_output=True,text=True).stdout)
        json.dump(hist,open(P+'/engine-snapshot.json','w'))
    jobs=list(hist.get('recent',[]))+list(hist.get('active',[]))
    ours,foreign=[],[]
    for j in jobs:
        s=j.get('started') or j.get('queued'); e=j.get('ended') or hist.get('captured')
        q=j.get('queued') or s
        if not s or e<w0 or q>w1: continue
        (ours if ('/sandbox/bench/'+run+'/') in (j.get('cwd') or '')+'/' else foreign).append((q,s,e,j))
    ov=lambda s,e: max(0.0,min(e,w1)-max(s,w0))
    # coverage of the window by >=1 foreign running job, and average foreign workers
    pts=sorted([(max(s,w0),1,j.get('workers') or 1) for q,s,e,j in foreign if ov(s,e)>0]+[(min(e,w1),-1,j.get('workers') or 1) for q,s,e,j in foreign if ov(s,e)>0])
    cur=curw=0; last=w0; covered=0.0; wsum=0.0; maxc=0
    for t,d,wk in pts:
        if cur>0: covered+=t-last
        wsum+=curw*(t-last); last=t; cur+=d; curw+=d*wk; maxc=max(maxc,cur)
    span=max(1.0,w1-w0)
    try:
        loads=[float(l.split('\t')[1]) for l in open(P+'/samples.tsv') if l.strip()]
        lm=(round(statistics.median(loads),1),round(max(loads),1))
    except Exception: lm=(None,None)
    out=dict(run=run,window_s=round(span),
        ours=dict(jobs=len(ours),queue_s=round(sum(j.get('queue_s') or 0 for *_,j in ours)),run_s=round(sum(j.get('run_s') or 0 for *_,j in ours)),
                  detail=[dict(cwd=j['cwd'].split('/sandbox/bench/')[1],profile=j.get('profile'),queue_s=round(j.get('queue_s') or 0),run_s=round(j.get('run_s') or 0),state=j.get('state')) for *_,j in ours]),
        foreign=dict(jobs=len(foreign),busy_s=round(sum(ov(s,e) for q,s,e,j in foreign)),covered_frac=round(covered/span,2),
                     avg_workers=round(wsum/span,1),max_concurrent=maxc,
                     repos=sorted({(j.get('request') or {}).get('repo') or os.path.basename(j.get('cwd') or '') for *_,j in foreign})),
        load_median=lm[0],load_max=lm[1],
        note='ours queue_s = time our test/CI jobs waited for admission because of host pressure')
    json.dump(out,open(P+'/contention.json','w'),indent=1)
    return out
if __name__=='__main__':
    o=main(sys.argv[1], sys.argv[2] if len(sys.argv)>2 else None)
    print(json.dumps({k:v for k,v in o.items() if k!='note'}))
