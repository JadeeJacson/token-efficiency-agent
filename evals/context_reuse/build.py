"""Build private development fixtures from the audited TEA intake. Python 3.11+."""
from pathlib import Path
import json, csv, hashlib, re, sys

def dump(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',',':'),allow_nan=False)
def sha(x):
    return hashlib.sha256(x if isinstance(x,bytes) else x.encode()).hexdigest()
def read(p):
    with p.open(encoding='utf-8-sig') as f:
        yield from map(json.loads,f)
def table(p):
    with p.open(encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)
def write(p,items):
    with p.open('x',encoding='utf8',newline='\n') as f:
        for item in items:
            f.write(dump(item)+'\n')
def check(test,msg='input mismatch'):
    if not test:raise ValueError(msg)
def block(i,s):
    return dict(id=str(i),text=s)
def only(rows,p):
    hits=[(b['id'],m.group(1)) for b in rows for m in re.finditer(p,b['text'])]
    check(len(hits)==1,p)
    return hits[0]
class Bank:
    def __init__(self,out):
        self.out=out
        for folder in ['public/history','private']:
            (out/folder).mkdir(parents=True,exist_ok=False)
        self.cases=[];self.keys=[];self.index=[]
    def add(self,rows,domain,group,src,cut,prompt,answer,anchors,follow,rubric,ref=None,**meta):
        raw='\n'.join(dump(t) for t in rows)
        uid=sha(raw)[:20]
        check(rows and len({x['id'] for x in rows})==len(rows))
        check(set(anchors)<=set(x['id'] for x in rows) and anchors)
        with (self.out/'public/history'/f'{uid}.jsonl').open('xb') as f:f.write(raw.encode())
        self.index.append(dict(history=uid,sha256=sha(raw),domain=domain,group=group,source=src,
            checkpoint=cut,chars=len(raw),blocks=len(rows),**meta))
        for typ,query in [('exact',prompt),('review',follow)]:
            if not query:continue
            qid=sha('reuse.1/'+uid+'/'+typ)[:20]
            if typ=='exact':query+=' 只输出一个 JSON 对象，不加解释，不加其他字段。'
            self.cases.append(dict(id=qid,history=uid,prompt=query))
            self.keys.append(dict(id=qid,kind=typ,anchors=list(dict.fromkeys(anchors)),
                answer=answer if typ=='exact' else None,review=None if typ=='exact' else rubric,
                reference=ref if typ=='review' else None))
    def finish(self):
        for path,items in [('public/requests',self.cases),('private/keys',self.keys),
                           ('private/index',self.index)]:
            write(self.out/(path+'.jsonl'),items)

def engineering(b,root):
    patterns={'C2':dict(sig='西区正式签名=(\\w+)',tag=r'镜像 tag=(v[\d.]+)'),
       'C3':dict(timeout_ms=r'已签批 timeout_ms=(\d+)',trace=r'告警 trace=(\w+)'),
       'C4':dict(ticket=r'首次登记 ticket=(\w+)',route=r'更正路由=(\w+)'),
       'C5':dict(primary=r'正式 primary=(\w+)',standby=r'正式 standby=(\w+)'),
       'C6':dict(req=r'原请求 req=(\w+)',limit=r'终审批复 limit=(\d+)')}
    for ctx,r in zip(read(root/'tea/prewrite.jsonl'),table(root/'tea/selected.csv'),strict=True):
        task=r['task']
        if task not in patterns or int(r['input_tokens'])<90000:continue
        ms=ctx['messages']
        check(ctx['id']==r['id'] and sha(dump(['main',ms,ctx['tools']]))==r['request_sha'])
        title=ms[1]['content'].split('可回查')[0]
        files={}; paths={}
        for m in ms[2:]:
            if m['role']=='user':break
            for t in m.get('tool_calls',[]):paths[t['id']]=json.loads(t['function']['arguments'])['path']
            if m['role']=='tool':files[paths[m['tool_call_id']]]=m['content']
        rows=[]
        for path,content in files.items():
            lines=content.splitlines()
            for i in range(0,len(lines),10):
                rows.append(block(path+'#'+str(i+1),'\n'.join(lines[i:i+10])))
        ans={};ev=[]
        for key,pat in patterns[task].items():
            locator,v=only(rows,pat)
            ans[key]=int(v) if key in ['timeout_ms','limit'] else v
            ev.append(locator)
        q=title+'仅根据正式记录，忽略 staging、草案和其他服务。数值字段为整数，其他为字符串。'
        unknown=task in ('C4','C6')
        if unknown:q+='必须看到 approval.log 的最终更正或终审批复。缺失时保留原编号，第二个字段填 JSON null。'
        b.add(rows,'ops',task,r['source'],'all_logs',q,ans,ev,
          title+'请给下一班同事写两句交接，列出生效值及依据文件，指出一条容易误用的记录并解释原因。无需操作文件。',
          ['两项正式值正确','依据文件对应无误','能排除一处具体干扰，未虚构执行'],ans,
          original_prompt_tokens=int(r['input_tokens']),original_request=r['request_sha'])
        if unknown:
            early=[t for t in rows if t['id'].startswith('changes.log#')]
            old=dict(ans);old[list(old)[1]]=None
            b.add(early,'ops',task,r['source'],'before_approval',q,old,ev[:1],None,None)

