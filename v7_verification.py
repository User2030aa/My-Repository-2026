"""Independent numeric reconciliation; no network or model calls."""
from decimal import Decimal, InvalidOperation

def _number(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a numeric amount")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Invalid numeric amount") from exc
    if not result.is_finite():
        raise ValueError("Non-finite amount")
    return result

def reconcile(chatgpt, claude, reference, tolerance="0.01"):
    """Compare independently supplied totals against a deterministic reference."""
    limit = _number(tolerance)
    if limit < 0:
        raise ValueError("Negative tolerance")
    rows = {}
    for key in sorted(set(chatgpt) | set(claude) | set(reference)):
        if any(key not in source for source in (chatgpt, claude, reference)):
            rows[key] = {"status": "missing"}
            continue
        a, b, r = (_number(source[key]) for source in (chatgpt, claude, reference))
        rows[key] = {
            "chatgpt": str(a), "claude": str(b), "reference": str(r),
            "chatgpt_delta": str(a-r), "claude_delta": str(b-r),
            "status": "matched" if max(abs(a-r), abs(b-r), abs(a-b)) <= limit else "mismatch",
        }
    return {"passed": bool(rows) and all(row["status"] == "matched" for row in rows.values()), "rows": rows}

def sum_amounts(values):
    return str(sum((_number(value) for value in values), Decimal(0)))
