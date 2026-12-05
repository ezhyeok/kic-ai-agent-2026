"""권고 기준표(diligent/guardrails.py) 보정: 저장된 점검의 최종 가정 상태로 규칙 후보를 계산해 에이전트 권고와 견준다(모델 호출 없음).

  .venv/bin/python scripts/rule_calibration.py [규칙 번호] [--before 실행번호]   # 2 가 채택한 규칙(diligent.guardrails.rule_recommendation 과 같음)

--before: 그 실행 번호보다 앞선 실행만 센다. 기준표를 넣은 뒤(커밋 bc65cf9, 2026-12-05 16:21)의 실행은 에이전트가 기준표를 보고 권고하므로
보정 값에 넣지 않는다: --before 20261205-162104
"""
import json,glob,sys,os
sys.path.insert(0,'.')
BEFORE=None
if '--before' in sys.argv:
    i=sys.argv.index('--before'); BEFORE=sys.argv[i+1]; del sys.argv[i:i+2]
from diligent.tools import far_outside, STRATEGY_METRICS
files=[]
for pat in ['demo_runs/*.json','runs/*.json','runs/archive/*.json','runs/eval/**/*.json','runs/gpt_consistency/**/*.json','runs/eval_models/**/*.json','runs/fund_fix/**/*.json','docs/eval/gpt_runs/**/*.json']:
    files+=glob.glob(pat,recursive=True)
seen=set();rows=[]
for f in files:
    try: d=json.load(open(f))
    except Exception: continue
    r=d.get('result') if isinstance(d,dict) else None
    if not r or not r.get('brief') or r.get('status')!='completed': continue
    if r['run_id'] in seen: continue
    if BEFORE and r['run_id']>=BEFORE: continue
    seen.add(r['run_id'])
    asm={a['id']:a for a in r.get('assumptions') or []}
    chk={c['assumption_id']:c for c in r.get('checks') or []}
    st={s['assumption_id']:s['status'] for s in r['brief']['assumption_status']}
    rec=r['brief']['overall']['recommendation']
    mode=(r.get('focus') or {}).get('mode','manager')
    items=[]
    for aid,s in st.items():
        a=asm.get(aid,{}); c=chk.get(aid,{})
        v,lo,hi,op=c.get('value'),c.get('threshold'),c.get('threshold_high'),c.get('operator')
        near=False
        if v is not None and lo is not None and op in ('<=','<','>=','>','between'):
            bounds=[lo]+([hi] if op=='between' and hi is not None else [])
            near=any(abs(v-b)<=max(abs(b)*0.05,1e-12) for b in bounds) if c.get('metric_unit')!='개' else any(abs(v-b)<=1 for b in bounds)
        scope= mode!='fund' and c.get('metric') in STRATEGY_METRICS and c.get('status')=='FAIL' and far_outside(op,v,lo,hi)
        items.append((s,a.get('importance',3),near,scope,c.get('metric')))
    rows.append((r['run_id'],mode,rec,items,r.get('backend') or '', (r.get('input') or {}).get('manager') or (r.get('focus') or {}).get('name')))
print(len(rows),'runs')
def rule(items,v):
    br=[i for i in items if i[0]=='BROKEN' and not i[2] and not i[3]]
    wk=[i for i in items if i[0]=='WEAKENED' or (i[0]=='BROKEN' and (i[2] or i[3]))]
    if v==1:
        if any(i[1]>=4 for i in br): return 'REVIEW'
        if br or any(i[1]>=4 for i in wk): return 'WATCH'
        return 'WATCH' if wk else 'MAINTAIN'
    if v==2:
        if any(i[1]>=4 for i in br): return 'REVIEW'
        if br or wk: return 'WATCH'
        return 'MAINTAIN'
    if v==3:
        if len(br)>=2 or any(i[1]>=5 for i in br): return 'REVIEW'
        if br or wk: return 'WATCH'
        return 'MAINTAIN'
    if v==4:
        if any(i[1]>=4 for i in br) and (len(br)+len(wk))>=2: return 'REVIEW'
        if br or wk: return 'WATCH'
        return 'MAINTAIN'
    if v==5:  # score
        sc=sum((2 if i[1]>=4 else 1)*(2 if i in br else 1) for i in br+wk)
        return 'REVIEW' if sc>=6 else 'WATCH' if sc>=1 else 'MAINTAIN'
R={'MAINTAIN':0,'WATCH':1,'REVIEW':2}
for v in (1,2,3,4,5):
    agree=sum(rule(it,v)==rec for _,_,rec,it,_,_ in rows)
    two=sum(abs(R[rule(it,v)]-R[rec])>=2 for _,_,rec,it,_,_ in rows)
    print('rule',v,'agree',agree,'/',len(rows),'two-step',two)
v=int(sys.argv[1]) if len(sys.argv)>1 else 2
for rid,mode,rec,it,be,name in rows:
    rr=rule(it,v)
    if rr!=rec:
        print(rid,mode,be,name,'agent',rec,'rule',rr,[(s,imp,'near' if n else '','scope' if sc else '',m) for s,imp,n,sc,m in it if s in('BROKEN','WEAKENED')])