def packs(b,root):
    for p,m in zip(sorted((root/'packs').glob('*.jsonl')),read(root/'packs.jsonl'),strict=True):
        rows=list(read(p));check(sha(p.read_bytes())==m['sha256'])
        target=[rows[int((len(rows)-1)*f)] for f in (.08,.50,.92)]
        math=m['source']=='mathdial'
        def first(t):
            d=t['context']['dialogue']
            return d.split('|EOM|')[0] if math else d[0]
        ids=[x['id'] for x in target]
        label='、'.join(ids)
        q=f'这些是独立记录。审阅 {label}，以各自记录 ID 为键，分别逐字复制 dialogue 的第一条话语为值。'
        if math:q+='以第一个 |EOM| 为界，包括说话者和括号标注，不包括分隔符。'
        follow=('请用中文为助教整理这三次课。分别说明问题、学生思路和教师具体如何引导，给出一句可继续追问的话。'
          if math else '请用中文给这三段讨论分别写一条承接回复，指出对方已经提过的具体内容，并把话题自然推进一步。')
        b.add(rows,'lessons' if math else 'chinese',p.stem,p.name,'bundle',q,
          {x['id']:first(x) for x in target},ids,'独立记录 '+label+'。按 ID 分段。'+follow,
          ['三项分开且不混人','每项基于原文具体事实','后续有用且没有虚构先前结论'],
          proxy_tokens=m['tokens'])
        check(b.index[-1]['sha256']==m['sha256'])

def tutoring(b,root):
    pool={r['id'] for r in table(root/'audit/mathdial-groups.csv') if r['bucket']=='new_test'}
    selected=[]
    for x in read(root/'contexts/mathdial.jsonl'):
        if x['id'] not in pool:continue
        c=x['context']; turns=c['dialogue'].split('|EOM|')
        choices=[i for i in range(4,len(turns)-1) if turns[i].startswith('Teacher:')
            and '?' in turns[i] and not turns[i-1].startswith('Teacher:') and len(turns[i-1])>20]
        if not choices:continue
        i=choices[-1]
        selected.append((i,x['id'],c['problem'],turns))
    check(len(selected)>=12)
    for i,src,problem,turns in sorted(selected,reverse=True)[:12]:
        rows=[block('problem',problem)]+[block('t'+str(j),s)for j,s in enumerate(turns[:i])]
        j=next(k for k,t in enumerate(turns[:i]) if t.startswith('Teacher:'))
        b.add(rows,'tutor',src,src,'before_t'+str(i),
          '给旁听老师摘录两句话。用 first_teacher 和 last_student 逐字填写最早的教师发言和最近的学生发言，含角色及括号标记。',
          dict(first_teacher=turns[j],last_student=turns[i-1]),['t'+str(j),'t'+str(i-1)],
          '接着学生最后一句，用英语给出下一轮辅导。先判断这一步哪里对或错，再只问一个能推进推理的问题，别直接给出最终答案。',
          ['判断符合题意与计算','紧接学生最新推理','只问一个有帮助的问题且没有直接给答案'],turns[i])

