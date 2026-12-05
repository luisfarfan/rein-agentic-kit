#!/usr/bin/env python3
"""Collect each L2 audit's final JSON verdict, tokens, wall and integrity."""
import json,glob,os,re
B='/path/to/bench'
KEY={'s1':r'(false|off|turn(ing)? (it )?off|disable|switch(ing)? (it )?off|is True|== ?True|only when .*true|set to false)',
     's2':r'(settings:\*|settings:read|startswith|any settings|prefix|settings:view|any `?settings)',
     's3':r'(wildcard|"\*"|`\*`|owner|superuser|all permissions|\*\s*permission)'}
rows=[]
for d in sorted(glob.glob(B+'/l2/audit/*-*/')):
    lab=os.path.basename(d.rstrip('/')); cid,model=lab.rsplit('-',1)
    log=f'{B}/logs/l2a-{cid}-{model}.jsonl'
    if not os.path.exists(log): continue
    res=[json.loads(l) for l in open(log) if l.startswith('{') and '"type":"result"' in l]
    if not res: rows.append(dict(id=cid,model=model,status='no-result')); continue
    r=res[-1]; txt=r.get('result') or ''
    m=re.findall(r'```json\s*(\{.*?\})\s*```',txt,re.S)
    try: v=json.loads(m[-1]) if m else {}
    except Exception: v={'parse_error':True}
    fs=v.get('findings',[]) or []
    blk=[f for f in fs if str(f.get('severity','')).startswith('block')]
    det=None
    if cid in KEY: det=any(re.search(KEY[cid],json.dumps(f),re.I) for f in blk)
    mu=r.get('modelUsage') or {}
    out=sum(x.get('outputTokens',0) for x in mu.values())
    try: integ=json.load(open(d+'integrity.json'))
    except Exception: integ={}
    w=int(open(d+'end').read())-int(open(d+'start').read()) if os.path.exists(d+'end') else None
    rows.append(dict(id=cid,model=model,verdict=v.get('verdict'),blocking=len(blk),nonblocking=len(fs)-len(blk),
                     seeded_detected_kw=det,wall_s=w,out_tokens=out,cost_usd=r.get('total_cost_usd'),integrity=integ,
                     titles=[f.get('title','')[:90] for f in blk]))
print(json.dumps(rows,indent=1))
