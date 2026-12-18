"""V7 private staging for synthetic or explicitly approved public data. No raw-file provider dispatch."""
import base64
import binascii
import copy
import csv
from decimal import Decimal
import hashlib
import importlib.util
import sys
import json
import subprocess
import cloud_files
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from v7_transfer import append_chunk, verify_transfer, verify_replayed_chunk
from v7_exchange import manifest
from v7_file_engine import csv_reference, STREAM_FORMATS, STREAM_MAX_BYTES, STREAM_MAX_CELLS, STREAM_MAX_LINE
from v7_verification import reconcile

from v8_core import VERSION, CONTRACT, BOOT
CHUNK = 64 * 1024  # fits current 150000-byte JSON-RPC transport
QUOTA = 32 * 1024 * 1024
MAX_TRANSFERS = 8
TTL = 600
LOCK = threading.RLock()
STATE = {}
ROOT = tempfile.TemporaryDirectory(prefix="ask-claude-v7-")
LOCAL_RESUME_STORE=None

def enable_local_resume(root):
    """Explicit owner CLI option only; never enabled on a cloud service."""
    global LOCAL_RESUME_STORE
    from v7_resume_store import ResumeStore
    with LOCK:
        if STATE or LOCAL_RESUME_STORE is not None:
            raise ValueError("Local staging must be configured before transfers")
        store=ResumeStore(root,TTL,QUOTA,MAX_TRANSFERS)
        try:
            STATE.update(store.restore())
        except Exception:
            store.close();raise
        LOCAL_RESUME_STORE=store
        _start_sweeper()

def _journal(ref,t):
    if LOCAL_RESUME_STORE is not None:
        LOCAL_RESUME_STORE.save(ref,t)

SHA = re.compile(r"[0-9a-f]{64}")
def safe_tool_error(exc):
    """Stable, sanitized diagnostics; never echo raw paths, row contents or credentials."""
    message=str(exc).lower()
    rules=(
        (("unknown or expired transfer","unknown/expired","unknown transfer"),"TRANSFER_UNAVAILABLE","Transfer unavailable; re-stage original bytes and verify SHA-256.",False),
        (("busy",),"WORKER_BUSY","A bounded worker is busy; retry the non-provider analysis when available.",True),
        (("timed out","timeout"),"WORKER_TIMEOUT","Bounded worker timed out; reduce the fixture size.",False),
        (("integrity failed","offset inconsistent","unexpected worker","unexpected reader"),"INTEGRITY_ERROR","File integrity or transfer state mismatch; release and re-stage.",False),
        (("sha-256","sha256","digest","hash"),"INVALID_HASH","SHA-256 verification failed; inspect the original bytes and chunk boundaries.",False),
        (("offset","replay"),"INVALID_OFFSET","Offset or replay was rejected; query the committed offset.",False),
        (("verify transfer","verify file","verified","verify a synthetic"),"NOT_VERIFIED","A complete, verified transfer is required.",False),
        (("scope","synthetic data only","synthetic fixtures","public staging"),"SCOPE_REJECTED","Data classification or scope is not permitted.",False),
        # Before the generic limit rule: the same request_id with different inputs
        # is a caller mistake, not a rejected request, and used to read as REQUEST_REJECTED.
        (("request id reused",),"REQUEST_ID_CONFLICT","This review request id is already committed to different inputs; use a new id.",False),
        (("minimum rows",),"MINIMUM_ROWS_REQUIRED","Too few numeric data rows for a blind review; see review_row_bounds in the contract.",False),
        # The free-text question path. Four causes used to collapse into one
        # REQUEST_REJECTED, so a caller could not tell a missing attestation from text
        # the runtime would never accept. Each keeps its own code, as on the review path.
        (("standalone questions are not enabled",),"QUESTIONS_NOT_ENABLED","Standalone questions are off for this runtime; the owner must set V8_STANDALONE_QUESTIONS=approved before one can be staged.",False),
        (("question attestation required",),"ATTESTATION_REQUIRED","Set public_nonconfidential to true to declare the question text non-confidential. The runtime does not classify content.",False),
        (("question length rejected",),"QUESTION_LENGTH_REJECTED","The question is empty or longer than the published limit; see standalone_questions in the contract.",False),
        (("question text rejected",),"QUESTION_TEXT_REJECTED","The question text contains control characters or is not valid UTF-8.",False),
        (("question request id rejected",),"INVALID_REQUEST_ID","The request id must be 8 to 80 characters of letters, digits, underscore or hyphen.",False),
        (("reviews disabled","provider disabled"),"PROVIDER_NOT_CONFIGURED","The Claude provider is off for this runtime; the owner must enable it before a review can be staged.",False),
        # Each pattern names the limit it means. A bare "limit" also matched the word
        # "delimiter", so malformed CSV and JSON were reported as LIMIT_EXCEEDED.
        (("quota","bounded transfer","row limit","cell limit","length limit","parser limit",
          "resource limit","size limit","limit exceeded","reader's limits","too large"),
         "LIMIT_EXCEEDED","Input, parser or resource limit exceeded; see file capabilities.",False),
        (("invalid file format","could not be read","could not read this content","unreadable reply",
          "delimiter","unterminated","unexpected end of data","row width","empty table","empty stream",
          "newline inside string","new-line character","unquoted field","expecting","extra data",
          "invalid control character","invalid \\escape"),
         "INVALID_FILE_FORMAT","The file content is malformed or does not match the declared format.",False),
        (("numeric","non-finite","nonfinite","amount","malformed row","header"),"INVALID_NUMERIC_DATA","Invalid or incomplete numeric data; no trusted aggregate was produced.",False),
        (("format","reader","parse","unsupported"),"PARSER_REJECTED","The format is unsupported, malformed or rejected by the bounded reader.",False),
    )
    for patterns,code,public,retryable in rules:
        if any(p in message for p in patterns):
            return {"error":public,"error_code":code,"retryable":retryable}
    return {"error":"Invalid or unsupported request; inspect the operation and allowed parameters.",
            "error_code":"REQUEST_REJECTED","retryable":False}