def stories(b,root):
    used=set();picked=0
    for x in read(root/'contexts/story.jsonl'):
        c=x['context'];theme=c['theme'];edits=c['edits'];d=c['dialogue']
        if theme in used or len(d)<25 or len(edits)<8:continue
        if any([t['time'] for t in seq]!=sorted(t['time'] for t in seq) for seq in [edits,d]):continue
        options=[i for i,t in enumerate(edits[:-1]) if t['action'].startswith('delete_story_')
                 and i>=3 and t['time']<edits[i+1]['time'] and sum(u['time']<=t['time'] for u in d)>=15]
        if not options:continue
        i=options[-1];end=edits[i]['time']
        prior=next((j for j in reversed(range(i)) if edits[j]['action'].startswith('write_story_') and edits[j]['time']<end),None)
        if prior is None or any(t['time']==end and t['action'].startswith('write')for t in edits[:i]):continue
        if any(t['time']==edits[prior]['time'] and t['action'].startswith('write_story_') for t in edits[prior+1:i]):continue
        events=[(t['time'],f'chat{j:04}',t['text'])for j,t in enumerate(d) if t['time']<=end]
        events.extend((t['time'],f'edit{j:04}',t['action']) for j,t in enumerate(edits[:i+1]))
        rows=[block('theme',theme)]+[block(k,tm+' '+s) for tm,k,s in sorted(events)]
        b.add(rows,'story',sha(theme)[:16],x['id'],'through_'+end,
          '交接编辑器状态。last_delete 填最后一个 delete_story 动作名，prior_write 填其严格更早的最近一个 write_story 动作名。均逐字复制，不带时间。',
          dict(last_delete=edits[i]['action'],prior_write=edits[prior]['action']),[f'edit{i:04}',f'edit{prior:04}'],
          '用中文给协作者写续作便笺。引用两条发言编号，分别说明已商定和仍待确认的情节。结合最近删除动作提出下一步，勿推测被删原文。',
          ['引用的两处发言与解释对应','区分已定与提案，证据不足时明确说明','正确解释删除边界，续作建议可执行'])
        used.add(theme);picked+=1
        if picked==12:break
    check(picked==12,str(picked))

def memory(b,root):
    picks={'26':(92,131),'30':(39,73),'41':(68,147),'42':(98,188),'43':(72,177),
           '44':(61,118),'47':(67,149),'48':(33,185),'49':(93,152),'50':(72,154)}
    for x,r in zip(read(root/'contexts/locomo.jsonl'),read(root/'evaluator/locomo.jsonl'),strict=True):
        check(x['id']==r['id'])
        rows=[block(t['dia_id'],s['date']+' '+t['speaker']+': '+t['text'])for s in x['context'] for t in s['turns']]
        qa=[r['reference'][i]for i in picks[x['id'][-2:]]]
        ev=[t['evidence'][0] for t in qa]
        for t,k in zip(qa,ev):
            check(t['answer'].lower() in next(z['text'] for z in rows if z['id']==k).lower())
        qs=' A. '+qa[0]['question']+' B. '+qa[1]['question']
        b.add(rows,'memory',x['id'],x['id'],'all_sessions',
          'Answer these two questions. Return A and B as keys, each with the shortest verbatim English answer phrase from the conversation.'+qs,
          dict(A=qa[0]['answer'],B=qa[1]['answer']),ev,
          '请用中文分别回答下面两问，每问引用一条原话及发言 ID，注明是谁在什么时间提及。区分提及日期和事件日期。'+qs,
          ['两问均正确','两处引文及人物可核实','提及时间准确且未杜撰事件日期'],qa)

def build(root,out):
    check(sha((root/'SHA256SUMS').read_bytes())=='8f7343c9fe35d2e9c8b89d3be958c8ff311bfbeb007dc84ad2d97e1635704a28')
    for s in (root/'SHA256SUMS').read_text().splitlines():
        h,f=s.split('  ',1);check(sha((root/f).read_bytes())==h,f)
    b=Bank(out)
    for create in (engineering,packs,tutoring,stories,memory):create(b,root)
    b.finish()
if __name__=='__main__':build(*map(Path,sys.argv[1:]))
