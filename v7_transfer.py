"""Streaming transfer primitives for trusted local staging directories."""
import hashlib
import os
from pathlib import Path

def _validate_chunk(offset, data, digest, max_chunk):
    if not isinstance(data, bytes) or not data or len(data)>max_chunk:
        raise ValueError("invalid chunk size")
    if type(offset) is not int or offset<0:
        raise ValueError("invalid offset")
    if hashlib.sha256(data).hexdigest()!=digest:
        raise ValueError("chunk checksum mismatch")

def append_chunk(path, offset, data, digest, max_chunk=8*1024*1024):
    """Append a verified chunk atomically; caller serializes writes."""
    _validate_chunk(offset,data,digest,max_chunk)
    path=Path(path)
    with path.open("ab+",buffering=0) as f:
        f.seek(0,os.SEEK_END)
        if f.tell()!=offset:
            raise ValueError("offset mismatch")
        try:
            if f.write(data)!=len(data):
                raise OSError("short staging write")
            os.fsync(f.fileno())
        except OSError:
            # A failed write or sync must not advance the committed offset.
            # If rollback also fails, adapter size checks reject the transfer.
            f.truncate(offset)
            os.fsync(f.fileno())
            raise
        return f.tell()

def verify_replayed_chunk(path,offset,data,digest,committed_offset,max_chunk=8*1024*1024):
    """Accept only an already committed identical byte range; never modify it."""
    _validate_chunk(offset,data,digest,max_chunk)
    if offset+len(data)>committed_offset:
        raise ValueError("replay overlaps uncommitted bytes")
    with Path(path).open("rb") as f:
        f.seek(0,os.SEEK_END)
        if f.tell()!=committed_offset:
            raise ValueError("staging offset inconsistent")
        f.seek(offset)
        if f.read(len(data))!=data:
            raise ValueError("replay does not match committed bytes")
    return committed_offset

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
