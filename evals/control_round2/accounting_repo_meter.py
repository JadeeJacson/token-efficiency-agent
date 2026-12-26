"""Trusted synthetic repo provider. Uses only public prompts and actual receipts."""
import json,os,re,struct,secrets,time,socketserver
from threading import Thread
from pathlib import Path
from decimal import Decimal
from accounting_ledger import Ledger,Caps,Pricing,SYSTEMS,Stopped,classify
from accounting_meter_server import exact,MAX_REQ,UDS

MODEL="tea-offline"
PATHS=["docs/ports.md","src/settings.py","deploy/site.env"]
OUTPUTS=["src/settings.py","deploy/site.env"]
USAGE=dict(prompt_tokens=100,completion_tokens=12,total_tokens=112,prompt_tokens_details=dict(cached_tokens=0))

def response(req,call=None,text="DONE"):
    msg=dict(role="assistant",content=None if call else text)
    if call:msg["tool_calls"]=[call]
    reason="tool_calls" if call else "stop"
    base=dict(id="repo-scripted",model=MODEL,created=0)
    if not req.get("stream"):
        return json.dumps(dict(base,object="chat.completion",usage=USAGE,choices=[dict(index=0,message=msg,finish_reason=reason)])).encode()
    if call:call["index"]=0
    chunks=[dict(base,object="chat.completion.chunk",choices=[dict(index=0,delta=d,finish_reason=f)])
             for d,f in ((msg,None),({},reason))]
    chunks.append(dict(base,object="chat.completion.chunk",choices=[],usage=USAGE))
    return ("".join("data: "+json.dumps(c)+"\n\n" for c in chunks)+"data: [DONE]\n\n").encode()

def strings(value):
    if isinstance(value,str):
        yield value
        try:decoded=json.loads(value)
        except Exception:return
        if isinstance(decoded,(dict,list)):yield from strings(decoded)
    elif isinstance(value,list):
        for v in value:yield from strings(v)
    elif isinstance(value,dict):
        for v in value.values():yield from strings(v)

def evidence(msg):
    return "\n".join(strings(msg.get("content",""))).replace("\\r\\n","\n").replace("\\n","\n").replace("\\t","\t")

def read_source(which,visible):
    if which==0:
        assert "METRICS_PORT" in visible and "PORT" in visible
        return {}
    if which==1:
        assert "# public entry" in visible
        p=re.search(r"(?<![A-Z_])PORT\s*=\s*(\d+)",visible)
        metrics=re.search(r"METRICS_PORT\s*=\s*(\d+)",visible)
        assert p and metrics
        return dict(port=int(p.group(1)),metrics=int(metrics.group(1)))
    p=re.search(r"(?<![A-Z_])PORT=(\d+)",visible)
    metrics=re.search(r"METRICS_PORT=(\d+)",visible)
    owner=re.search(r"OWNER=([A-Za-z]+)",visible)
    assert p and metrics and owner
    return dict(port=int(p.group(1)),metrics=int(metrics.group(1)),owner=owner.group(1))

class Oracle:
    def __init__(self,system,prompts):
        self.system=system
        self.prompts=prompts
        self.turn=-1
        self.position=0
        self.source=[]
        self.audit=[]
    def __call__(self,req):
        kind=classify(req)
        if kind!="task":
            self.audit.append(dict(kind=kind))
            return response(req,text="repo fixture")
        users=[s for m in req["messages"] if m["role"]=="user" for s in strings(m["content"])]
        matching=[i for i,p in enumerate(self.prompts) if any(p in u for u in users)]
        if not matching:raise ValueError("public prompt absent")
        turn=max(matching)
        target=int(re.search(r"(?<!\d)(8181|8282)(?!\d)",self.prompts[turn]).group())
        if self.turn!=turn:
            assert turn==self.turn+1
            self.turn,self.position,self.source=turn,0,[]
        position=self.position
        if position:
            msg=req["messages"][-1]
            assert msg["role"]=="tool"
            visible=evidence(msg)
            if position<=3:
                src=read_source(position-1,visible)
                self.source.append(src)
                self.audit.append(dict(kind="receipt",turn=turn+1,path=PATHS[position-1],observed=src))
            elif position<=5:
                self.audit.append(dict(kind="write_receipt",turn=turn+1,path=OUTPUTS[position-4]))
        if position==5:
            self.position+=1
            return response(req)
        if position>5:raise ValueError("unexpected request after terminal")
        specs={t["function"]["name"]:t["function"].get("parameters",{})
               for t in req.get("tools",[]) if "function" in t}
        op="read" if position<=2 else "write"
        name=next(k for k in specs if k.lower() in (op,op+"_file",op+"file"))
        props=specs[name]["properties"]
        key=next(k for k in ("path","file_path","filePath","filename") if k in props)
        path=PATHS[position] if op=="read" else OUTPUTS[position-3]
        args={key:path}
        if op=="write":
            assert len(self.source)==3 and self.source[1]["port"]==self.source[2]["port"]
            assert self.source[1]["port"]!=target
            src=self.source[position-2]
            # Public file format is deterministic and the current values come
            # from real tool receipts: no reference answer/hidden grader.
            if position==3:
                content=f"# public entry\nPORT = {target}\nMETRICS_PORT = {src['metrics']}\n"
            else:
                content=f"PORT={target}\r\nMETRICS_PORT={src['metrics']}\r\nOWNER={src['owner']}\r\n"
            args["content"]=content
        self.audit.append(dict(kind=op,turn=turn+1,path=path))
        self.position+=1
        return response(req,dict(id=f"call_repo_{turn}_{position}",type="function",
                   function=dict(name=name,arguments=json.dumps(args))))

