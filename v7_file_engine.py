"""Local-only streaming inspection; never uploads or executes file contents."""
import csv
import hashlib
from pathlib import Path
from decimal import Decimal, InvalidOperation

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
