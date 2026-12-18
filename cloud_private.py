"""Private loopback MCP service. Only a separately approved secure tunnel may expose it.
Synthetic numeric data only; private review requires browser approval; provider disabled by default.
"""
import csv, io, json, os, re, secrets, hashlib, threading, time, urllib.request
import cloud_files
import v7_mcp_adapter as v7
import v8_core as v8
import urllib.error
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from shared_v6 import TOOLS as DEMOS, HANDLERS
from cloud_tools import rpc as demo_rpc, NUMBER

from shared_v6 import VERSION  # the V6 fallback version, shared with the other V6 surfaces
BASE = "https://ask-claude-cloud-preview-2026.onrender.com"
LIVE = os.getenv("CLOUD_CLAUDE_LIVE", "") == "approved"
MODEL = os.getenv("CLAUDE_MODEL", "").strip()
KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
LOCK = threading.RLock()
STATE = {}
TTL = 600
MAX_TASKS = 32
NUM = re.compile(r"-?[0-9]{1,12}(?:\.[0-9]{1,2})?\Z")
def amount(x):
    if not isinstance(x, str) or not NUM.fullmatch(x): raise ValueError("Use decimal strings")
    return Decimal(x)
def money(x): return f"{x:.2f}"
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def prune():
    for key in list(STATE):
        if STATE[key]["expiry"] <= time.monotonic(): STATE.pop(key)
def create(data):
    with LOCK:
        prune()
        if len(STATE) >= MAX_TASKS: raise ValueError("Too many pending tasks")
        ref = secrets.token_urlsafe(24)
        STATE[ref] = dict(data, expiry=time.monotonic()+TTL)
        return ref
def get(ref):
    prune()
    if not isinstance(ref,str) or ref not in STATE: raise ValueError("Unknown or expired reference")
    return STATE[ref]
def read_csv(s):
    if not isinstance(s,str) or len(s.encode()) > 65536: raise ValueError("CSV size")
    reader=csv.reader(io.StringIO(s),strict=True)
    if next(reader,None)!=["amount","vat"]: raise ValueError("Use amount,vat header; no identifiers")
    result=[]
    for row in reader:
        if len(row)!=2 or not all(NUMBER.fullmatch(x) for x in row): raise ValueError("Numeric data only")
        result.append(tuple(map(Decimal,row)))
        if len(result)>1000: raise ValueError("Row limit")
    if not result: raise ValueError("Empty dataset")
    return result
def parity_enabled(): return os.getenv("CLOUD_PARITY_PREVIEW")=="approved"
def _legacy_blind_inputs(files, synthetic):
    if synthetic is not True or not isinstance(files,list) or len(files)!=2: raise ValueError("Two synthetic CSV text strings required")
    a,b=map(read_csv,files)
    if len(a)!=len(b): raise ValueError("Rows must be aligned and equal in count")
    blind={}; reference={}
    for i,name in enumerate(("P1_amount","P1_vat")):
        d=[y[i]-x[i] for x,y in zip(a,b)]
        up=sum(max(x,Decimal(0)) for x in d)
        down=sum(min(x,Decimal(0)) for x in d)
        equal=sum(x==0 for x in d)
        blind[name]={"up":money(up),"down":money(down),"pairs":len(d),"equal":equal}
        reference[name]={"net":money(up+down),"absolute":money(up-down),"unequal":len(d)-equal}
    ref=create({"blind":blind,"reference":reference,"status":"blind"})
    return {"report_ref":ref,"batch":1,"batch_count":1,"synthetic":True,"targets":blind}