def enabled():
    return os.getenv("CLOUD_V7_EXCHANGE") == "approved"

def public_staging_enabled():
    return enabled() and cloud_files.public_enabled() and os.getenv("CLOUD_V7_PUBLIC_STAGING")=="approved"

SWEEPER=None
def _remove(ref,task):
    if LOCAL_RESUME_STORE is not None:
        LOCAL_RESUME_STORE.remove(ref)
    else:
        task["path"].unlink(missing_ok=True)
    if "audio_ref" in task:
        with cloud_files.LOCK:
            cloud_files.STATE.pop(task["audio_ref"],None)
    del STATE[ref]

def _prune():
    for ref, task in list(STATE.items()):
        if task["expiry"] <= time.monotonic():
            try:_remove(ref,task)
            except OSError:continue  # retry deletion on the next sweep

def _start_sweeper():
    global SWEEPER
    if SWEEPER is not None and SWEEPER.is_alive():return
    def run():
        while True:
            time.sleep(10)
            with LOCK:_prune()
    SWEEPER=threading.Thread(target=run,daemon=True,name="v7-staging-expiry")
    SWEEPER.start()

def _get(ref,allow_revoked=False):
    _prune()
    if not isinstance(ref, str) or ref not in STATE:
        raise ValueError("Unknown or expired transfer")
    task=STATE[ref]
    if task["scope"]!="synthetic" and not public_staging_enabled() and not allow_revoked:
        raise ValueError("Public staging disabled")
    return task

def v7_status():
    with LOCK:
        _prune()
        return {"version":VERSION, "contract":CONTRACT, "runtime_instance":BOOT, "enabled":enabled(), "synthetic_only":not public_staging_enabled(),
                "public_nonconfidential_staging_enabled":public_staging_enabled(),
                "max_chunk_bytes":CHUNK,"global_staging_quota_bytes":QUOTA,
                "ttl_seconds":TTL,"raw_provider_dispatch":False,
                "idempotent_chunk_replay":True,"resume_survives_process_restart":LOCAL_RESUME_STORE is not None,
                "requires_browser_approval":True,"active_transfers":len(STATE),"comparison_tolerance":"0","restart_recovery":("local synthetic journal within TTL; re-verify complete bytes" if LOCAL_RESUME_STORE else "re-stage original bytes after expiry or service restart")}

