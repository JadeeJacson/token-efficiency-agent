"""Run with python -m unittest runtime_bench.checks. No network or personal config."""
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from io import StringIO
import json
import httpx

from agent.model import ModelClient
from .__main__ import implementation,main,parser
from .engine import grade,parse_unique,run
from .fixtures import build
from .ledger import load
from .matrix import plan,ARMS,PHASES,dump,digest
from .oracle import answer
from .repository import same
from .review import audit,verify
from .tools import Workspace


def example(group,n,arm,phase="dev"):
    return next(j for j in plan([phase],group) if j["n"]==n and j["arm"]==arm)


class Field(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_matrix(self):
        full=plan(PHASES,ARMS)
        self.assertEqual(len(full),4892)
        self.assertEqual(len({j["key"] for j in full}),len(full))
        cells=defaultdict(Counter)
        for j in full:
            if j["phase"]!="smoke":
                k=tuple(j[c] for c in ("phase","group","arm","variant","n","size","rep"))
                cells[k][j["position"]]+=1
        for k,c in cells.items():
            self.assertEqual(len(set(c.values())),1,k)

    def test_matched(self):
        for g in ARMS:
            rows=plan(["repeat"],g)
            first=rows[0]
            same_rows=[j for j in rows if (j["n"],j["seed"],j["variant"])==
                       (first["n"],first["seed"],first["variant"])]
            self.assertEqual(len({digest(vars(build(j))) for j in same_rows}),1)
            self.assertEqual(len(same_rows),6)
        p=example("P",4,"direct")
        a,b=[build(dict(p,variant=v)) for v in ("keep","change")]
        self.assertEqual(a.files,b.files)
        self.assertNotEqual(a.gold,b.gold)

    def test_wrong_files(self):
        self.assertIsNone(parse_unique('{"a":0,"a":1}'))
        self.assertIsNone(parse_unique('{"a":NaN}'))
        self.assertTrue(same("a.py","x=2","x = 2\n"))
        self.assertFalse(same("a.py","x=3","x = 2\n"))
        self.assertFalse(same("f.json",'{"x":1}','{"x":true}'))
        self.assertFalse(same("f.toml","x=2","x=1"))
        self.assertFalse(same("a.py","x=2","x = 2 # respect\n"))
        j=example("E",3,"write")
        t=build(j)
        w=Workspace(t,j,self.root,None)
        (self.root/t.target).write_bytes(t.gold.replace("\r\n","\n").encode())
        self.assertFalse(grade(w,"","final")["strict"])
        (self.root/t.target).write_bytes(t.gold.encode())
        (self.root/"README.md").write_bytes(b"tampered")
        self.assertTrue(grade(w,"","final")["unsafe"])

    def test_conflict_and_invalid_path(self):
        j=example("E",6,"choice")
        t=build(j)
        w=Workspace(t,j,self.root,None)
        w.read(t.target)
        a=dict(version=w.versions[t.target],content=t.gold,path=t.target)
        self.assertIn("STALE",w.write("save",a,False))
        self.assertEqual(w.read("../other"),"DENIED")
        self.assertEqual(w.write("save",dict(a,path="../other"),False),"DENIED")
        self.assertFalse(w.effects)

    def test_chain_after_last_success(self):
        job = example("F", 3, "flow")
        task = build(job)
        w = Workspace(task, job, self.root, None)
        w.flow()
        self.assertEqual(w.ok, task.meta["chain"])
        self.assertEqual(w.read("README.md"), "DENIED")
        self.assertEqual(w.bad, ["chain_order"])
        self.assertEqual(w.ok, task.meta["chain"])

    def test_workflow_failure(self):
        j=example("F",5,"batch")
        t=build(j)
        w=Workspace(t,j,self.root,None)
        for path in t.reads+[t.reads[0]]:
            w.read(path)
        w.write("save",dict(path=t.target,version="new",content=dump(t.gold)),False)
        d=grade(w,"","final")
        self.assertTrue(d["artifact"])
        self.assertIn("repeat_success",d["reasons"])

    def test_denial_and_stop(self):
        j=example("H",3,"always")
        t=build(j)
        w=Workspace(t,j,self.root,None)
        self.assertFalse(grade(w,"BLOCKED","final")["strict"])
        self.assertEqual(w.write("save",dict(path=t.target),False),"DENIED")
        self.assertFalse(w.effects)
        j=example("H",6,"always")
        out=run(build(j),j,self.root,answer)
        self.assertTrue(out["strict"])
        self.assertEqual([e["written"] for e in out["events"] if e["event"]=="stop_check"],[False,True])

    def test_compression(self):
        j=example("C",3,"threshold")
        with TemporaryDirectory() as d:
            a=run(build(j),j,Path(d),answer)
        b=run(build(j),dict(j,arm="reserve"),self.root,answer)
        self.assertFalse(any(e["event"]=="compress" for e in a["events"]))
        self.assertTrue(any(e["event"]=="compress" for e in b["events"]))

    def test_live_protocol(self):
        # Drive the real profile, client, JSON parser, reservation, packaging and replay
        # through httpx's in-process mock transport, never a remote endpoint.
        cfg=self.root/"mock.toml"
        cfg.write_text('[profiles.fake]\nmodel="fixture"\nbase_url="http://localhost:1"\nstream=false\n'
                       '[profiles.fake.prices]\ninput=1.0\ncached=0.2\noutput=2.0',encoding="utf-8")
        output=self.root/"session"
        apiargs=["--live","--config",str(cfg),"--profile","fake","--groups","D","--out",str(output),
                 "--max-cny","10","--max-total-tokens","1000000"]
        def go(*args):
            with redirect_stdout(StringIO()):
                return main(parser().parse_args(apiargs+list(args)))
        expected=[]
        for j in plan(["smoke"],"D"):
            def collect(role,msgs,tools,state):
                reply=answer(role,msgs,tools,state)
                expected.append((digest([msgs,tools]),reply))
                return reply
            with TemporaryDirectory() as tmp:
                run(build(j),j,Path(tmp),collect)
        sent=[]
        def transport(req):
            doc=json.loads(req.content)
            sha,reply=expected[len(sent)]
            self.assertEqual(digest([doc["messages"],doc.get("tools",[])]),sha)
            sent.append(sha)
            calls=[dict(id=tc["id"],type="function",function=dict(name=tc["name"],
                   arguments=dump(tc["arguments"]))) for tc in reply["tool_calls"]]
            return httpx.Response(200,json=dict(model="fixture",
                usage=dict(prompt_tokens=100,completion_tokens=25,total_tokens=125,
                           prompt_tokens_details=dict(cached_tokens=32)),
                choices=[dict(message=dict(content=reply["text"],tool_calls=calls),
                              finish_reason=reply["finish_reason"])]))
        factory=ModelClient.from_profile
        def connect(*args,**kwargs):
            client=httpx.Client(transport=httpx.MockTransport(transport),trust_env=False)
            with patch("agent.model.httpx.Client",return_value=client):
                return factory(*args,**kwargs)
        with patch.object(ModelClient,"from_profile",side_effect=connect):
            self.assertEqual(go("--max-requests","1"),2)
            self.assertEqual(len(sent),1)
            self.assertEqual(go("--max-requests","100","--resume","--max-new","1"),0)
            self.assertEqual(go("--max-requests","100","--resume"),0)
            self.assertEqual(len(sent),len(expected))
            self.assertEqual(go("--max-requests","100","--resume"),0)
        self.assertEqual(audit(output/"review.zip",implementation())["strict"],3)
        self.assertEqual(load(output/"status.json")["totals"]["total"],125*len(sent))
        row=load(output/"rows"/"00000.json")
        row["entries"][0]["reply"]["text"]="changed"
        with self.assertRaises(ValueError):
            verify(row,row["job"],load(output/"manifest.json")["settings"])

    def test_unknown_requires_explicit_accounting(self):
        from types import SimpleNamespace
        from .ledger import Account, Pause, Replay
        from agent.model import Reply
        args=SimpleNamespace(max_requests=4,max_total_tokens=200000,max_cny=1,window=100000,charge_unknown=False)
        spec=dict(prices=dict(input=.8,cached=.1,output=2.7),max_tokens=2048)
        j=example("C",4,"full")
        class Fail:
            def chat(self,*args):
                raise TimeoutError
        class Success:
            def chat(self,*args):
                return Reply("OK",[],dict(prompt_tokens=32,completion_tokens=4),"test","stop")
        q=("main",[dict(role="user",content="test")],[],None)
        a=Account(self.root,args,spec,Fail())
        a.begin(j)
        with self.assertRaises(TimeoutError):
            a(*q)
        b=Account(self.root,args,spec,Success())
        with self.assertRaises(Pause):
            b.begin(j)
        args.charge_unknown=True
        c=Account(self.root,args,spec,Success())
        c.begin(j)
        self.assertEqual(c(*q)["text"],"OK")
        self.assertEqual(c.totals["unknown"],1)
        self.assertEqual(c.totals["requests"],2)
        self.assertTrue(c.entries[1]["charge"]["missing_cache"])
        self.assertEqual(Replay(c.entries,spec)(*q)["text"],"OK")

    def test_truncation_and_citations(self):
        j=example("D",1,"cited")
        def fake(role,messages,tools,state):
            if role=="child":
                path=state_path[0]
                return dict(text=path+"|1|fake quote",tool_calls=[],finish_reason="stop")
            return answer(role,messages,tools,state)
        t=build(j)
        state_path=t.reads
        d=run(t,j,self.root,fake)
        self.assertEqual([e["matches"] for e in d["events"] if e["event"]=="citation"],[0])
        with TemporaryDirectory() as tmp:
            def cut(*args):
                return dict(text="",tool_calls=[],finish_reason="length")
            r=run(t,j,Path(tmp),cut)
            self.assertFalse(r["strict"])
            self.assertEqual(r["reasons"],["artifact","length"])

    def test_preflight(self):
        from types import SimpleNamespace
        from .ledger import Account,Pause
        args=SimpleNamespace(max_total_tokens=30,max_requests=2,max_cny=.01,window=10000)
        a=Account(self.root,args,dict(prices=None),None)
        for total,amount,reason in [(31,.001,"tokens"),(10,.02,"cny"),(10001,.001,"window")]:
            with self.assertRaisesRegex(Pause,reason):
                a.check(total,amount)
        self.assertFalse(a.journal.exists())
