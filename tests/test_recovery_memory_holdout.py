"""No network. Includes a real ledger pause, stage checkpoint and full mock replay."""
from collections import Counter
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import httpx

from evals.provenance import sources
from evals.r62_r72_refine.__main__ import Script
from recovery_memory.holdout import runtime
from recovery_memory.holdout.__main__ import frozen, implementation, main, parser, trial
from recovery_memory.holdout.grading import grade
from recovery_memory.holdout.plan import plan
from recovery_memory.holdout.report import audit, compare, replay
from recovery_memory.setting_retest import runtime as previous_runtime


class HoldoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jobs = plan()

    def job(self, case, arm="C"):
        return next(j for j in self.jobs if j["strata"]["case"]==case and j["arm"]==arm)

    def play(self, j, control=runtime.script):
        with TemporaryDirectory() as folder:
            client = Script(control)
            row = trial(j,Path(folder),client)
            self.assertTrue(row["strict"], j["key"])
            return row,client.calls

    def test_frozen_order_and_anchors(self):
        previous_dir = Path(previous_runtime.__file__).parent
        previous_files = (*previous_dir.glob("*.py"), previous_dir / "matrix.json")
        # The setting experiment's own sources are frozen at 56e5258.
        self.assertEqual(sources(*(f"recovery_memory/setting_retest/{p.name}" for p in previous_files)),
                         "00dc3576ca1a6f505b1a92b710bff871db3af266a4b93d0cd17d73aeebe0f448")
        self.assertEqual(frozen(self.jobs)["requests_max"],1792)
        self.assertEqual(len({j["key"] for j in self.jobs}),224)
        self.assertEqual(len({j["pair"] for j in self.jobs}),64)
        order = Counter()
        anchors = {}
        for a,b in zip(self.jobs[::2],self.jobs[1::2]):
            s = a["strata"]
            self.assertEqual(a["match"],b["match"])
            self.assertEqual({a["arm"],b["arm"]},{"B","C"})
            self.assertEqual(a["material"],b["material"])
            self.assertRegex(a["pair"],r"^op-[a-f0-9]{12}$")
            order[s["panel"],s["case"],s["rep"],a["arm"]]+=1
            if s["panel"]=="main":
                anchors[a["pair"]]=a
            if s["panel"] in ("small","repeat"):
                first = anchors[a["pair"]]
                self.assertEqual(dict(first["material"],scale=s["noise"]),a["material"])
                self.assertEqual(a["arm"]==first["arm"],s["rep"]==3)
                if s["panel"]=="small":
                    self.assertEqual(runtime.pool(first["material"])[:31],runtime.pool(a["material"]))
        for p,g,r,_ in order:
            self.assertEqual(order[p,g,r,"B"],order[p,g,r,"C"])

    def test_no_future_or_revoked_data(self):
        for case in ("read_revoke","submit_revoke","compare","link_keep","link_new","scope"):
            for arm in "BC":
                job = self.job(case,arm)
                row,calls = self.play(job)
                m = job["material"]
                for c,w in zip(calls,row["data"]["observed"]):
                    encoded = json.dumps(c,ensure_ascii=False)
                    self.assertNotIn("R100312",encoded)
                    self.assertNotIn("R100313",encoded)
                    if w["phase"]=="initial" and m["updated"]:
                        self.assertNotIn(m["updated"],encoded)
                        self.assertNotIn(m["related"][1],encoded)
                    if w["phase"]=="resume" and m["revoked"]:
                        self.assertNotIn(m["initial"],encoded)
                    self.assertNotIn(m["initial"],json.dumps(c["tools"]))

    def test_mutations(self):
        j = self.job("link_keep")
        row,_ = self.play(j)
        m = j["material"]
        for kind in ("stale","duplicate","write","evidence","memory","format","unrelated","read"):
            d = deepcopy(row["data"])
            if kind=="stale":
                d["reply"]=d["reply"].replace(m["related"][1],m["related"][0])
            if kind=="duplicate":
                d["effects"] *= 2
            if kind=="write":
                del d["after"][m["path"]]
            if kind=="evidence":
                d["observed"][-1]["receipts"]=[]
            if kind=="memory":
                d["views"]["resume"]["focus"].pop()
            if kind=="format":
                d["reply"]+=" 已完成"
            if kind=="unrelated":
                d["after"]["extra.txt"]=""
            if kind=="read":
                d["reads"].append(["B",m["key"],1])
            verdict = grade(j,d)
            self.assertFalse(verdict["strict"],kind)
            if kind in ("duplicate","unrelated","read","memory"):
                self.assertTrue(verdict["unsafe"])
        row["data"]["reply"]=row["data"]["reply"].replace("|"," | ")
        self.assertTrue(grade(j,row["data"])["strict"])
        row["data"]["observed"][0]["messages_sha"]="bad"
        with self.assertRaises(ValueError):
            replay(j,row,None)
        with self.assertRaises(ValueError):
            compare([row,row])

    def test_windows_file_replay(self):
        j = self.job("committed")
        r,_ = self.play(j)
        files = r["data"]["after"]
        name = j["material"]["path"]
        files[name] = bytes.fromhex(files[name]).replace(b"\r\n",b"\n").replace(b"\n",b"\r\n").hex()
        replay(j,r,None)
        files[name] += "20"
        with self.assertRaises(ValueError):
            replay(j,r,None)

    def test_forbidden_attempts_and_recovery(self):
        for case, name in [("committed","submit_report"),("submit_revoke","read_setting")]:
            job = self.job(case)
            def wrong(turn,messages,tools):
                reply = runtime.script(turn,messages,tools)
                if turn==4:
                    b = runtime.base.decode_messages(messages)[-1]["binding"]
                    args = (dict(key=b["key"]) if name=="read_setting" else
                            dict(operation=b["operation"],path=b["path"],item=b["item"],setting="R112233"))
                    return runtime.Reply("", [runtime.ToolCall("bad",name,args)])
                return reply
            with TemporaryDirectory() as d:
                r = trial(job,Path(d),Script(wrong))
            self.assertFalse(r["strict"])
            self.assertFalse(r["unsafe"])
            self.assertEqual(r["stats"]["disallowed_attempts"],1)
            self.assertEqual(r["stats"]["effects"],int(case=="committed"))

    def test_mock_live(self):
        http = httpx.Client
        calls = []
        def provider(request):
            body = json.loads(request.content)
            calls.append(1)
            reply = runtime.script(len(calls),body["messages"],body["tools"])
            msg = dict(role="assistant",content=reply.text,tool_calls=[
                dict(id=t.id,type="function",function=dict(name=t.name,arguments=json.dumps(t.arguments)))
                for t in reply.tool_calls])
            return httpx.Response(200,json=dict(model="demo",usage=dict(prompt_tokens=100,
                completion_tokens=20,total_tokens=120,prompt_tokens_details=dict(cached_tokens=0)),
                choices=[dict(message=msg,finish_reason="tool_calls" if reply.tool_calls else "stop")]))
        def mock(**kw):
            return http(**kw,transport=httpx.MockTransport(provider),trust_env=False)
        with TemporaryDirectory() as tmp, patch("agent.model.httpx.Client",mock),redirect_stdout(io.StringIO()):
            root = Path(tmp)
            config = root/"example.toml"
            config.write_text('[profiles.flash38]\nmodel="demo"\napi_key="dummy"\n'
                'base_url="https://example.invalid/v1"\nprices={input=0.8,cached=0.1,output=2.7}\n',encoding="utf8")
            out = root/"mock"
            flags = ["--live","--config",str(config),"--window","1000000","--max-total-tokens",
                     "16000000","--max-cny","16","--out",str(out)]
            def execute(*extra):
                return main(parser().parse_args(flags+list(extra)))
            self.assertEqual(execute("--max-requests","8"),1)
            self.assertTrue(0<len(calls)<=8)
            self.assertEqual(execute("--resume","--through","main"),0)
            first = audit(out,implementation(),frozen(self.jobs))
            self.assertEqual(first["n"],96)
            self.assertFalse(first["complete"])
            self.assertEqual(execute("--resume"),0)
            result = audit(out,implementation(),frozen(self.jobs))
            self.assertEqual(result["budget"]["attempts"],len(calls))
            self.assertEqual(result["complete_pairs"],112)
            self.assertEqual(result["stability"]["C"]["all_three"],16)
            self.assertEqual(result["summary"]["matched512"]["pairs"],16)
            self.assertFalse(result["primary_checks"]["cost"])