def v7_self_test():
    """Pure synthetic arithmetic smoke test; no storage, API or network."""
    fixture={"amount":"300","vat":"45"}
    matched=reconcile(fixture,{"amount":"300.00","vat":"45.0"},fixture)["passed"]
    detected=not reconcile({"amount":"299.99","vat":"45"},fixture,fixture)["passed"]
    return {"passed":matched and detected,"matched_fixture":matched,
            "detected_mismatch":detected,"external_calls":0,"scope":"synthetic_in_process"}

def v7_upload_start(size, sha256, synthetic,public_data=False):
    if synthetic is True and public_data is False:
        scope="synthetic"
    elif synthetic is False and public_data is True and public_staging_enabled():
        scope="public_nonconfidential"
    else:
        raise ValueError("Explicit approved data scope required")
    if type(size) is not int or not 0 <= size <= QUOTA:
        raise ValueError("Bounded transfer required")
    if not isinstance(sha256,str) or not SHA.fullmatch(sha256):
        raise ValueError("Invalid SHA-256")
    with LOCK:
        _prune()
        if len(STATE) >= MAX_TRANSFERS or sum(t["size"] for t in STATE.values())+size > QUOTA:
            raise ValueError("Staging quota exceeded")
        ref=secrets.token_urlsafe(32)
        if LOCAL_RESUME_STORE is not None and scope!="synthetic":raise ValueError("Synthetic local resume only")
        path=LOCAL_RESUME_STORE.path(ref) if LOCAL_RESUME_STORE else Path(ROOT.name)/ref
        path.touch(mode=0o600,exist_ok=False)
        STATE[ref]={"path":path,"size":size,"sha":sha256,"offset":0,"verified":False,
                    "expiry":time.monotonic()+TTL,"scope":scope}
        if LOCAL_RESUME_STORE is not None:
            STATE[ref]["_prefix"]=hashlib.sha256()
            try:_journal(ref,STATE[ref])
            except (ValueError,OSError):
                _remove(ref,STATE[ref]);raise
        _start_sweeper()
        return {"transfer_ref":ref,"offset":0,"max_chunk_bytes":CHUNK,"data_scope":scope}