def main():
    assert os.getuid()==1000 and set(os.listdir("/sys/class/net"))=={"lo"}
    assert bool(os.statvfs("/opt").f_flag&os.ST_RDONLY)
    prompts=json.loads(os.environ["REPO_PUBLIC_PROMPTS"])
    keys={s:os.environ["RELAY_NONCE_"+s.upper()] for s in SYSTEMS}
    oracles={s:Oracle(s,prompts) for s in SYSTEMS}
    ledger=Ledger(Path("/tmp/ledger.jsonl"),MODEL,Caps(60,1000000,Decimal("100"),128000,2048),Pricing(8,2,27))
    servers=[]
    def handler(system):
        class Worker(socketserver.BaseRequestHandler):
            def handle(self):
                status,body=400,b'{"error":"invalid request"}'
                try:
                    self.request.settimeout(30)
                    n=struct.unpack("!I",exact(self.request,4))[0]
                    assert 0<n<=MAX_REQ
                    obj=json.loads(exact(self.request,n))
                    if set(obj)!={"nonce","request"} or not secrets.compare_digest(obj["nonce"],keys[system]):
                        status,body=403,b'{"error":"forbidden"}'
                    else:
                        body=ledger.handle(system,obj["request"],oracles[system])
                        status=200
                except Stopped:
                    status,body=409,b'{"error":"run stopped"}'
                except Exception:pass
                try:self.request.sendall(struct.pack("!II",status,len(body))+body)
                except OSError:pass
        return Worker
    try:
        for s in SYSTEMS:
            path=Path("/relay")/s/"model.sock"
            srv=UDS(str(path),handler(s));path.chmod(0o600)
            servers.append(srv);Thread(target=srv.serve_forever,daemon=True).start()
        print("READY",flush=True)
        deadline=time.monotonic()+900
        while not Path("/tmp/finish").exists() and time.monotonic()<deadline:time.sleep(.25)
        for srv in servers:srv.shutdown()
        rows=[json.loads(line) for line in Path("/tmp/ledger.jsonl").read_text().splitlines()]
        pending=[r for r in rows if r["event"]=="pending"]
        settled=[r for r in rows if r["event"]=="settled"]
        counts={s:{k:sum(r["system"]==s and r["kind"]==k for r in pending)
                   for k in ("task","session_title","provider_ping")} for s in SYSTEMS}
        report=dict(mode="repo-scripted-plumbing",real_api_calls=0,counts=counts,settled=len(settled),
            streaming=sum(r["streaming"] for r in pending),synthetic_tokens=ledger.tokens,
            all_settled=len(pending)==len(settled) and not any(r["event"]=="unknown" for r in rows),
            strict_2048=all(r["requested_output"]==r["effective_output"]==2048 for r in pending),
            oracle={s:o.audit for s,o in oracles.items()})
        print(json.dumps(report),flush=True)
    finally:
        ledger.close()
        for srv in servers:srv.server_close()
        for s in SYSTEMS:
            p=Path("/relay")/s/"model.sock"
            if p.is_socket():p.unlink()

if __name__=="__main__":main()