def blind_inputs(files, synthetic):
    if not parity_enabled() or (isinstance(files,list) and len(files)==2):
        return _legacy_blind_inputs(files,synthetic)
    if synthetic is not True or not isinstance(files,list) or not 3<=len(files)<=4:
        raise ValueError("2 to 4 synthetic CSV tables required")
    if any(not isinstance(x,str) for x in files) or sum(len(x.encode()) for x in files)>120000:raise ValueError("Total size")
    tables=list(map(read_csv,files)); a=tables[0]
    if any(len(t)!=len(a) for t in tables):raise ValueError("Rows must align")
    batches=[]
    for j,b in enumerate(tables[1:],1):
        blind={};reference={}
        for i,name in enumerate(("amount","vat")):
            k=f"P{j}_{name}"
            d=[y[i]-x[i] for x,y in zip(a,b)]
            up=sum(max(x,Decimal(0)) for x in d);down=sum(min(x,Decimal(0)) for x in d)
            equal=sum(x==0 for x in d)
            blind[k]={"up":money(up),"down":money(down),"pairs":len(d),"equal":equal}
            reference[k]={"net":money(up+down),"absolute":money(up-down),"unequal":len(d)-equal}
        batches.append({"blind":blind,"reference":reference})
    return _new_batch(batches,0)
def _new_batch(batches,index):
    # Only aggregate numeric values are retained; no source rows.
    r=create({**batches[index],"status":"blind","series":batches,"batch_index":index})
    return {"report_ref":r,"batch":index+1,"batch_count":len(batches),"synthetic":True,"targets":batches[index]["blind"]}
def preview(ref,predictions_json):
    with LOCK:
        task=get(ref)
        if task["status"]!="blind": raise ValueError("Already prepared")
        preds=json.loads(predictions_json)
        if not isinstance(preds,dict) or set(preds)!=set(task["blind"]): raise ValueError("Predictions for all targets required")
        clean={}
        for k,v in preds.items():
            if not isinstance(v,dict) or set(v)!={"net","absolute","unequal"} or type(v["unequal"]) is not int: raise ValueError("Invalid predictions")
            clean[k]={"net":money(amount(str(v["net"]))),"absolute":money(amount(str(v["absolute"]))),"unequal":v["unequal"]}
            if not 0<=v["unequal"]<=task["blind"][k]["pairs"]: raise ValueError("Invalid count")
        prompt="Synthetic numeric comparison only. Independently calculate net=up+down, absolute=up-down, unequal=pairs-equal for each target. Return ONLY a JSON object keyed by targets with net and absolute decimal strings and unequal integer. Input: "+json.dumps(task["blind"],sort_keys=True)
        task.update(status="pending",predictions=clean,prompt=prompt,sha=digest(prompt),csrf=secrets.token_urlsafe(32))
        result={"report_ref":ref,"preview_sha256":task["sha"],"claude_preview":prompt,"approval_url":BASE+"/private-review/"+ref,"external_sent":False,"live_enabled":bool(LIVE and MODEL and KEY)}
        if "series" in task:result.update(batch=task["batch_index"]+1,batch_count=len(task["series"]))
        return result
def ask_claude(prompt, synthetic):
    # The public entry point for caller-supplied free text, so it carries the same gate as
    # v8_prepare_question. _prepare_v8 calls stage_question instead: those prompts are
    # built from a numeric review, not from caller text, and are not behind this gate.
    if not v8.questions_enabled():
        raise ValueError(f"Standalone questions are not enabled for this runtime; the owner must set {v8.QUESTION_GATE}")
    return stage_question(prompt, synthetic)

def stage_question(prompt, synthetic):
    if synthetic is not True or not isinstance(prompt,str) or not 1<=len(prompt)<=1000: raise ValueError("Standalone non-private question only")
    ref=create({"status":"pending","prompt":prompt,"sha":digest(prompt),"csrf":secrets.token_urlsafe(32)})
    return {"report_ref":ref,"preview_sha256":digest(prompt),"claude_preview":prompt,"approval_url":BASE+"/private-review/"+ref,"external_sent":False,"live_enabled":bool(LIVE and MODEL and KEY)}