def v7_upload_chunk(transfer_ref, offset, data_base64, sha256):
    if not isinstance(data_base64,str) or len(data_base64)>4*((CHUNK+2)//3):
        raise ValueError("Chunk too large")
    try:
        raw=base64.b64decode(data_base64,validate=True)
    except (binascii.Error,ValueError) as exc:
        raise ValueError("Invalid base64") from exc
    with LOCK:
        t=_get(transfer_ref)
        if type(offset) is not int or offset<0 or offset>t["offset"] or offset+len(raw)>t["size"]:
            raise ValueError("Invalid offset or transfer state")
        if t["path"].stat().st_size!=t["offset"]:
            raise ValueError("Staging offset inconsistent; release and restart transfer")
        if offset<t["offset"]:
            verify_replayed_chunk(t["path"],offset,raw,sha256,t["offset"],max_chunk=CHUNK)
            replayed=True
        else:
            if t["verified"]:
                raise ValueError("Verified transfer cannot be changed")
            t["offset"]=append_chunk(t["path"],offset,raw,sha256,max_chunk=CHUNK)
            if LOCAL_RESUME_STORE is not None:t["_prefix"].update(raw)
            replayed=False
        t["expiry"]=time.monotonic()+TTL
        try:_journal(transfer_ref,t)
        except (ValueError,OSError):
            _remove(transfer_ref,t);raise
        return {"offset":t["offset"],"replayed":replayed}

def v7_resume_transfer(transfer_ref):
    with LOCK:
        t=_get(transfer_ref)
        if t["path"].stat().st_size!=t["offset"]:
            raise ValueError("Staging offset inconsistent; release and restart transfer")
        return {"offset":t["offset"],"size":t["size"],"verified":t["verified"],
                "remaining_bytes":t["size"]-t["offset"],"complete":t["offset"]==t["size"]}

def v7_verify_transfer(transfer_ref):
    with LOCK:
        t=_get(transfer_ref)
        if t["path"].stat().st_size!=t["offset"]:
            t["verified"]=False
            raise ValueError("Staging offset inconsistent; release and restart transfer")
        t["verified"]=t["offset"]==t["size"] and verify_transfer(t["path"],t["size"],t["sha"])
        result={"verified":t["verified"],"external_sent":False,"data_scope":t["scope"]}
        if t["verified"]:
            m=manifest(t["path"],"chatgpt","claude","synthetic") if t["scope"]=="synthetic" else {"version":1,"size":t["size"],"sha256":t["sha"],"sender":"chatgpt","recipient":"local_analysis","classification":"public_nonconfidential"}
            # Internal filename is a bearer reference; never return it in a manifest.
            m.pop("filename",None)
            result["manifest"]=m
        return result

def _reference(transfer_ref):
    t=_get(transfer_ref)
    if not t["verified"]:
        raise ValueError("Verify transfer first")
    if not verify_transfer(t["path"],t["size"],t["sha"]):
        t["verified"]=False
        raise ValueError("Staging integrity failed")
    return csv_reference(t["path"],["amount","vat"])

def v7_csv_reference(transfer_ref):
    with LOCK:
        return _reference(transfer_ref)

def v7_triple_verification(transfer_ref, chatgpt, claude):
    # Caller supplies model totals; never represent them as authenticated provider results.
    with LOCK:
        result=reconcile(chatgpt,claude,_reference(transfer_ref)["totals"])
        result["model_result_provenance"]="caller_supplied_unverified"
        return result

MIN_REVIEW_ROWS = 2
MAX_REVIEW_ROWS = 1000
REVIEW_AMOUNT = re.compile(r"-?[0-9]{1,12}(?:\.[0-9]{1,2})?\Z")
REVIEW_TOTAL = re.compile(r"-?[0-9]{1,18}(?:\.[0-9]{1,2})?\Z")

def review_totals(values):
    if not isinstance(values,dict) or set(values)!={"amount","vat"}:
        raise ValueError("Both totals required")
    if any(not isinstance(x,str) or not REVIEW_TOTAL.fullmatch(x) for x in values.values()):
        raise ValueError("Use bounded decimal strings")
    return {key:str(Decimal(value)) for key,value in values.items()}

def review_inputs(transfer_ref):
    """Allow only synthetic numeric CSV aggregates, never raw file text."""
    with LOCK:
        t=_get(transfer_ref)
        if t["scope"]!="synthetic" or not t["verified"] or t["size"]>128*1024:
            raise ValueError("Verified small numeric synthetic CSV required")
        if not verify_transfer(t["path"],t["size"],t["sha"]):
            t["verified"]=False
            raise ValueError("Staging integrity failed")
        groups=[{"amount":Decimal(0),"vat":Decimal(0)} for _ in range(2)]
        count=0
        with t["path"].open(encoding="utf-8-sig",newline="") as stream:
            reader=csv.reader(stream,strict=True)
            if next(reader,None)!=["amount","vat"]:
                raise ValueError("Exact numeric header required")
            for row in reader:
                if len(row)!=2 or not all(REVIEW_AMOUNT.fullmatch(x) for x in row):
                    raise ValueError("Numeric rows only")
                if count>=MAX_REVIEW_ROWS:
                    raise ValueError(f"Review row limit exceeded: at most {MAX_REVIEW_ROWS} numeric data rows")
                for key,value in zip(("amount","vat"),row):
                    groups[count%2][key]+=Decimal(value)
                count+=1
        # Two buckets, filled round-robin, so two data rows is the real minimum:
        # at three rows the buckets hold two and one, which still sums exactly.
        if count<MIN_REVIEW_ROWS:
            raise ValueError(f"Minimum rows required: at least {MIN_REVIEW_ROWS} numeric data rows")
        reference=_reference(transfer_ref)["totals"]
        if any(sum(g[k] for g in groups)!=Decimal(reference[k]) for k in reference):
            raise ValueError("Staging integrity failed")
        return {"groups":[{k:str(v) for k,v in g.items()} for g in groups],
                "reference":reference,"sha256":t["sha"]}

# Treat source and configuration files as literal UTF-8 text, never execute.
TEXT_ALIASES=frozenset(("log","sql","yaml","yml","ini","cfg","toml","html","css",
                        "py","js","ts","java","c","cpp","cs","sh","ps1","r"))

def media_readiness():
    """Non-secret preflight only; model hashes are checked during actual use."""
    import cloud_media
    modules={name:importlib.util.find_spec(name) is not None for name in
             ("numpy","tesserocr","pypdfium2","pywhispercpp","imageio_ffmpeg")}
    assets={name:(cloud_media.ASSETS/name).is_file() for name in cloud_media.ASSET_HASHES}
    try:
        executable=cloud_media.ffmpeg_executable()
        decoder=bool(executable)
    except (ValueError,OSError,RuntimeError):
        decoder=False
    return {"media_enabled":cloud_files.media_enabled(),
            "ffmpeg_available":decoder,"modules_present":modules,"model_files_present":assets,
            "ocr_prerequisites_present":modules["tesserocr"] and assets["eng.traineddata"] and assets["ara.traineddata"],
            "speech_prerequisites_present":decoder and modules["numpy"] and modules["pywhispercpp"] and assets["ggml-tiny-q5_1.bin"],
            "asset_hashes_verified_on_use":True}

CAPS_TTL_SECONDS=5.0
_CAPS={}
_CAPS_LOCK=threading.Lock()

def reset_capability_cache():
    """Forget the cached capability answer. For tests that change what it probes."""
    with _CAPS_LOCK:
        _CAPS.clear()

def v7_file_capabilities():
    """Cached for CAPS_TTL_SECONDS. On Linux this asks the import system about several
    optional parsers and runs the media preflight on every call, which dominated
    v8_status under concurrency. Every probe is a preflight; asset hashes are still
    verified on use, so a stale answer cannot let an unverified model run."""
    key=(os.getenv("CLOUD_MEDIA_PREVIEW"),os.getenv("CLOUD_PUBLIC_FILE_PREVIEW"),
         os.getenv("CLOUD_LARGE_UPLOAD_PREVIEW"),os.getenv("CLOUD_ASYNC_SPEECH_PREVIEW"),
         os.getenv("CLOUD_SPEECH_PREVIEW"),os.getenv("CLOUD_V7_EXCHANGE"),os.getenv("PATH"))
    now=time.monotonic()
    with _CAPS_LOCK:
        cached=_CAPS.get(key)
        if cached is not None and cached[0]>now:
            return copy.deepcopy(cached[1])
    answer=_file_capabilities_uncached()
    with _CAPS_LOCK:
        _CAPS.clear()
        _CAPS[key]=(now+CAPS_TTL_SECONDS,answer)
    return copy.deepcopy(answer)

def _file_capabilities_uncached():
    if sys.platform=="win32":
        return {"synthetic_only":True,"public_nonconfidential_staging_enabled":False,
                "worker_platform_supported":True,"worker_mode":"windows_bounded_streaming",
                "native_formats":{k:cloud_files.KINDS[k] for k in sorted(STREAM_FORMATS)},
                "plain_text_formats":sorted(TEXT_ALIASES),"missing_python_dependencies":{},
                "media_readiness":{"media_enabled":False},"max_staged_bytes":QUOTA,
                "max_analysis_bytes":0,"streaming_formats":sorted(STREAM_FORMATS|TEXT_ALIASES),
                "max_streaming_analysis_bytes":min(QUOTA,STREAM_MAX_BYTES),
                "streaming_table_limits":{"max_cells":STREAM_MAX_CELLS,"max_columns":64,"max_record_characters":STREAM_MAX_LINE,"quoted_multiline_records":True},
                "review_row_bounds":{"min_rows":MIN_REVIEW_ROWS,"max_rows":MAX_REVIEW_ROWS,"aggregate_buckets":2},
                "analysis_scope":"synthetic UTF-8 text and table streaming only",
                "limitations":["No native Windows Office, PDF, image, audio, archive or video parsing.",
                               "Fixed-size parser buffers and 22-second parent timeout; POSIX memory/CPU rlimits unavailable.",
                               "Text and numeric summaries only; no code execution or provider calls."],
                "external_provider_calls":0}
    caps=cloud_files.capabilities()
    native=dict(caps["formats"])
    missing={}
    for module,formats in (("xlrd",("xls",)),("pypdf",("pdf",)),
                           ("PIL",("png","jpg","jpeg","webp","gif","bmp","tif","tiff"))):
        if importlib.util.find_spec(module) is None:
            for ext in formats:
                missing[ext]=module
                native.pop(ext,None)
    return {"synthetic_only":not public_staging_enabled(),"public_nonconfidential_staging_enabled":public_staging_enabled(),"worker_platform_supported":sys.platform.startswith("linux"),
            "native_formats":native,"plain_text_formats":sorted(TEXT_ALIASES),
            "missing_python_dependencies":missing,
            "media_readiness":media_readiness() if caps["media_enabled"] else {"media_enabled":False},
            "max_staged_bytes":QUOTA,"max_analysis_bytes":caps["max_upload_bytes"],
            "streaming_formats":sorted(STREAM_FORMATS | TEXT_ALIASES),
            "max_streaming_analysis_bytes":min(QUOTA,STREAM_MAX_BYTES),
            "streaming_table_limits":{"max_cells":STREAM_MAX_CELLS,"max_columns":64,"max_record_characters":STREAM_MAX_LINE,"quoted_multiline_records":True},
            "review_row_bounds":{"min_rows":MIN_REVIEW_ROWS,"max_rows":MAX_REVIEW_ROWS,"aggregate_buckets":2},
            "analysis_scope":"bounded previews; large UTF-8 text/table streaming; not full-document semantic analysis",
            "limitations":caps["limitations"],"external_provider_calls":0}

def _stream_worker(source, parser_format):
    # Queue for the single analysis worker rather than refusing the moment it is taken.
    if not cloud_files.acquire_slot():
        raise ValueError("Analysis worker busy")
    try:
        env={key:os.environ[key] for key in ("PATH","LANG","LC_ALL","SYSTEMROOT","WINDIR") if key in os.environ}
        command=[sys.executable,"-I",str(Path(__file__).with_name("v7_file_engine.py").resolve()),parser_format]
        r=subprocess.run(command,stdin=source,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,timeout=22,check=False)
        if len(r.stdout)>64*1024:
            raise ValueError("Streaming parser output size limit exceeded")
        if r.returncode==2:
            raise ValueError("Streaming parser record or cell limit exceeded")
        if r.returncode:
            raise ValueError("Invalid file format: the streaming parser could not read this content")
        return json.loads(r.stdout)
    except (OSError,subprocess.TimeoutExpired):
        raise ValueError("Streaming analysis unavailable or timed out") from None
    finally:
        cloud_files.SLOTS.release()

def v7_analyze_file(transfer_ref,format):
    """Run permitted staged bytes through the existing isolated parser."""
    if not (sys.platform.startswith("linux") or sys.platform=="win32"):
        raise ValueError("Unsupported analysis worker platform")
    if not isinstance(format,str) or not re.fullmatch(r"[a-z0-9]{1,12}",format):
        raise ValueError("Invalid format")
    caps=v7_file_capabilities()
    parser_format="txt" if format in TEXT_ALIASES else format
    if parser_format not in caps["native_formats"]:
        raise ValueError("Unsupported format/dependency")
    with LOCK:
        t=_get(transfer_ref)
        if sys.platform=="win32" and t["scope"]!="synthetic":
            raise ValueError("Windows worker accepts only synthetic fixtures")
        stream_mode=parser_format in STREAM_FORMATS
        limit=caps["max_streaming_analysis_bytes"] if stream_mode else caps["max_analysis_bytes"]
        # Two separate causes, so NOT_VERIFIED no longer swallows a size overrun.
        if not t["verified"]:
            raise ValueError("Verify file before analysis")
        if not 0<t["size"]<=limit:
            raise ValueError("Analysis size limit exceeded for this parser")
        expected=t["sha"]
        scope=t["scope"]
        if stream_mode:
            source=t["path"].open("rb")
        else:
            source=None
        if not stream_mode:
            raw=t["path"].read_bytes()
            if hashlib.sha256(raw).hexdigest()!=expected:
                raise ValueError("Staging integrity failed")
        if not stream_mode and cloud_files.async_format(parser_format):
            if not caps["media_readiness"]["speech_prerequisites_present"]:
                raise ValueError("Speech runtime/model unavailable")
            if "audio_ref" in t:
                if t["audio_format"]!=parser_format:
                    raise ValueError("Transfer already bound to another audio format")
                return {"status":"queued_or_completed","transfer_ref":transfer_ref,"poll_tool":"v7_audio_result","external_calls":0}
            queued=cloud_files.queue_audio(parser_format,raw,scope=scope)
            t.update(audio_ref=queued["file_ref"],audio_format=parser_format,expiry=time.monotonic()+TTL)
            return {"status":"processing","transfer_ref":transfer_ref,"poll_tool":"v7_audio_result","external_calls":0}
    if stream_mode:
        with source:
            result=_stream_worker(source,parser_format)
        with LOCK:
            current=_get(transfer_ref)
            if current["sha"]!=expected or current["size"]!=result.get("bytes"):
                raise ValueError("Streaming transfer changed")
    else:
        result=cloud_files.bounded_analyze(parser_format,raw)
    if result.get("sha256")!=expected or result.get("external_calls")!=0:
        raise ValueError("Unexpected worker result")
    result.update(requested_format=format,parser_format=parser_format,
                  data_scope=scope,synthetic_only=scope=="synthetic",analysis_kind="streaming_summary" if stream_mode else "bounded_preview")
    return result

def v7_audio_result(transfer_ref):
    with LOCK:
        t=_get(transfer_ref)
        if "audio_ref" not in t:
            raise ValueError("No staged audio job")
        response=cloud_files.result(t["audio_ref"])
        result={"status":response["status"],"transfer_ref":transfer_ref,"external_calls":0}
        if response["status"]=="completed":
            data=response["result"]
            if data.get("sha256")!=t["sha"] or data.get("external_calls")!=0 or data.get("synthetic_only") is not (t["scope"]=="synthetic"):
                raise ValueError("Unexpected speech worker result")
            result["analysis"]=data["analysis"]
            result["format"]=t["audio_format"]
            result["data_scope"]=t["scope"]
        elif response["status"]=="failed":
            result["reason"]="resource or format limit; no automatic retry"
        return result

def v7_release_transfer(transfer_ref):
    with LOCK:
        t=_get(transfer_ref,allow_revoked=True)
        _remove(transfer_ref,t)
        return {"released":True}

def v7_download_chunk(transfer_ref, offset=0, length=None):
    """Verified synthetic bytes only, never public files or provider credentials."""
    length=CHUNK if length is None else length
    if type(offset) is not int or type(length) is not int or offset<0 or not 0<length<=CHUNK:
        raise ValueError("Invalid offset or download limit")
    with LOCK:
        t=_get(transfer_ref)
        if not t["verified"] or t["scope"]!="synthetic":raise ValueError("Verified synthetic scope required")
        if offset>t["size"] or t["path"].stat().st_size!=t["size"]:raise ValueError("Offset or staging integrity failed")
        with t["path"].open("rb") as f:
            f.seek(offset);data=f.read(length)
        return {"offset":offset,"bytes":len(data),"data_base64":base64.b64encode(data).decode(),
                "chunk_sha256":hashlib.sha256(data).hexdigest(),"file_size":t["size"],"file_sha256":t["sha"],
                "complete":offset+len(data)>=t["size"]}

def stage_synthetic_bytes(raw):
    """Generate an ephemeral verified artifact from trusted synthetic report data."""
    digest=hashlib.sha256(raw).hexdigest()
    ref=v7_upload_start(len(raw),digest,True)["transfer_ref"]
    try:
        for off in range(0,len(raw),CHUNK):
            part=raw[off:off+CHUNK]
            v7_upload_chunk(ref,off,base64.b64encode(part).decode(),hashlib.sha256(part).hexdigest())
        if not v7_verify_transfer(ref)["verified"]:raise ValueError("Report staging integrity failed")
        return {"transfer_ref":ref,"bytes":len(raw),"sha256":digest}
    except Exception:
        v7_release_transfer(ref)
        raise

CALLS={f.__name__:f for f in (v7_status,v7_self_test,v7_upload_start,v7_upload_chunk,v7_resume_transfer,
    v7_verify_transfer,v7_csv_reference,v7_triple_verification,v7_file_capabilities,v7_analyze_file,v7_audio_result,v7_release_transfer,v7_download_chunk)}
S={"type":"string"}; I={"type":"integer"}; B={"type":"boolean"}
REF={"transfer_ref":S}
TOTALS={"type":"object","properties":{"amount":S,"vat":S},"required":["amount","vat"],"additionalProperties":False}
def schema(name,description,props):
    return {"name":name,"description":description,"inputSchema":{"type":"object",
        "properties":props,"required":list(props),"additionalProperties":False},
        "annotations":{"readOnlyHint":name in {"v7_status","v7_self_test","v7_resume_transfer","v7_csv_reference","v7_triple_verification","v7_file_capabilities","v7_audio_result","v7_download_chunk"},
                       "destructiveHint":name=="v7_release_transfer"}}
TOOLS=[
    schema("v7_status","Private V7 staging status and approved data scope.",{}),
    schema("v7_self_test","Run pure synthetic reconciliation smoke test without external calls.",{}),
    schema("v7_upload_start","Reserve staging for synthetic data or separately enabled public non-confidential data; no private or personal data.",{"size":I,"sha256":S,"synthetic":B,"public_data":B}),
    schema("v7_upload_chunk","Append verified permitted bytes or acknowledge an identical committed byte range; no provider transmission.",{**REF,"offset":I,"data_base64":S,"sha256":S}),
    schema("v7_resume_transfer","Read committed offset, remaining bytes, completeness and verification state.",REF),
    schema("v7_verify_transfer","Verify complete staged file and return exchange metadata only.",REF),
    schema("v7_csv_reference","Compute local totals for synthetic amount,vat CSV.",REF),
    schema("v7_triple_verification","Compare caller-supplied model totals with local CSV totals; no model call.",{**REF,"chatgpt":TOTALS,"claude":TOTALS}),
    schema("v7_file_capabilities","List configured bounded permitted file parsers and text aliases.",{}),
    schema("v7_analyze_file","Analyze verified staged permitted bytes in a bounded worker; no external provider calls.",{**REF,"format":S}),
    schema("v7_audio_result","Poll staged asynchronous synthetic audio job; no remote provider.",REF),
    schema("v7_release_transfer","Delete temporary staged data.",REF),
    schema("v7_download_chunk","Read verified synthetic staged bytes in SHA-256 checked chunks; no provider call.",{**REF,"offset":I,"length":I}),
]

# Public attestation is optional for backward-compatible synthetic uploads.
for tool in TOOLS:
    if tool["name"]=="v7_upload_start":tool["inputSchema"]["required"]=["size","sha256","synthetic"]
    if tool["name"]=="v7_download_chunk":tool["inputSchema"]["required"]=["transfer_ref"]

