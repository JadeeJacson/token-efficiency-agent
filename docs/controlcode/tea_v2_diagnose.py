"""Read-only diagnostic after runtime_next --audit. Run from ff79237 repository root.
python tea_v2_diagnose.py path/to/v2-x-all [path/to/v2-expand]
No API calls, no writes, no raw conversations in output. Requires matching local bank.
"""
import collections
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path.cwd()))
from runtime_next.__main__ import main as audit
from runtime_next.reuse import get, bank, CAP

def load(path):
    return json.loads(path.read_bytes())

def checked(path):
    if audit(['--audit', str(path)]) or not load(path/'manifest.json')['settings']['live']:
        raise ValueError('Expected audited live run')
    excluded=set(load(path/'summary.json')['excluded'])
    for f in sorted((path/'rows').glob('*.json')):
        row=load(f)
        if row['job']['pair'] not in excluded:
            yield row

def diagnose(path):
    counts=collections.defaultdict(collections.Counter)
    pairs=collections.defaultdict(dict)
    sources=set()
    for row in checked(path):
        job,data=row['job'],row['data']
        if job['group']!='X':
            continue
        meta,questions,blocks=get(job)
        ask,key=questions['exact']
        arm=job['arm']
        stats=counts[arm]
        sources.add(job['source'])
        stats['n']+=1
        stats['strict']+=int(data['strict'])
        stats['amount']+=sum(e['amount'] for e in row['entries'])
        pairs[job['pair']][arm]=data['strict']
        output=data['outputs'].get('exact','').strip()
        match=re.fullmatch(r'`{3}(?:json)?\s*([\s\S]*?)\s*`{3}',output,re.I)
        recovery=(not data['strict'] and match is not None and not data['invalid']
                  and bank.grade(key['answer'],match[1].strip(),meta['domain']))
        stats['extra_if_unfenced']+=int(recovery)
        if arm in ('search','mixed','tail','edges','full'):
            selected=bank.view(blocks,arm,CAP,ask['prompt'])
            found=set(key['anchors']) <= {i for i,_ in selected}
            stats['all_anchors']+=int(found)
            stats['anchors_but_strict_fail']+=int(found and not data['strict'])
            stats['pass_without_all_anchors']+=int(not found and data['strict'])
    paired=collections.Counter('both' if p['search'] and p['mixed'] else 'search_only' if p['search'] else
        'mixed_only' if p['mixed'] else 'neither' for p in pairs.values() if 'search' in p and 'mixed' in p)
    print(json.dumps(dict(sources=len(sources),arm=counts,strict_pairs=paired),indent=2,sort_keys=True))

def triggers(path):
    results=collections.defaultdict(collections.Counter)
    for row in checked(path):
        job,data=row['job'],row['data']
        if job['group'] not in ('P','F','D','C','R'):
            continue
        stats=results[job['group']+'/'+job['arm']]
        stats['n']+=1
        stats['strict']+=int(data['strict'])
        if data.get('activated') is not None:
            stats['activated']+=int(data['activated'])
        stats['child_calls']+=sum(e['role']=='child' for e in row['entries'])
        stats['summary_calls']+=sum(e['role']=='summary' for e in row['entries'])
        stats['hit_cap']+=int(data.get('stop')=='cap')
    print(json.dumps(results,indent=2,sort_keys=True))

if __name__=='__main__':
    if len(sys.argv) not in [2,3]:
        raise SystemExit(__doc__)
    diagnose(Path(sys.argv[1]))
    if len(sys.argv)==3:
        triggers(Path(sys.argv[2]))
