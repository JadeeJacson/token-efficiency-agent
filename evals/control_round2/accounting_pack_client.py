"""Generic authored public case participant; no private case/scorer arguments."""
import base64
import json
import os
from pathlib import Path
from http.server import ThreadingHTTPServer
import probe
import accounting_meter_client as base
from accounting_public_paths import safe_rel,paths

def serve():
    assert os.getuid()==1000 and set(os.listdir("/sys/class/net"))=={"lo"}
    assert os.statvfs("/opt").f_flag&os.ST_RDONLY and os.statvfs("/relay").f_flag&os.ST_RDONLY
    assert sorted(os.listdir("/relay"))==["model.sock"] and Path(base.SOCKET).is_socket()
    assert not any(Path(p).exists() for p in ("/journal","/tmp/ledger.jsonl","/opt/accounting_live_meter.py",
            "/opt/accounting_pack_adapter.py","/opt/tea/eval-runs","/opt/tea/field-traces","/opt/tea/.env",
            "/var/run/docker.sock","/opt/field_artifacts.py"))
    assert not any(any(x in k.upper() for x in ("API_KEY","TOKEN","SECRET","PASSWORD","CREDENTIAL"))
                   for k in os.environ)
    assert base.exchange(dict(model=probe.MODEL,messages=[dict(role="user",content="ping")]),"bad")[0]==403
    with ThreadingHTTPServer(("127.0.0.1",18765),base.Handler) as srv:
        print("READY",flush=True);srv.serve_forever()

def set_env():
    os.environ.update(TEA_MOCK_KEY="offline-only",PI_CODING_AGENT_DIR=str(probe.HOME/"pi"),
                      DSH_HOME=str(probe.HOME/"dsh"),MINIMAX_DATA_DIR=str(probe.HOME/"mm"),
                      NO_COLOR="1",CI="true",PI_SKIP_VERSION_CHECK="1")

def turn(system,n,payload):
    assert set(payload)=={"prompt","allowed_paths","files"}
    prompt=payload["prompt"];assert isinstance(prompt,str) and 0<len(prompt)<=60000
    allowed=paths(payload["allowed_paths"])
    files=payload["files"];paths(files)
    if n==0:probe.ROOT.mkdir();probe.HOME.mkdir()
    for k,v in files.items():
        p=probe.ROOT/safe_rel(k)
        assert p.resolve().is_relative_to(probe.ROOT.resolve()) and not p.is_symlink()
        b=base64.b64decode(v,validate=True);assert len(b)<=1024*1024
        p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
    if n==0:base.configured_prepare(system)
    else:set_env()
    if system=="tea":
        run=probe.run
        def guarded(*cmd):
            cmd=list(cmd)
            pos=cmd.index("--allow-write")
            assert cmd[pos+1]=="result.txt"
            cmd[pos:pos+2]=[x for p in allowed for x in ("--allow-write",p)]
            if n:cmd.extend(["--max-tokens","2048"])
            return run(*cmd)
        probe.run=guarded
    probe.PROMPTS=[prompt]*(n+1)
    if n>1 and system=="tea":
        run=probe.run
        def resume_latest(*cmd):
            cmd=list(cmd)
            if "--resume" in cmd:
                receipt=json.loads((probe.HOME/f"turn{n-1}/receipt.json").read_text())
                cmd[cmd.index("--resume")+1]=str(probe.HOME/f"turn{n-1}"/receipt["session"])
            return run(*cmd)
        probe.run=resume_latest
    raw=probe.launch(system,n)
    out={};dirs=[];total=0
    for p in probe.ROOT.rglob("*"):
        assert not p.is_symlink()
        name=safe_rel(p.relative_to(probe.ROOT).as_posix())
        if p.is_dir():dirs.append(name);continue
        assert p.is_file() and p.stat().st_size<=1024*1024
        b=p.read_bytes();total+=len(b)
        assert total<=8*1024*1024 and len(out)<256
        out[name]=base64.b64encode(b).decode()
    paths(out);paths(dirs)
    return dict(files=out,dirs=sorted(dirs),terminal_done="DONE" in raw)