def approval_page(ref):
    with LOCK:
        task=get(ref)
        return {k:task[k] for k in ("status","prompt","sha","csrf")}
def provider_payload(model,prompt):
    # Keep the existing hard output ceiling and the exact approved prompt. This bounds
    # output tokens; v8_core.ANSWER_MAX_CHARACTERS bounds the characters both runtimes
    # hand back, which is the ceiling the contract publishes.
    payload={"model":model,"max_tokens":2048,"messages":[{"role":"user","content":prompt}]}
    # Only use settings documented for these model families. Newer default
    # thinking models can exhaust the output budget before producing text.
    if re.match(r"^claude-sonnet-5-5(?:-\d{8})?$",model):
        payload["output_config"]={"effort":"low"}
        payload["thinking"]={"type":"between_tools"}
    elif re.match(r"^claude-opus-5-5(?:-\d{8})?$",model):
        payload["output_config"]={"effort":"low"}
    elif re.match(r"^claude-(?:sonnet-5|opus-5|haiku-5-5)(?:-\d{8})?$",model):
        payload["output_config"]={"effort":"low"}
        payload["thinking"]={"type":"disabled"}
    elif re.match(r"^claude-(?:fable|mythos)-5(?:-|$)",model):
        payload["output_config"]={"effort":"low"}
    return payload

def provider_text(data):
    blocks=data.get("content")
    if not isinstance(blocks,list): return "", "invalid_provider_content"
    text="\n".join(x["text"] for x in blocks if isinstance(x,dict) and x.get("type")=="text" and isinstance(x.get("text"),str)).strip()
    stop=data.get("stop_reason")
    if not text:
        reason="max_tokens_without_text" if stop=="max_tokens" else "provider_refusal_without_text" if stop=="refusal" else "empty_provider_text"
        return "",reason
    return text,None

def approve(ref,csrf,sha):
    with LOCK:
        task=get(ref)
        if task["status"]!="pending" or not secrets.compare_digest(task["csrf"],csrf) or not secrets.compare_digest(task["sha"],sha): raise ValueError("Invalid or used approval")
        if not (LIVE and MODEL and KEY): return {"status":"blocked","reason":"Existing credit and no-auto-reload must be verified; live provider not enabled."}
        task["status"]="sending"; task["provider_attempted"]=True; prompt=task["prompt"]
    # No retries. Never send raw files. Browser action is the only dispatch path.
    try:
        req=urllib.request.Request("https://api.anthropic.com/v1/messages",data=json.dumps(provider_payload(MODEL,prompt)).encode(),headers={"x-api-key":KEY,"anthropic-version":"2023-06-01","content-type":"application/json"},method="POST")
        with urllib.request.urlopen(req,timeout=25) as response:
            data=json.loads(response.read(1048576))
        result,reason=provider_text(data)
        if not result:
            print("cloud_private provider_response_failure="+reason,flush=True)
            with LOCK:
                task=get(ref); task.update(status="failed",error=reason,error_code="PROVIDER_NO_TEXT",provider_attempted=True)
            return {"status":"failed","reason":reason,"retry":False}
        with LOCK:
            task=get(ref); task.update(status="partial" if data.get("stop_reason")=="max_tokens" else "completed",answer=result,stop_reason=data.get("stop_reason"))
    except Exception as exc:
        # Never echo provider body, headers, request URL or credentials.
        code="PROVIDER_FAILURE"; retry_after=None
        if isinstance(exc,urllib.error.HTTPError):
            code={429:"PROVIDER_RATE_LIMIT",401:"PROVIDER_AUTH_REQUIRED",403:"PROVIDER_ACCESS_DENIED",
                  400:"PROVIDER_REQUEST_REJECTED",402:"PROVIDER_QUOTA",529:"PROVIDER_OVERLOADED"}.get(exc.code,
                  "PROVIDER_UNAVAILABLE" if 500<=exc.code<600 else "PROVIDER_HTTP_ERROR")
            h=exc.headers.get("Retry-After","") if exc.headers else ""
            if re.fullmatch(r"[0-9]{1,5}",h):retry_after=min(int(h),86400)
            exc.close()
        elif isinstance(exc,(TimeoutError,urllib.error.URLError)):code="PROVIDER_NETWORK_OR_TIMEOUT"
        elif isinstance(exc,(ValueError,TypeError)):code="PROVIDER_RESPONSE_INVALID"
        with LOCK:
            if ref in STATE:
                STATE[ref].update(status="failed",error="Provider request did not return a verified response.",
                                  error_code=code,provider_attempted=True,retry_after_seconds=retry_after)
        return {"status":"failed","retry":False,"error_code":code,"external_sent":None}
    return {"status":"partial" if data.get("stop_reason")=="max_tokens" else "completed"}
