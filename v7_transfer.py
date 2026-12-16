"""Streaming transfer primitives for trusted local staging directories."""
import hashlib
import os
from pathlib import Path

def append_chunk(path, offset, data, digest, max_chunk=8*1024*1024):
    """Append a verified chunk; caller must serialize writes per transfer."""
    if not isinstance(data, bytes) or not data or len(data)>max_chunk:
        raise ValueError("invalid chunk size")
    if not isinstance(offset,int) or offset<0:
        raise ValueError("invalid offset")
    if hashlib.sha256(data).hexdigest()!=digest:
        raise ValueError("chunk checksum mismatch")
    path=Path(path)
    with path.open("ab+") as f:
        f.seek(0,os.SEEK_END)
        if f.tell()!=offset:
            raise ValueError("offset mismatch")
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        return f.tell()

def resume_offset(path):
    path=Path(path)
    return path.stat().st_size if path.exists() else 0

def verify_transfer(path, expected_size, expected_sha256):
    h=hashlib.sha256()
    size=0
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):
            size+=len(block)
            h.update(block)
    return size==expected_size and h.hexdigest()==expected_sha256
