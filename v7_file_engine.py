"""Local-only streaming inspection; never uploads or executes file contents."""
import csv
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from decimal import Decimal, InvalidOperation, getcontext

STREAM_FORMATS = frozenset(("csv", "tsv", "txt", "md"))
STREAM_MAX_BYTES = 32 * 1024 * 1024
STREAM_MAX_LINE = 65536
STREAM_MAX_CELLS = 2_000_000
STREAM_NUMBER = re.compile(r"[+-]?[0-9]{1,14}(?:\.[0-9]{1,8})?\Z")

def stream_summary(binary, format):
    """Bounded-memory UTF-8 text or single-record-per-line tabular summary."""
    digest = hashlib.sha256()
    size = 0
    # Buffered binary wrapper counts every byte before text decoding.
    class Meter(io.RawIOBase):
        def readable(self): return True
        def readinto(self, buf):
            nonlocal size
            n = binary.readinto(buf)
            if n:
                size += n
                if size > STREAM_MAX_BYTES:
                    raise ValueError("stream byte limit")
                digest.update(memoryview(buf)[:n])
            return n
    source = io.TextIOWrapper(io.BufferedReader(Meter()), encoding="utf-8-sig", newline="")
    if format in ("txt", "md"):
        characters = words = lines = 0
        in_word = False
        excerpt = ""
        last = ""
        # Read fixed-size character blocks, including arbitrarily long lines.
        while block := source.read(32768):
            characters += len(block)
            if len(excerpt) < 2500:
                excerpt += block[:2500-len(excerpt)]
            for char in block:
                if char == "\n" or (last == "\r" and char != "\n"):
                    lines += 1
                if char.isspace():
                    in_word = False
                elif not in_word:
                    words += 1
                    in_word = True
                last = char
        if last and last != "\n":
            lines += 1
        analysis = {"characters": characters, "lines": lines, "words": words,
                    "excerpt": excerpt, "excerpt_truncated": characters > len(excerpt)}
    elif format in ("csv", "tsv"):
        first = []
        width = rows = cells = 0
        counts = []
        nonempty = []
        sums = []
        while line := source.readline(STREAM_MAX_LINE+1):
            if len(line) > STREAM_MAX_LINE:
                raise ValueError("record length limit")
            # Strictly one physical record per line; quoted multiline records
            # are intentionally rejected by this large-file route.
            row = next(csv.reader([line], delimiter="," if format=="csv" else "\t", strict=True))
            if not row or len(row)>64:
                raise ValueError("column limit")
            rows += 1
            if rows == 1:
                width = len(row)
                first = [v[:100] for v in row]
                counts, nonempty, sums = [0]*width, [0]*width, [Decimal(0)]*width
            if len(row)!=width:
                raise ValueError("inconsistent row width")
            cells += width
            if cells > STREAM_MAX_CELLS:
                raise ValueError("cell limit")
            for i, value in enumerate(row if rows>1 else []):
                x = value.strip()
                if not x: continue
                nonempty[i] += 1
                if STREAM_NUMBER.fullmatch(x):
                    sums[i] += Decimal(x)
                    counts[i] += 1
        analysis={"rows":rows,"columns":width,"first_row":first,
                  "numeric_columns":[{"column":i+1,"numeric_count":counts[i],
                     "nonempty":nonempty[i],"sum":str(sums[i])} for i in range(width) if counts[i]],
                  "header_excluded_from_totals":True}
    else:
        raise ValueError("unsupported stream format")
    if not size:
        raise ValueError("empty stream")
    return {"format":format,"bytes":size,"sha256":digest.hexdigest(),
            "analysis":analysis,"external_calls":0}

if __name__ == "__main__":
    try:
        # Worker gets only stdin, an extension argument, and no provider keys.
        if sys.platform.startswith("linux"):
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (128*1024*1024,128*1024*1024))
            resource.setrlimit(resource.RLIMIT_CPU, (15,15))
        elif sys.platform!="win32":
            raise ValueError("unsupported streaming worker platform")
        # Windows uses only the fixed-buffer text/table parser and the parent
        # process timeout; no compressed/binary/media parsers or POSIX rlimits.
        getcontext().prec=40
        print(json.dumps(stream_summary(sys.stdin.buffer,sys.argv[1]),ensure_ascii=True))
    except (ValueError, OSError, ArithmeticError, csv.Error, IndexError):
        raise SystemExit(1)

def inventory(path, chunk_size=1024*1024):
    if chunk_size <= 0:
        raise ValueError("Invalid chunk size")
    p = Path(path)
    digest = hashlib.sha256()
    size = 0
    with p.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"name": p.name, "extension": p.suffix.lower(), "bytes": size,
            "sha256": digest.hexdigest()}

def csv_reference(path, columns, encoding="utf-8-sig"):
    columns = tuple(columns)
    if not columns or len(set(columns)) != len(columns):
        raise ValueError("Unique columns required")
    totals = dict.fromkeys(columns, Decimal(0))
    count = 0
    with Path(path).open(encoding=encoding, newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not set(columns).issubset(reader.fieldnames):
            raise ValueError("Missing required columns")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("Duplicate headers")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Malformed row {reader.line_num}")
            for key in columns:
                try:
                    value = Decimal(row[key])
                except (InvalidOperation, TypeError) as exc:
                    raise ValueError(f"Invalid amount at row {reader.line_num}: {key}") from exc
                if not value.is_finite():
                    raise ValueError("Non-finite amount")
                totals[key] += value
            count += 1
    return {"rows": count, "totals": {key: str(value) for key, value in totals.items()}}
