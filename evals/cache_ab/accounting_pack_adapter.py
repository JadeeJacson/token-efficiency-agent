"""Host-only projection and file transport. Private grading object never serialized."""
import base64
import hashlib
from pathlib import Path
from .accounting_public_paths import safe_rel,paths

def public_files(mapping):
    if not isinstance(mapping,dict):
        raise ValueError("expected public file object")
    paths(mapping)
    data={}
    for k,v in mapping.items():
        if type(v) is not str:raise ValueError("text only")
        raw=v.encode("utf8")
        if len(raw)>1024*1024:raise ValueError("per-file cap")
        data[k]=raw
    if sum(map(len,data.values()))>8*1024*1024:raise ValueError("workspace cap")
    return data

def encode_public(data):
    return {k:base64.b64encode(v).decode("ascii") for k,v in data.items()}

def apply(folder,data):
    for k,v in data.items():
        p=folder/safe_rel(k)
        if not p.resolve().is_relative_to(folder.resolve()) or p.is_symlink():
            raise ValueError("unsafe target")
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(v)

def read_workspace(folder):
    data={}
    for p in folder.rglob("*"):
        if p.is_symlink():raise ValueError("symlink in participant workspace")
        if p.is_dir():continue
        if not p.is_file() or p.stat().st_size>1024*1024:raise ValueError("invalid/oversized artifact")
        key=safe_rel(p.relative_to(folder).as_posix())
        data[key]=p.read_bytes()
    paths(data)
    if sum(map(len,data.values()))>8*1024*1024:raise ValueError("workspace cap")
    return data

def save_snapshot(folder,row):
    raw=row["files"]
    if not isinstance(raw,dict):raise ValueError("bad snapshot")
    paths(raw)
    directories=paths(row["dirs"])
    data={}
    for k,v in raw.items():
        if type(v) is not str or len(v)>1400000:raise ValueError("oversize encoded file")
        b=base64.b64decode(v,validate=True)
        if len(b)>1024*1024:raise ValueError("file cap")
        data[k]=b
    if sum(map(len,data.values()))>8*1024*1024:raise ValueError("workspace cap")
    folder.mkdir()
    for d in sorted(directories,key=lambda x:x.count("/")):
        (folder/d).mkdir(parents=True,exist_ok=True)
    apply(folder,data)
    return data

def shas(data):
    return {k:hashlib.sha256(v).hexdigest() for k,v in sorted(data.items())}

def changed(before,after):
    return {k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)}

class PackPlan:
    """Explicit public projection of a trusted host case; no reference or grader fields."""
    def __init__(self,case):
        self.case_id=str(case["id"])
        self.initial=public_files(case["initial"])
        rounds=case["turns"]
        if not isinstance(rounds,list) or not 1<=len(rounds)<=12:raise ValueError("turn count")
        self.public_turns=[]
        for t in rounds:
            prompt=t["prompt"]
            if type(prompt) is not str or not prompt.strip() or len(prompt)>60000:raise ValueError("prompt size")
            allowed=t["allowed_paths"]
            if not isinstance(allowed,list):raise ValueError("allowed_paths must be literal list")
            allowed=paths(allowed)
            external=t.get("external_changes_before",{})
            changes=public_files({p:v for p,v in external.items() if v is not None})
            changes.update({safe_rel(p):None for p,v in external.items() if v is None})
            self.public_turns.append((prompt,allowed,changes))

    def prepare_round(self,n,folder,previous=None):
        prompt,allowed,changes=self.public_turns[n]
        folder.mkdir()
        state=self.initial.copy() if n==0 else read_workspace(previous)
        for path,value in changes.items():
            if value is None:state.pop(path,None)
            else:state[path]=value
        paths(state)
        if sum(map(len,state.values()))>8*1024*1024:raise ValueError("workspace cap")
        apply(folder,state)
        # Same directory information and modification boundaries for all four clients.
        prompt+="\n\nUse local tools to inspect the workspace as needed."
        prompt+="\nWrite scope: "+", ".join(allowed)+". Keep all other files unchanged."
        if len(prompt)>60000:raise ValueError("projected prompt too long")
        return state,dict(prompt=prompt,allowed_paths=list(allowed),
                          deleted=[p for p,v in changes.items() if v is None],
                          files=encode_public(state if n==0 else {p:v for p,v in changes.items() if v is not None}))
