"""Contestant wrapper for one self-built trial, no upstream credential."""
import json,os,sys,subprocess,socket,struct
from decimal import Decimal
from pathlib import Path
import probe

def main():
    cfg=json.loads(os.environ["TRIAL_PUBLIC_CONFIG"])
    kind=cfg["kind"]
    # Model is public metadata from host; only private socket can reach meter.
    probe.MODEL=cfg["model"]
    if kind=="repo":
        import accounting_repo_contestant as fixture
    elif kind=="pack":
        import accounting_pack_client as fixture
    else:
        os.environ["ARTIFACT_KIND"]=kind
        import accounting_artifact_contestant as fixture
    if sys.argv[1]=="serve":
        import accounting_meter_client as relay
        def exchange(req,nonce):
            body=json.dumps(dict(nonce=nonce,request=req)).encode()
            if len(body)>relay.MAX_REQ:raise ValueError("request limit")
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(120)
                sock.connect(relay.SOCKET)
                sock.sendall(struct.pack("!I",len(body))+body)
                status,length=struct.unpack("!II",relay.exact(sock,8))
                if length>8*1024*1024:raise ValueError("response limit")
                return status,relay.exact(sock,length)
        relay.exchange=exchange
        fixture.serve()
        return
    system=sys.argv[2];turn=int(sys.argv[3])
    def run(*cmd):
        cmd=list(cmd)
        if cmd[:3]==["python","-m","control.headless"]:
            for flag,value in (("--max-requests",cfg["max_requests"]),("--max-total-tokens",cfg["max_total_tokens"]),
                               ("--max-cny",cfg["max_cost"])):
                cmd[cmd.index(flag)+1]=str(value)
            cmd.extend(["--window","128000"])
            # Same authorized provider prices for internal TEA cap; only local
            # dummy key remains in the profile, never operator's API key.
            prices=", ".join(k+" = "+str(Decimal(cfg["prices"][k])) for k in ("input","cached","output"))
            (probe.HOME/"offline.toml").write_text(f"""[profiles.stub]
base_url = "{probe.URL}"
model = "{probe.MODEL}"
api_key_env = "TEA_MOCK_KEY"
prices = {{ {prices} }}
""")
        p=subprocess.run(cmd,cwd=probe.ROOT,text=True,capture_output=True,timeout=cfg["trial_timeout"])
        if p.returncode:raise RuntimeError("CLI failed")
        return p.stdout
    probe.run=run
    try:
        result=fixture.turn(system,turn,json.load(sys.stdin))
        print(json.dumps(result),flush=True)
    except Exception as e:
        print(json.dumps(dict(error=type(e).__name__)),flush=True)
        raise SystemExit(1)

if __name__=="__main__":main()
