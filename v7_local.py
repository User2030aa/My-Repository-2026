"""Standalone loopback V7 MCP for synthetic staging. Dispatches no provider unless started
with --local-claude, which adds owner-approved local Claude Code reviews."""
import argparse
import csv
import copy
import json
import os
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import v7_mcp_adapter as v7
import v7_local_claude
import v7_local_files
import v8_core as v8

VERSION=v8.LOCAL_VERSION
MAX_BODY=150000
# No cloud review, approval, provider, URL or arbitrary filesystem tools.
LOCAL_TOOLS=copy.deepcopy([t for t in v7.TOOLS if t["name"]!="v7_download_chunk"])
for tool in LOCAL_TOOLS:
    if tool['name']=='v7_upload_start':
        tool['inputSchema']['properties'].pop('public_data',None)
        tool['description']='Reserve temporary staging for synthetic data only.'
    if tool['name']=='v7_analyze_file':
        tool['description']=('Read a verified synthetic file on this computer: Word, Excel, PowerPoint, OpenDocument, PDF, '
            'JSON, XML, CSV, text, images, audio/video metadata, zip listings, or a generic profile for any other '
            'format. Returns the reader output and numeric facts; no external calls.')
    if tool['name']=='v7_file_capabilities':
        tool['description']='List the local file readers, formats and limits on this computer.'
LOCAL_TOOLS+=v7_local_files.TOOLS
# Local readers replace the Windows text-only worker; everything else is the shared adapter.
LOCAL_CALLS={**v7.CALLS,**v7_local_files.CALLS}
LOCAL_CLAUDE={"enabled":False}

def enable_local_claude(approval_port=v7_local_claude.APPROVAL_PORT,open_browser=False,audit_log=None):
    """Turn on owner-approved local Claude reviews and start the loopback approval page."""
    server=v7_local_claude.start_approval_server(approval_port,open_browser,audit_log)
    LOCAL_CLAUDE["enabled"]=True
    return server

def _prepare_v8(prompt,source):
    if not LOCAL_CLAUDE["enabled"]:raise ValueError("Local Claude reviews disabled")
    return v7_local_claude._stage("totals",prompt,"V8 blind synthetic aggregates",
        columns=["amount","vat"],reference=source["reference"])
def _result_v8(ref,sha):
    return v7_local_claude.v7_local_claude_result(ref,sha)
V8_MANAGER=v8.ReviewManager("local",_prepare_v8,_result_v8,v7.review_inputs,v7.review_totals,v7.reconcile,v7.stage_synthetic_bytes,v7.v7_resume_transfer)
def _prepare_question(question):
    if not LOCAL_CLAUDE["enabled"]:raise ValueError("Local Claude reviews disabled")
    return v7_local_claude._stage("ask",question,"Standalone non-confidential question")
V8_QUESTIONS=v8.QuestionManager("local",_prepare_question,_result_v8)
def v8_status():
    staging={**v7.v7_status(),"version":VERSION,"enabled":True,"synthetic_only":True,"public_nonconfidential_staging_enabled":False}
    return v8.contract("local",LOCAL_CLAUDE["enabled"],staging,v7_local_files.capabilities())
V8_TOOLS=v8.review_tools(v7.schema,v7.REF,v7.TOTALS,v7.S,v7.I)
V8_CALLS={"v8_status":v8_status,"v8_diagnostics":v8.diagnostics,"v8_prepare_review":V8_MANAGER.prepare,
          "v8_review_result":V8_MANAGER.result,"v8_prepare_question":V8_QUESTIONS.prepare,
          "v8_question_result":V8_QUESTIONS.result,"v8_verify_balance_tree":v8.verify_balance_tree,
          "v8_verify_arithmetic":v8.verify_arithmetic,"v8_download_chunk":v7.v7_download_chunk}
def tools():
    # The gate is read per call, not at import, so turning it on or off takes effect
    # without a restart and a test can toggle it.
    return LOCAL_TOOLS+v8.gate_question_tools(V8_TOOLS)+(v7_local_claude.TOOLS if LOCAL_CLAUDE["enabled"] else [])

def calls():
    # Wired even while the gate is off, so a caller that tries anyway gets
    # QUESTIONS_NOT_ENABLED from the manager instead of an unknown-tool error.
    return {**LOCAL_CALLS,**V8_CALLS,**(v7_local_claude.CALLS if LOCAL_CLAUDE["enabled"] else {})}

