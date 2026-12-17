"""Independent numeric reconciliation; no network or model calls."""
from decimal import Decimal, localcontext
from v7_file_engine import bounded_decimal, EXACT_PRECISION

def _number(value):
    return bounded_decimal(value,aggregate=True)

def reconcile(chatgpt, claude, reference, tolerance="0"):
    """Compare independently supplied totals against a deterministic reference."""
    limit = _number(tolerance)
    if limit < 0:
        raise ValueError("Negative tolerance")
    rows = {}
    with localcontext() as ctx:
        ctx.prec=EXACT_PRECISION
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
    return {"passed": bool(rows) and all(row["status"] == "matched" for row in rows.values()), "rows": rows, "tolerance":str(limit)}

def sum_amounts(values):
    with localcontext() as ctx:
        ctx.prec=EXACT_PRECISION
        return str(sum((_number(value) for value in values), Decimal(0)))