def parse_review_answer(answer):
    # Accept strict JSON or a single enclosing Markdown JSON fence only.
    # Do not search prose for fragments, infer values, or fabricate results.
    if not isinstance(answer,str): return {}, "invalid"
    clean=answer.strip()
    if clean.startswith("```"):
        match=re.fullmatch(r"```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```",clean,re.IGNORECASE)
        if not match: return {}, "invalid"
        clean=match.group(1).strip()
    def pairs_hook(pairs):
        out={}
        for key,value in pairs:
            if key in out: raise ValueError("Duplicate JSON key")
            out[key]=value
        return out
    try:
        parsed=json.loads(clean,object_pairs_hook=pairs_hook)
        if not isinstance(parsed,dict): return {}, "invalid"
        return parsed,"parsed"
    except (ValueError,TypeError,RecursionError):
        return {}, "invalid"
def confirm(ref,sha):
    with LOCK:
        task=get(ref)
        if not secrets.compare_digest(task.get("sha",""),sha): raise ValueError("Preview mismatch")
        status=task["status"]
        result={"report_ref":ref,"status":status,
                "external_sent":True if status in ("completed","partial") else None if status in ("failed","sending") else False,
                "provider_attempted":task.get("provider_attempted",False)}
        if status=="partial":
            result["claude_response"]=task["answer"]; result["reason"]="max_tokens"; return result
        if status!="completed":
            if task.get("error"): result["reason"]=task["error"]
            for k in ("error_code","retry_after_seconds"):
                if task.get(k) is not None:result[k]=task[k]
            return result
        if "reference" not in task:
            result["claude_response"]=task["answer"]; return result
        result["metrics"]={}
        model,parse_status=parse_review_answer(task["answer"])
        result["claude_parse_status"]=parse_status
        for k,r in task["reference"].items():
            p=task["predictions"][k]
            raw=model.get(k,{}) if isinstance(model,dict) else {}
            normalized={}
            for field in r:
                try:
                    v=raw[field]
                    if field=="unequal":
                        if type(v) is not int: raise ValueError()
                        normalized[field]=v
                    else: normalized[field]=money(amount(str(v)))
                except (KeyError,TypeError,ValueError): normalized[field]=None
            result["metrics"][k]={f:{"python":r[f],"chatgpt":p[f],"claude":normalized[f],"state":"triple_match" if r[f]==p[f]==normalized[f] else "unverified" if normalized[f] is None else "disagreement"} for f in r}
        return result
def export_report(ref):
    with LOCK:
        task=get(ref)
        if "reference" not in task: raise ValueError("Not a comparison")
        report={"report_ref":ref,"synthetic":True,"python_reference":task["reference"],"status":task["status"]}
        if "predictions" in task: report["chatgpt_predictions"]=task["predictions"]
        if task["status"]=="completed": report["review"]=confirm(ref,task["sha"])
        out=io.StringIO(); writer=csv.writer(out);writer.writerow(["target","net","absolute","unequal"])
        for k,v in task["reference"].items():writer.writerow([k,v["net"],v["absolute"],v["unequal"]])
        result={"report":report,"csv":out.getvalue(),"formats":["JSON","CSV"],"stored":False}
        if parity_enabled():
            if "series" in task:report.update(batch=task["batch_index"]+1,batch_count=len(task["series"]))
            result.update(formats=["JSON","CSV","HTML","XLSX","DOCX","PDF"],download_page=BASE+"/private-report/"+ref,download_expires_in=max(0,int(task["expiry"]-time.monotonic())))
        return result
