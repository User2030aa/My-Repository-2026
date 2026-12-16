"""Local exchange manifests; transport and consent enforced by caller."""
from pathlib import Path
import hashlib
import json

def manifest(path, sender, recipient, classification="public"):
    if {sender,recipient}!={"chatgpt","claude"}:
        raise ValueError("invalid exchange endpoints")
    if classification not in {"public","synthetic"}:
        raise ValueError("classification not allowed")
    p=Path(path)
    h=hashlib.sha256()
    size=0
    with p.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            size+=len(chunk)
            h.update(chunk)
    return {"version":1,"filename":p.name,"size":size,"sha256":h.hexdigest(),
            "sender":sender,"recipient":recipient,"classification":classification}

def validate(path, metadata):
    expected=manifest(path,metadata["sender"],metadata["recipient"],metadata["classification"])
    return expected==metadata

def serialize(metadata):
    return json.dumps(metadata,sort_keys=True,ensure_ascii=False)
