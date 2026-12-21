"""Prepare the local V2 bank. No model access. Never overwrite a previous bank."""
import argparse, json, re, tempfile, zipfile, shutil
from pathlib import Path
from urllib.request import urlopen
from evals.context_reuse import build as b
from runtime_bench import matrix, fixtures

BASE=Path(__file__).resolve().parent
DOC=BASE/'docs/research/v2'
DIGEST='2f05761812b78aa675a570d2febed8969d786fb6462522583ec542281fe0deae'

def rebuild(tmp,out,fetch):
    selected=json.loads((DOC/'selection.json').read_bytes())
    for d in ('contexts','audit','evaluator','packs','tea'):(tmp/d).mkdir()
    jobs={j['key']:j for j in matrix.plan(matrix.PHASES,matrix.ARMS)}
    bank=b.Bank(out)
    patterns=[]
    import csv
    with (tmp/'tea/selected.csv').open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['source','task','input_tokens','id','request_sha'])
        for key,n,orig in selected['ops']:
            job=jobs[key]
            t=fixtures.build(job)
            msgs=[dict(role='system'),dict(role='user',content=t.prompt)]
            for group in t.history:
                msgs.append(dict(role='assistant',tool_calls=[dict(id=p,function=dict(arguments=b.dump(dict(path=p))))for p in group]))
                msgs.extend(dict(role='tool',content=t.files[p],tool_call_id=p) for p in group)
            patterns.append(dict(messages=msgs,tools=[],id=key))
            w.writerow([key,'C'+str(job['n']),n,key,b.sha(b.dump(['main',msgs,[]]))])
    b.write(tmp/'tea/prewrite.jsonl',patterns)
    b.engineering(bank,tmp)
    original={k:s for k,n,s in selected['ops']}
    for m in bank.index:
        if 'original_request' in m:m['original_request']=original[m['source']]
    data={}
    for split in ('train','test'):
        raw=fetch('mathdial-'+split+'.jsonl','eth-nlped/mathdial/main/data/'+split+'.jsonl')
        for i,x in enumerate(map(json.loads,raw.splitlines())):
            key=f'mathdial-{split}-{i:04}'
            data[key]=dict(id=key,context=dict(problem=x['question'],dialogue=x['conversation']))
    b.write(tmp/'contexts/mathdial.jsonl',data.values())
    (tmp/'audit/mathdial-groups.csv').write_text('id,bucket\n'+''.join(k+',new_test\n'for k in selected['tutor']))
    for domain in ['film','music','travel']:
        raw=fetch('kd-'+domain+'.json','thu-coai/KdConv/master/data/'+domain+'/test.json')
        for i,x in enumerate(json.loads(raw)):
            key=f'kdconv-{domain}-{i}'
            data[key]=dict(id=key,context=dict(dialogue=[t['message']for t in x['messages']]))
    shutil.copy(DOC/'packs.jsonl',tmp)
    for i,m in enumerate(b.read(tmp/'packs.jsonl'),1):
        (tmp/'packs'/('%02d-%s.jsonl'%(i,m['source']))).write_bytes('\n'.join(b.dump(data[k])for k in m['records']).encode())
    b.packs(bank,tmp)
    b.tutoring(bank,tmp)
    stories=[]
    for x in map(json.loads,fetch('story.jsonl','UEC-InabaLab/StoryCCDial/master/sessions.jsonl').splitlines()):
        body=dict(theme=x['stories']['story_theme'],
           dialogue=[dict(time=t['timestamp'],text=re.sub(r'\[[a-zA-Z]+\]','',t['utt']).strip())
                     for t in x['dialogue_history'] if t['utt'] not in ('dialogue_start','dialogue_end')],
           edits=[dict(time=t['timestamp'],action=t['action'])for t in x['edit_log'] or [] if t['action'] not in ('dialogue_start','dialogue_end')])
        stories.append(dict(id='story-'+str(x['dialogue_id']),context=body))
    b.write(tmp/'contexts/story.jsonl',stories)
    b.stories(bank,tmp)
    memory=[];refs=[]
    for x in json.loads(fetch('locomo10.json','snap-research/locomo/main/data/locomo10.json')):
        c=x['conversation'];key='locomo-'+x['sample_id']
        order=sorted(int(k[8:]) for k in c if re.fullmatch(r'session_\d+',k))
        memory.append(dict(id=key,context=[dict(date=c[f'session_{i}_date_time'],turns=c[f'session_{i}'])for i in order]))
        refs.append(dict(id=key,reference=x['qa']))
    b.write(tmp/'contexts/locomo.jsonl',memory)
    b.write(tmp/'evaluator/locomo.jsonl',refs)
    b.memory(bank,tmp)
    bank.finish()
    (out/'private/lengths.jsonl').write_bytes((DOC/'lengths.jsonl').read_bytes().replace(b'\r\n',b'\n'))
    (out/'licenses').mkdir()
    shutil.copy(DOC/'SOURCES.md',out/'licenses')
    (out/'SHA256SUMS').write_bytes(''.join(b.sha(p.read_bytes())+'  '+p.relative_to(out).as_posix()+'\n' for p in sorted(out.rglob('*')) if p.is_file()).encode())

def download(name,path):
    with urlopen('https://raw.githubusercontent.com/'+path,timeout=90) as f:
        return f.read(32_000_000)

def install(src=None,fetch=download,dest=BASE/'bank'):
    if dest.exists():raise FileExistsError(dest)
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        tmp=Path(d);out=tmp/'bank'
        if src:
            with zipfile.ZipFile(src) as z:
                prefix='TEA-V2/bank/'
                raw=z.read(prefix+'SHA256SUMS')
                b.check(b.sha(raw)==DIGEST,'unexpected ZIP version')
                for line in raw.decode().splitlines():
                    h,path=line.split('  ',1)
                    p=out/path
                    p.parent.mkdir(exist_ok=True,parents=True)
                    p.write_bytes(z.read(prefix+path))
                (out/'SHA256SUMS').write_bytes(raw)
        else:rebuild(tmp,out,fetch)
        for line in (DOC/'core.sha256').read_text().splitlines():
            h,path=line.split('  ',1)
            b.check(b.sha((out/path).read_bytes())==h,path)
        from evals.context_reuse.bench import load
        load(out)
        out.rename(dest)
        print('Verified 118 snapshots, 207 tasks.')
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--zip',type=Path)
    mode.add_argument('--download',action='store_true')
    install(parser.parse_args().zip)