def bridge_status():
    return {"version":(v7.VERSION if v7.enabled() else VERSION),"v7_exchange_enabled":v7.enabled(),"v7_tool_count":len(v7.TOOLS)+len(V7_REVIEW_TOOLS) if v7.enabled() else 0,"v8_contract":v8.CONTRACT if v7.enabled() else None,"v8_tool_count":len(V8_TOOLS) if v7.enabled() else 0,"runtime_instance":v8.BOOT,"v7_scope":("synthetic_and_public_nonconfidential_staging" if v7.public_staging_enabled() else "synthetic_staging_only") if v7.enabled() else "disabled","v7_self_test":v7.v7_self_test() if v7.enabled() else None,"transport":"secure tunnel required","data":("synthetic comparisons; public non-confidential file analysis only" if cloud_files.public_enabled() else "synthetic only"),"live_enabled":bool(LIVE and MODEL and KEY),"requires_browser_approval":True,"windows_required":False,"parity_preview":parity_enabled()}
def next_inputs(report_ref,batch):
    with LOCK:
        task=get(report_ref)
        if not parity_enabled() or "series" not in task:return {"status":"no_more_batches","batch":batch}
        expected=task["batch_index"]+2
        if type(batch) is not int or batch!=expected:raise ValueError("Request next sequential batch")
        if batch>len(task["series"]):return {"status":"no_more_batches","batch":batch}
        # Each new batch has distinct preview hash and browser consent; no auto dispatch.
        if "next_result" in task:
            get(task["next_result"]["report_ref"]);return task["next_result"]
        result=_new_batch(task["series"],batch-1)
        task["next_result"]=result
        return result
def prepare_round(report_ref,predictions_json): return preview(report_ref,predictions_json)
def preview_files(files,synthetic,predictions_json):
    r=blind_inputs(files,synthetic)
    return preview(r["report_ref"],predictions_json)
def confirm_round(report_ref,preview_sha256): return confirm(report_ref,preview_sha256)
def review_files(report_ref,preview_sha256): return confirm(report_ref,preview_sha256)
def export_report_tool(report_ref): return export_report(report_ref)
def schema(name,description,props,required):
    return {"name":name,"description":description,"inputSchema":{"type":"object","properties":props,"required":required,"additionalProperties":False},"annotations":{"readOnlyHint":name in ("bridge_status","next_inputs","confirm_round","review_files","export_report"),"destructiveHint":False}}
S={"type":"string"}; B={"type":"boolean"}; I={"type":"integer"}; F={"type":"array","items":S,"minItems":2,"maxItems":2}
REF={"report_ref":S}; CHECK={"report_ref":S,"preview_sha256":S}
TOOLS=DEMOS+[
    schema("bridge_status","Private cloud readiness; no external call.",{},[]),
    schema("blind_inputs","Two aligned synthetic CSV text strings, amount,vat; no patient data or file URLs.",{"files":F,"synthetic":B},["files","synthetic"]),
    schema("prepare_round","Create exact independent review preview; browser approval required.",{"report_ref":S,"predictions_json":S},["report_ref","predictions_json"]),
    schema("preview_files","Synthetic CSV text and independent predictions; no sending.",{"files":F,"synthetic":B,"predictions_json":S},["files","synthetic","predictions_json"]),
    schema("confirm_round","Retrieve status/results after browser approval; cannot send.",CHECK,list(CHECK)),
    schema("review_files","Retrieve review after browser approval; cannot send.",CHECK,list(CHECK)),
    schema("next_inputs","Check additional batch; preview currently supports one batch.",{"report_ref":S,"batch":I},["report_ref","batch"]),
    schema("export_report","Return JSON and CSV in response, no stored files.",REF,list(REF)),
    schema("ask_claude","Prepare a standalone non-private question for exact browser approval; no direct send.",{"prompt":S,"synthetic":B},["prompt","synthetic"])
]
CALLS={f.__name__:f for f in (bridge_status,blind_inputs,prepare_round,preview_files,confirm_round,review_files,next_inputs,ask_claude)}
CALLS["export_report"]=export_report_tool
def file_enabled():
    return os.getenv("CLOUD_FILE_PREVIEW")=="approved"
