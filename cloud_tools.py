"""Bounded cloud demo: numeric-only synthetic CSV; public MCP serves fixed demo data only."""
import csv, io, re, json
from decimal import Decimal
from email.parser import BytesParser
from email.policy import default

from shared_v6 import TOOLS as V6_TOOLS, call as v6_call, HANDLERS as V6_HANDLERS
from shared_v6 import VERSION  # one V6 version for every V6 surface
MAX_FILE = 65536
MAX_BODY = MAX_FILE + 4096
NUMBER = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,2})?\Z")

def analyze_csv(raw):
    if not 0 < len(raw) <= MAX_FILE:
        raise ValueError("size")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != ["amount", "rejected"]:
        raise ValueError("schema")
    total = Decimal(0)
    rejected = Decimal(0)
    count = 0
    for row in reader:
        if len(row) != 2 or not all(NUMBER.fullmatch(x) for x in row):
            raise ValueError("numeric-only")
        a, b = map(Decimal, row)
        if b > a:
            raise ValueError("rejected exceeds amount")
        count += 1
        if count > 1000:
            raise ValueError("row limit")
        total += a
        rejected += b
    if not count or not total:
        raise ValueError("no positive total")
    return {"rows": count, "amount": f"{total:.2f}", "rejected": f"{rejected:.2f}",
            "rejection_rate_pct": f"{rejected / total * 100:.2f}"}

SAMPLE = b"amount,rejected\n100,10\n200,20\n300,0\n"

def extract_upload(content_type, raw):
    if not 0 < len(raw) <= MAX_BODY or len(content_type) > 200 or "\r" in content_type or "\n" in content_type:
        raise ValueError("body")
    msg = BytesParser(policy=default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw)
    if not msg.is_multipart() or msg.get_content_type() != "multipart/form-data":
        raise ValueError("multipart")
    fields = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if part.is_multipart() or name not in ("token", "file", "synthetic") or name in fields:
            raise ValueError("field")
        fields[name] = part.get_payload(decode=True)
    if set(fields) != {"token", "file", "synthetic"} or fields["synthetic"] != b"yes":
        raise ValueError("consent")
    return fields["token"].decode("ascii"), fields["file"]

TOOLS = [
    {"name": "demo_status", "description": "Public synthetic demonstration status only. No access to user data or Claude.", "inputSchema": {"type":"object","properties":{},"additionalProperties":False}, "annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False}},
    {"name": "demo_csv_analysis", "description": "Calculate rejection rate for the fixed public synthetic sample (100,10;200,20;300,0). No uploads or external calls.", "inputSchema": {"type":"object","properties":{},"additionalProperties":False}, "annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False}}
]

TOOLS += V6_TOOLS

def rpc(message):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Invalid request"}}
    ident = message.get("id")
    method = message.get("method")
    params = message.get("params", {})
    def ok(result):
        return {"jsonrpc":"2.0","id":ident,"result":result}
    def err(code, text):
        return {"jsonrpc":"2.0","id":ident,"error":{"code":code,"message":text}}
    if "id" not in message:
        return None
    if not isinstance(params, dict):
        return err(-32602, "Invalid params")
    if method == "initialize":
        requested = params.get("protocolVersion")
        versions = ("2025-03-26", "2025-06-18", "2025-11-25")
        return ok({"protocolVersion":requested if requested in versions else versions[-1],
                   "serverInfo":{"name":"ask-claude-cloud-public-demo","version":VERSION,"generation":"v6","contract":None},
                   "capabilities":{"tools":{"listChanged":False}}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools":TOOLS})
    if method == "tools/call":
        if params.get("arguments", {}) != {}:
            return err(-32602, "No input accepted")
        if params.get("name") == "demo_status":
            value = {"version":VERSION,"scope":"public synthetic demo","claude_call":False}
        elif params.get("name") == "demo_csv_analysis":
            value = analyze_csv(SAMPLE)
        elif params.get("name") in V6_HANDLERS:
            value = v6_call(params["name"], params.get("arguments", {}))
        else:
            return err(-32602, "Unknown tool")
        return ok({"content":[{"type":"text","text":json.dumps(value)}],"isError":False})
    return err(-32601, "Method not found")

