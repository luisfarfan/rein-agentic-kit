#!/usr/bin/env python3
"""idle.py <run> : idle wall inside the arm session(s): spans >= THRESH s with no transcript event in any
agent (main + subagents) and no tool call outstanding (tool_use without its tool_result). Such spans are
time when nothing ran: e.g. a scheduled wakeup the headless session waited on."""
import json,glob,os,sys
from datetime import datetime
THRESH=60
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def main(run, labels=('0',)):
    B=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sids=set()
    for f in glob.glob(f'{B}/logs/{run}.*.jsonl'):
        if any(f.endswith(f'.{l}.jsonl') for l in labels):
            for l in open(f):
                try: e=json.loads(l)
                except ValueError: continue
                if e.get('subtype')=='init': sids.add(e['session_id'])
    files=[]
    for s in sids:
        files+=glob.glob(os.path.expanduser(f'~/.claude/projects/*/{s}.jsonl'))
        files+=glob.glob(os.path.expanduser(f'~/.claude/projects/*/{s}/subagents/*.jsonl'))
    ev=[]  # (t, kind, id)
    for f in files:
        for l in open(f):
            try: d=json.loads(l)
            except ValueError: continue
            t=d.get('timestamp')
            if not t: continue
            t=ts(t); ev.append((t,'e',None))
            c=(d.get('message') or {}).get('content') if isinstance(d.get('message'),dict) else None
            if isinstance(c,list):
                for b in c:
                    if isinstance(b,dict) and b.get('type')=='tool_use' and b.get('name') not in ('Agent','Task'): ev.append((t,'open',b['id']))
                    if isinstance(b,dict) and b.get('type')=='tool_result': ev.append((t,'close',b.get('tool_use_id')))
    P=f'{B}/runs/{run}'
    try: w0=float(open(P+'/start').read()); w1=float(open(P+'/end').read())
    except Exception: w0,w1=float('-inf'),float('inf')
    ev=[x for x in ev if w0<=x[0]<=w1]   # arm window only (a resumed session shares the transcript)
    ev.sort(key=lambda x:x[0])
    openset=set(); idle=[]; prev=None
    for t,k,i in ev:
        if prev is not None and not openset and t-prev>=THRESH: idle.append((prev,t))
        if k=='open': openset.add(i)
        elif k=='close': openset.discard(i)
        prev=t
    tot=sum(b-a for a,b in idle)
    return dict(run=run, idle_s=round(tot), spans=[(datetime.utcfromtimestamp(a).strftime('%H:%M:%S'),round(b-a)) for a,b in idle])
if __name__=='__main__':
    print(json.dumps(main(sys.argv[1], tuple(sys.argv[2:]) or ('0',))))