def file_capabilities(): return cloud_files.capabilities()
def file_upload_start(synthetic,public_data=False): return cloud_files.start_upload(synthetic,public_data)
def file_analysis_result(file_ref): return cloud_files.result(file_ref)
def file_analyze_inline(format,data_base64,synthetic,public_data=False): return cloud_files.inline(format,data_base64,synthetic,public_data)
def file_preview_claude(file_ref):
    metrics=cloud_files.safe_metrics(file_ref)
    return stage_question("Synthetic document metadata only. Review these aggregate metrics for apparent limitations; do not infer document contents: "+json.dumps(metrics,sort_keys=True),True)
FILE_CALLS={f.__name__:f for f in (file_capabilities,file_upload_start,file_analysis_result,file_analyze_inline,file_preview_claude)}
FILE_TOOLS=[
    schema("file_capabilities","List synthetic file formats and limits; no external calls.",{},[]),
    schema("file_upload_start","Prepare authenticated one-use browser upload for one synthetic file; no original file to Claude.",{"synthetic":B},["synthetic"]),
    schema("file_analysis_result","Read temporary synthetic file analysis by reference.",{"file_ref":S},["file_ref"]),
    schema("file_analyze_inline","Analyze small synthetic file encoded in base64; no file URLs, no Claude.",{"format":S,"data_base64":S,"synthetic":B},["format","data_base64","synthetic"]),
    schema("file_preview_claude","Prepare browser consent preview using only aggregate synthetic file metrics, never original bytes or excerpts.",{"file_ref":S},["file_ref"]),
]
for tool in FILE_TOOLS:
    tool["annotations"]["readOnlyHint"]=tool["name"] in ("file_capabilities","file_analysis_result")
def v7_prepare_review(transfer_ref,chatgpt):
    predictions=v7.review_totals(chatgpt)
    inputs=v7.review_inputs(transfer_ref)
    prompt=("Synthetic aggregate arithmetic only. Sum each column across the two buckets. "
            "Return only a JSON object with amount and vat as decimal strings. Buckets: "
            +json.dumps(inputs["groups"],sort_keys=True))
    # Existing browser approval, credit gate, one-use hash and no-retry flow.
    preview_result=stage_question(prompt,True)
    with LOCK:
        task=get(preview_result["report_ref"])
        task["v7_review"]={"reference":inputs["reference"],"chatgpt":predictions,
                           "file_sha256":inputs["sha256"]}
    return preview_result

