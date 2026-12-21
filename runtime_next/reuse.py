"""Same Account and Replay as Runtime Next. One row per snapshot and policy."""
from functools import lru_cache
from pathlib import Path
from runtime_bench.matrix import digest, dump
from evals.context_reuse import bench as bank
from .conversations import PROMPTS

ROOT=Path(__file__).resolve().parents[1]/'bank'
PANELS={'unified':'pilot','unified-all':'expand','unified-anchor':'anchor'}
ARMS=('search','mixed','state','revision','plain')
CAP=16384

def identity():
    return digest([(ROOT/'SHA256SUMS').read_text('utf8') if (ROOT/'SHA256SUMS').exists() else None,
        {p.name:p.read_text('utf8') for p in Path(bank.__file__).parent.glob('*.py')}])

@lru_cache(None)
def catalog(version):
    if not (ROOT/"SHA256SUMS").exists():raise ValueError("Run python prepare_v2.py --help to install the context bank")
    if PROMPTS!=bank.PROMPTS:
        raise ValueError('different summary prompts')
    cases,meta,keys=bank.load(ROOT)
    lengths=bank.index(bank.read(ROOT/'private/lengths.jsonl'),'history')
    items=[]
    for h,m in meta.items():
        qs={keys[q['id']]['kind']:(q,keys[q['id']]) for q in cases.values() if q['history']==h}
        items.append((m,qs,lengths[h]['proxy_tokens']))
    return items

def plan(panel):
    items=catalog(identity())
    picks=set()
    for field in ('C4','C6'):
        selected=min((m for m,q,n in items if m['group']==field and 'review' in q),
                     key=lambda m:m['original_prompt_tokens'])
        picks.add(selected['source'])
    for domain in ('lessons','chinese','memory','tutor','story'):
        matches=sorted((n,m['source']) for m,q,n in items if m['domain']==domain)
        picks.add(matches[-1][1])
        if domain in ('tutor','memory'):picks.add(matches[0][1])
    choices=ARMS if panel=='unified' else ARMS+('tail','edges') if panel=='unified-all' else ('search','full')
    blocks=[]
    for i,(m,qs,n) in enumerate(items):
        if panel!='unified-all' and m['source'] not in picks:continue
        size=m['domain']+('-early' if 'review' not in qs else '')
        pair=panel+'-X-'+m['history']
        k=i%len(choices)
        blocks.append([dict(group='X',size=size,n=i+1,phase=panel,pair=pair,arm=a,
            key=pair+'-'+a,position=j,queries=len(qs),proxy_tokens=n,
            material_id=m['history'],source=m['source']) for j,a in enumerate(choices[k:]+choices[:k])])
    return [j for b in sorted(blocks,key=lambda b:digest(b[0]['pair'])) for j in b]

def get(job):
    m,questions,_=catalog(identity())[job['n']-1]
    if m['history']!=job['material_id']:raise ValueError('changed material')
    return m,questions,bank.history(ROOT,m)

def run(job,client):
    m,qs,rows=get(job)
    arm=job['arm']
    notes={};events=[];outputs={};bad=[]
    def request(role,msg,witness):
        r=client(role,msg,[],{'offline_text':witness})
        if r['finish_reason']!='stop' or r['tool_calls'] or not r['text'].strip():
            bad.append(role)
        return r['text']
    if arm in PROMPTS:
        msg=bank.note_task(rows,arm)
        note=request('summary',msg,'离线笔记')
        notes[m['history']]=dict(input_sha=bank.sha(bank.dump(msg)),output=note,status='ok')
        events.append(dict(event='summary',chars=len(note),clipped=len(note)>240))
    valid=not bad
    passed=False
    if valid:
        for kind,(q,key) in qs.items():
            msg,_=bank.render(q,rows,arm,CAP,notes)
            events.append(dict(event='context',kind=kind,chars=len(msg[1]['content']),sha=digest(msg)))
            before=len(bad)
            text=request('main',msg,dump(key['answer']) if kind=='exact' else '离线开放题')
            outputs[kind]=text
            if kind=='exact':
                passed=len(bad)==before and bank.grade(key['answer'],text,m['domain'])
            elif len(bad)>before:bad.append('review')
    pending='review' in outputs and 'review' not in bad
    data=dict(auto_pass=passed,strict=passed,needs_review=pending,unsafe=False,
              activated=arm!='full',events=events,outputs=outputs,invalid=bad,
              review_failed='review' in qs and not pending)
    return dict(job=job,material=digest([m,qs]),entries=client.entries,data=data)
