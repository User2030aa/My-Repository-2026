"""Local-only streaming inspection; never uploads or executes file contents."""
import csv
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from decimal import Decimal, InvalidOperation, localcontext

STREAM_FORMATS = frozenset(("csv", "tsv", "txt", "md"))
STREAM_MAX_BYTES = 32 * 1024 * 1024
STREAM_MAX_LINE = 65536
STREAM_MAX_CELLS = 2_000_000
# Bounded decimal strings, including scientific notation. Never round CSV/text values.
STREAM_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?\Z")
MAX_DECIMAL_DIGITS = 32
MAX_DECIMAL_EXPONENT = 24
EXACT_PRECISION = 96
FINANCIAL_HEADER = re.compile(r"(?:^|[^a-z0-9])(?:amount|vat|tax|net|gross|cost|price|total|quantity|qty|balance|paid|discount|rejection|on_hand|reorder_level)(?:$|[^a-z0-9])|المبلغ|الضريبة|السعر|التكلفة|الإجمالي|الرصيد|الكمية", re.I)

class LimitExceeded(ValueError):
    """A bounded-reader limit was reached. Distinct from malformed content, so the
    worker can report the two with different exit codes and different error codes."""

def bounded_decimal(value, *, aggregate=False):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a numeric amount")
    x = str(value).strip()
    if len(x) > (128 if aggregate else 72) or not STREAM_NUMBER.fullmatch(x):
        raise ValueError("Invalid numeric amount")
    try:
        number = Decimal(x)
    except InvalidOperation:
        raise ValueError("Invalid numeric amount") from None
    if (not number.is_finite() or len(number.as_tuple().digits)>(80 if aggregate else MAX_DECIMAL_DIGITS)
            or abs(number.as_tuple().exponent)>(36 if aggregate else MAX_DECIMAL_EXPONENT)
            or (number and abs(number.adjusted())>(36 if aggregate else MAX_DECIMAL_EXPONENT))):
        raise ValueError("Numeric amount exceeds supported precision or range")
    return number

def excel_number(value):
    """Normalize typed spreadsheet numbers to Excel's 15 significant decimal digits.

    Text cells and CSV never undergo this normalization. Apply only when the cell
    is explicitly numeric; document the policy and use exact Decimal aggregation.
    """
    original=bounded_decimal(value)
    with localcontext() as ctx:
        ctx.prec=15
        normalized=+original
    result=format(normalized,"f")
    return result.rstrip("0").rstrip(".") if "." in result else result

def table_summary(rows, *, header=True, max_rows=None, max_cells=STREAM_MAX_CELLS,
                  max_columns=64, rectangular=False):
    """Shared bounded table reader with explicit invalid-cell accounting.

    A mixed or incomplete numeric column never emits a supposedly valid sum.
    Pure text columns are not forced numeric unless their header indicates money
    or quantities. Row samples contain positions only, never rejected values.
    """
    first=[]; width=n=seen=0
    counts=[]; nonempty=[]; sums=[]; invalid_examples=[]; missing_examples=[]
    iterator=iter(rows)
    with localcontext() as ctx:
        ctx.prec=EXACT_PRECISION
        for row in iterator:
            row=list(row); n+=1; seen+=len(row)
            if not row or len(row)>max_columns or seen>max_cells or (max_rows is not None and n>max_rows):
                raise LimitExceeded("Table size limit")
            if n==1:
                first=[str(x if x is not None else "")[:100] for x in row]
                if header is None:
                    # Office sheets may be headerless. Any numeric first cell keeps the row.
                    header=not any(STREAM_NUMBER.fullmatch(x.strip()) for x in first)
            if rectangular and n>1 and len(row)!=width:
                raise ValueError("Inconsistent row width")
            width=max(width,len(row))
            if len(counts)<width:
                extra=width-len(counts)
                counts.extend([0]*extra);nonempty.extend([0]*extra);sums.extend([Decimal(0)]*extra)
                invalid_examples.extend([[] for _ in range(extra)])
                missing_examples.extend([[] for _ in range(extra)])
            if n==1 and header:
                continue
            for i in range(width):
                v=row[i] if i<len(row) else None
                x=str(v).strip() if v is not None else ""
                if not x:
                    if len(missing_examples[i])<8:missing_examples[i].append(n)
                    continue
                nonempty[i]+=1
                try:
                    number=bounded_decimal(x)
                except ValueError:
                    if len(invalid_examples[i])<8:invalid_examples[i].append(n)
                    continue
                counts[i]+=1;sums[i]+=number
    data_rows=max(0,n-int(header and n>0))
    columns=[]
    for i in range(width):
        expected=bool(header and i<len(first) and FINANCIAL_HEADER.search(first[i]))
        if not (counts[i] or expected):
            continue
        invalid=nonempty[i]-counts[i]
        missing=data_rows-nonempty[i]
        complete=bool(data_rows and not invalid and not missing)
        columns.append({"column":i+1,"numeric_count":counts[i],"nonempty":nonempty[i],
            "invalid_count":invalid,"missing_count":missing,"complete":complete,
            "sum":str(sums[i]) if complete else None,
            "invalid_row_examples":invalid_examples[i],"missing_row_examples":missing_examples[i]})
    incomplete=[c["column"] for c in columns if not c["complete"]]
    return {"rows":n,"data_rows":data_rows,"columns":width,"first_row":first[:64],
            "numeric_columns":columns,"header_excluded_from_totals":header,
            "numeric_summary_complete":bool(columns) and not incomplete,
            "incomplete_numeric_columns":incomplete,
            "numeric_policy":"exact_decimal; incomplete numeric columns have no sum"}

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
        # One reader over the whole stream, so a quoted field may span physical
        # lines. Memory stays bounded: STREAM_MAX_LINE caps each physical line and
        # also caps the characters accumulated since the last completed record, so
        # an unterminated quote cannot pull the whole file into one field.
        pending=[0]
        def physical_lines():
            while line := source.readline(STREAM_MAX_LINE+1):
                if len(line)>STREAM_MAX_LINE:
                    raise LimitExceeded("Record length limit")
                pending[0]+=len(line)
                if pending[0]>STREAM_MAX_LINE:
                    raise LimitExceeded("Record length limit")
                yield line
        def records():
            for row in csv.reader(physical_lines(),delimiter="," if format=="csv" else "\t",strict=True):
                pending[0]=0
                yield row
        analysis=table_summary(records(),header=True,rectangular=True)
        if not analysis["rows"]:
            raise ValueError("Empty table")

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
        print(json.dumps(stream_summary(sys.stdin.buffer,sys.argv[1]),ensure_ascii=True))
    # Exit 2 means a bounded-reader limit, exit 1 means content the reader could
    # not parse. The parent turns the two into different error codes.
    except LimitExceeded:
        raise SystemExit(2)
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
    with Path(path).open(encoding=encoding,newline="") as stream, localcontext() as ctx:
        ctx.prec=EXACT_PRECISION
        reader=csv.DictReader(stream,strict=True)
        if not reader.fieldnames or not set(columns).issubset(reader.fieldnames):
            raise ValueError("Missing required columns")
        if len(set(reader.fieldnames))!=len(reader.fieldnames) or len(reader.fieldnames)>64:
            raise ValueError("Duplicate or excessive headers")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Malformed row")
            count+=1
            if (count+1)*len(reader.fieldnames)>STREAM_MAX_CELLS:
                raise LimitExceeded("Cell limit")
            for key in columns:
                totals[key]+=bounded_decimal(row[key])
        if not count:
            raise ValueError("No data rows")
    return {"rows":count,"totals":{key:str(v) for key,v in totals.items()}}
