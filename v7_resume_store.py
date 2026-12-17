"""Opt-in, local-only synthetic staging journal. No network or credential storage."""
import hashlib
import json
import os
import re
import time
from pathlib import Path

REF=re.compile(r"[A-Za-z0-9_-]{43}\Z")
SHA=re.compile(r"[0-9a-f]{64}\Z")

class ResumeStore:
    def __init__(self,root,ttl,quota,max_transfers):
        self.root=Path(root).expanduser().absolute()
        if self.root.is_symlink():raise ValueError("Unsafe local staging directory")
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if os.name!="nt" and self.root.stat().st_mode & 0o077:
            raise ValueError("Local staging directory must be owner-only (0700)")
        self.ttl,self.quota,self.max_transfers=ttl,quota,max_transfers
        lock_path=self.root/".v7-owner-lock"
        if lock_path.is_symlink():raise ValueError("Unsafe staging lock")
        self.lock=lock_path.open("a+b")
        if os.name=="nt":
            import msvcrt
            if self.lock.tell()==0:self.lock.write(b"\0");self.lock.flush()
            self.lock.seek(0);msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(self.lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    def close(self):
        self.lock.close()
    def path(self,ref):
        if not REF.fullmatch(ref):raise ValueError("Invalid local transfer reference")
        return self.root/(ref+".part")
    def _meta(self,ref):return self.root/(ref+".json")
    def remove(self,ref):
        self._meta(ref).unlink(missing_ok=True)
        self.path(ref).unlink(missing_ok=True)
    def save(self,ref,t):
        if t["scope"]!="synthetic":raise ValueError("Only synthetic local staging can be journaled")
        expires=time.time()+max(0,min(self.ttl,t["expiry"]-time.monotonic()))
        data={"version":1,"size":t["size"],"sha":t["sha"],"offset":t["offset"],
              "expires":expires,"prefix_sha":t["_prefix"].hexdigest()}
        tmp=self.root/(ref+".tmp")
        if tmp.is_symlink() or self._meta(ref).is_symlink():raise ValueError("Unsafe staging journal")
        with tmp.open("w",encoding="utf-8") as f:
            f.write(json.dumps(data,separators=(",",":")));f.flush();os.fsync(f.fileno())
        os.replace(tmp,self._meta(ref))
    def restore(self):
        tasks={};reserved=0
        now=time.time()
        for meta in sorted(self.root.glob("*.json")):
            ref=meta.stem
            if not REF.fullmatch(ref):continue
            p=self.path(ref)
            try:
                if meta.is_symlink() or p.is_symlink() or meta.stat().st_size>1024:raise ValueError()
                x=json.loads(meta.read_text(encoding="utf-8"))
                size,offset,exp=x["size"],x["offset"],x["expires"]
                if (x["version"]!=1 or type(size)!=int or type(offset)!=int or
                    not 0<=offset<=size<=self.quota or not SHA.fullmatch(x["sha"]) or
                    not SHA.fullmatch(x["prefix_sha"]) or not now<exp<=now+self.ttl+2 or
                    len(tasks)>=self.max_transfers or reserved+size>self.quota or p.stat().st_size<offset):
                    raise ValueError()
                h=hashlib.sha256();remaining=offset
                with p.open("rb+") as f:
                    while remaining:
                        b=f.read(min(remaining,1024*1024))
                        if not b:raise ValueError()
                        h.update(b);remaining-=len(b)
                    if h.hexdigest()!=x["prefix_sha"]:raise ValueError()
                    # Bytes written before a crash but not journaled are not committed.
                    if p.stat().st_size!=offset:
                        f.truncate(offset);f.flush();os.fsync(f.fileno())
                tasks[ref]={"path":p,"size":size,"sha":x["sha"],"offset":offset,
                            "verified":False,"expiry":time.monotonic()+min(self.ttl,exp-now),
                            "scope":"synthetic","_prefix":h}
                reserved+=size
            except (OSError,ValueError,KeyError,TypeError,ArithmeticError):
                self.remove(ref)
        # Only files in this store's own namespace are cleaned.
        for p in [*self.root.glob("*.part"),*self.root.glob("*.tmp")]:
            if REF.fullmatch(p.stem) and (p.suffix==".tmp" or p.stem not in tasks):
                p.unlink(missing_ok=True)
        return tasks