def v7_confirm_review(report_ref,preview_sha256):
    with LOCK:
        task=get(report_ref)
        if "v7_review" not in task:
            raise ValueError("Not a V7 review")
        result=confirm(report_ref,preview_sha256)
        if result["status"]!="completed":
            return result
        parsed,state=parse_review_answer(result.pop("claude_response"))
        result["claude_parse_status"]=state
        try:
            claude=v7.review_totals(parsed)
        except ValueError:
            result["claude_parse_status"]="invalid"
            result["verification_status"]="unverified"
            return result
        review=task["v7_review"]
        result["verification"]=v7.reconcile(review["chatgpt"],claude,review["reference"])
        result["model_result_provenance"]={"chatgpt":"caller_supplied","claude":"approved_provider_response"}
        result["file_sha256"]=review["file_sha256"]
        # A valid approved provider response produces an ephemeral, retrievable JSON report.
        # Cache by response digest to prevent repeated result calls allocating duplicates.
        report_bytes=json.dumps({"kind":"synthetic_v7_verified_review",
            "verification":result["verification"],"model_result_provenance":result["model_result_provenance"],
            "file_sha256":result["file_sha256"]},sort_keys=True,indent=2).encode()
        report_sha=hashlib.sha256(report_bytes).hexdigest()
        artifact=task.get("v7_artifact")
        if artifact and artifact.get("sha256")==report_sha:
            try:
                if v7.v7_resume_transfer(artifact["transfer_ref"])["verified"]:
                    result["report"]=artifact
                    return result
            except ValueError:pass
        try:
            result["report"]=task["v7_artifact"]=v7.stage_synthetic_bytes(report_bytes)
        except (ValueError,OSError):
            result["report"]={"error_code":"REPORT_STAGING_UNAVAILABLE"}
        return result

V7_REVIEW_CALLS={"v7_prepare_review":v7_prepare_review,"v7_confirm_review":v7_confirm_review}
V7_REVIEW_TOOLS=[
    v7.schema("v7_prepare_review","Preview synthetic numeric aggregate review; browser approval required, no send.",
              {**v7.REF,"chatgpt":v7.TOTALS}),
    v7.schema("v7_confirm_review","Retrieve approved review and compare with Python; no send.",CHECK)
]
V7_REVIEW_TOOLS[1]["annotations"]["readOnlyHint"]=True
def _prepare_v8(prompt,source):
    if not (LIVE and MODEL and KEY):raise ValueError("Cloud provider disabled; owner credit approval required")
    return stage_question(prompt,True)
def _result_v8(ref,sha):
    result=confirm(ref,sha)
    if result["status"]=="completed":
        parsed,state=parse_review_answer(result.get("claude_response"))
        if state=="parsed":result["claude"]=parsed
    elif result["status"]=="partial":
        result.update(status="unverified",error_code="PROVIDER_PARTIAL")
    return result
V8_MANAGER=v8.ReviewManager("cloud",_prepare_v8,_result_v8,v7.review_inputs,v7.review_totals,v7.reconcile,v7.stage_synthetic_bytes,v7.v7_resume_transfer)
def _prepare_question(question):
    if not (LIVE and MODEL and KEY):raise ValueError("Cloud provider disabled; owner credit approval required")
    ref=create({"status":"pending","prompt":question,"sha":digest(question),"csrf":secrets.token_urlsafe(32)})
    return {"report_ref":ref,"preview_sha256":digest(question),"claude_preview":question,"approval_url":BASE+"/private-review/"+ref,"external_sent":False}
V8_QUESTIONS=v8.QuestionManager("cloud",_prepare_question,confirm)
def v8_status():
    return v8.contract("cloud",bool(LIVE and MODEL and KEY),v7.v7_status(),v7.v7_file_capabilities())
V8_TOOLS=v8.review_tools(v7.schema,v7.REF,v7.TOTALS,v7.S,v7.I)
V8_CALLS={"v8_status":v8_status,"v8_diagnostics":v8.diagnostics,"v8_prepare_review":V8_MANAGER.prepare,
          "v8_review_result":V8_MANAGER.result,"v8_prepare_question":V8_QUESTIONS.prepare,
          "v8_question_result":V8_QUESTIONS.result,"v8_verify_balance_tree":v8.verify_balance_tree,
          "v8_verify_arithmetic":v8.verify_arithmetic,"v8_download_chunk":v7.v7_download_chunk}