def rpc(message):
    if not isinstance(message,dict) or message.get("jsonrpc")!="2.0":
        return {"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Invalid request"}}
    if "id" not in message:
        return None
    ident=message["id"]
    def ok(value):
        return {"jsonrpc":"2.0","id":ident,"result":value}
    def error(code,message):
        return {"jsonrpc":"2.0","id":ident,"error":{"code":code,"message":message}}
    params=message.get("params",{})
    if not isinstance(params,dict):
        return error(-32602,"Invalid params")
    method=message.get("method")
    if method=="initialize":
        versions=("2025-03-26","2025-06-18","2025-11-25")
        requested=params.get("protocolVersion")
        return ok({"protocolVersion":requested if requested in versions else versions[-1],
                   # The name keeps "v7" for connectors cached on the caller's side, as
                   # V8_RELEASE.md records for the v7_* tool names. It is therefore no
                   # longer the thing that says which contract this is: these two are.
                   "serverInfo":{"name":"ask-claude-v7-local-synthetic","version":VERSION,
                                 "generation":"v8","contract":v8.CONTRACT},
                   "capabilities":{"tools":{"listChanged":False}}})
    if method=="ping": return ok({})
    if method=="tools/list": return ok({"tools":tools()})
    if method!="tools/call": return error(-32601,"Method not found")
    def invoke():
        name=params.get("name")
        args=params.get("arguments",{})
        available=calls()
        if not isinstance(name,str) or name not in available or not isinstance(args,dict):
            raise ValueError("Unsupported local operation")
        if name=="v7_upload_start" and (args.get("synthetic") is not True or args.get("public_data",False) is not False):
            raise ValueError("Standalone runtime accepts synthetic data only")
        if name=="v7_status":
            return {**v7.v7_status(),"version":VERSION,"enabled":True,
                   "transport":"loopback only; separate approved secure tunnel if configured",
                   "live_provider_enabled":LOCAL_CLAUDE["enabled"],
                   "live_provider":"claude_code_local_owner_approved" if LOCAL_CLAUDE["enabled"] else None,"synthetic_only":True,"public_nonconfidential_staging_enabled":False}
        if name=="v7_file_capabilities":
            return {**v7_local_files.capabilities(),"synthetic_only":True,"public_nonconfidential_staging_enabled":False}
        return available[name](**args)
    return ok(v8.tool_result(invoke,{},v7.safe_tool_error))

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup()
        self.connection.settimeout(15)
    def local_host(self):
        port=self.server.server_port
        return self.headers.get("Host","").lower() in {"localhost","127.0.0.1",f"localhost:{port}",f"127.0.0.1:{port}"}
    def do_GET(self):
        if not self.local_host() or self.headers.get("Origin"):
            self.send_error(403);return
        if self.path=="/mcp":
            self.send_response(405);self.send_header("Allow","POST");self.send_header("Content-Length","0");self.end_headers()
        elif self.path=="/healthz":
            body=json.dumps({"status":"ready","version":VERSION,"provider_enabled":LOCAL_CLAUDE["enabled"],"runtime_instance":v8.BOOT,"contract":v8.CONTRACT}).encode()
            self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        else:self.send_error(404)
    def drain(self):
        """Read a refused request's body before answering.

        Closing a socket that still holds unread bytes makes Windows reset the
        connection, so the caller sees a dropped connection instead of the
        refusal. A chunked body has no declared length, so it is left unread.
        """
        if self.headers.get("Transfer-Encoding"): return
        try:
            size=int(self.headers.get("Content-Length","0"))
        except ValueError:
            return
        if 0<size<=MAX_BODY:
            try: self.rfile.read(size)
            except OSError: pass
    def do_POST(self):
        if not self.local_host() or self.headers.get("Origin"):
            self.drain();self.send_error(403);return
        if self.path!="/mcp":
            self.drain();self.send_error(404);return
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"):
            self.drain();self.send_error(415);return
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=MAX_BODY: raise ValueError()
            data=self.rfile.read(size)
            if len(data)!=size: raise ValueError()
            result=rpc(json.loads(data))
            body=json.dumps(result).encode() if result is not None else b""
            self.send_response(200 if result is not None else 202)
            self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)))
            self.end_headers();self.wfile.write(body)
        except (ValueError,RecursionError):self.send_error(400)

def make_server(port=18765):
    if not isinstance(port,int) or not 0<=port<=65535:
        raise ValueError("Invalid port")
    return v8.ExclusiveLoopbackServer(("127.0.0.1",port),Handler)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=18765)
    parser.add_argument("--self-test",action="store_true")
    parser.add_argument("--offline-media",action="store_true",help="Enable bounded offline OCR, speech and frame preview when reviewed local dependencies/assets are present")
    parser.add_argument("--resume-local",help="Opt-in owner-private synthetic staging directory; retain only up to the normal transfer TTL")
    parser.add_argument("--diagnose-claude",action="store_true",help="Check installed CLI flags and subscription login; no model call")
    parser.add_argument("--local-claude",action="store_true",help="Allow owner-approved local Claude Code reviews")
    parser.add_argument("--approval-port",type=int,default=v7_local_claude.APPROVAL_PORT)
    parser.add_argument("--open-approval",action="store_true",help="Open each approval page in the default browser")
    parser.add_argument("--audit-log",help="Append review events (hashes, no content) to this JSON Lines file")
    args=parser.parse_args()
    if args.diagnose_claude:
        result=v7_local_claude.diagnose_claude()
        print(json.dumps(result))
        return 0 if result["ready"] else 1
    if args.self_test:
        result=v7.v7_self_test()
        print(json.dumps({"version":VERSION,**result}))
        return 0 if result["passed"] else 1
    if args.offline_media:
        os.environ["V7_LOCAL_OFFLINE_MEDIA"]="approved"
    if args.resume_local:
        v7.enable_local_resume(args.resume_local)
    # Acquire MCP port before starting approval server. Never supersede an existing listener.
    approval=None
    try:
        with make_server(args.port) as server:
            if args.local_claude:
                approval=enable_local_claude(args.approval_port,args.open_approval,args.audit_log)
                print(f"local Claude reviews on; reviews inbox http://127.0.0.1:{v7_local_claude.PORT['value']}/",flush=True)
                # The owner's own terminal is the one place the token can go without the
                # MCP caller seeing it. Also written to the session file for a later browser.
                print(f"open this once to approve from a browser: {v7_local_claude.session_unlock_url()}",flush=True)
                if v7_local_claude.SESSION["path"]:
                    print(f"also saved to {v7_local_claude.SESSION['path']}",flush=True)
            print(f"{VERSION} listening on http://127.0.0.1:{server.server_port}/mcp",flush=True)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
    except OSError:
        print(json.dumps({"status":"blocked","code":"LISTENER_UNAVAILABLE","message":"MCP or approval port in use or unavailable; no existing process was stopped."}),flush=True)
        return 2
    finally:
        if approval is not None:approval.shutdown();approval.server_close()
    return 0
if __name__=="__main__":
    raise SystemExit(main())