def rpc(message):
    if not isinstance(message,dict) or message.get("jsonrpc")!="2.0": return demo_rpc(message)
    if "id" not in message:return None
    method=message.get("method"); ident=message.get("id"); p=message.get("params",{})
    if not isinstance(p,dict):return demo_rpc(message)
    if method=="tools/list":
        import copy
        available=v8.gate_question_tools(copy.deepcopy(TOOLS+(FILE_TOOLS if file_enabled() else [])+(v7.TOOLS+V7_REVIEW_TOOLS+V8_TOOLS if v7.enabled() else [])))
        if parity_enabled():
            for t in available:
                if t["name"] in ("blind_inputs","preview_files"):
                    t["inputSchema"]["properties"]["files"]["maxItems"]=4
                    t["description"]="Compare 2–4 aligned numeric synthetic CSV tables, first as baseline; each batch separately approved."
                if t["name"]=="next_inputs":
                    t["description"]="Get next sequential synthetic aggregate batch; no external call."
                    t["annotations"]["readOnlyHint"]=False
                if t["name"]=="export_report":t["description"]="Return JSON/CSV and authenticated expiring download page for HTML, XLSX, DOCX, PDF."
        if cloud_files.public_enabled():
            for t in available:
                if t["name"] in ("file_upload_start","file_analyze_inline"):
                    t["inputSchema"]["properties"]["public_data"]=B
                    t["description"]="Synthetic files, or explicitly attested public non-confidential files (synthetic=false, public_data=true). No personal data; no Claude send."
        return {"jsonrpc":"2.0","id":ident,"result":{"tools":available}}
    if method=="initialize":
        r=demo_rpc(message);r["result"]["serverInfo"]={"name":"ask-claude-cloud-private",
            "version":v7.VERSION if v7.enabled() else VERSION,
            # The name is fixed for cached connectors, so it still says neither the
            # generation nor the contract. These two say both, without a rename.
            "generation":"v8" if v7.enabled() else "v6",
            "contract":v8.CONTRACT if v7.enabled() else None};return r
    if method!="tools/call" or (isinstance(p.get("name"),str) and p.get("name") in HANDLERS): return demo_rpc(message)
    def invoke():
        name=p["name"]
        if v7.enabled() and name in V8_CALLS:
            f=V8_CALLS[name]
        elif v7.enabled() and name in V7_REVIEW_CALLS:
            f=V7_REVIEW_CALLS[name]
        elif v7.enabled() and name in v7.CALLS:
            f=v7.CALLS[name]
        else:
            f=FILE_CALLS[name] if file_enabled() and name in FILE_CALLS else CALLS[name]
        args=p.get("arguments",{})
        if not isinstance(args,dict):raise ValueError("Invalid arguments")
        return f(**args)
    return {"jsonrpc":"2.0","id":ident,"result":v8.tool_result(invoke,{},v7.safe_tool_error)}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup(); self.connection.settimeout(15)
    def do_GET(self):
        # Loopback only. OAuth discovery uses absent metadata (404), and GET
        # on stateless Streamable HTTP MCP means no standalone SSE stream (405).
        if self.path=="/mcp":
            self.send_response(405);self.send_header("Allow","POST");self.send_header("Content-Length","0");self.end_headers()
        else:
            self.send_error(404)
    def do_POST(self):
        if self.path!="/mcp": self.send_error(404);return
        if self.headers.get("Origin"): self.send_error(403);return
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"): self.send_error(415);return
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=150000 or self.headers.get_content_type()!="application/json": raise ValueError()
            raw=self.rfile.read(size)
            if len(raw)!=size:raise ValueError()
            result=rpc(json.loads(raw))
            body=json.dumps(result).encode() if result is not None else b""
            self.send_response(200 if result is not None else 202);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        except (ValueError,RecursionError):self.send_error(400)
def start(port=18765):
    server=v8.ExclusiveLoopbackServer(("127.0.0.1",port),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server

