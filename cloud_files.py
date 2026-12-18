"""Synthetic-only file preview. No file paths, URLs, persistent files, or model calls."""
import base64, csv, hashlib, io, json, math, os, re, secrets, signal, subprocess, sys, threading, time, zipfile
from decimal import Decimal, InvalidOperation
from email.parser import BytesParser
from email.policy import default
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

def media_enabled():
    return os.getenv("CLOUD_MEDIA_PREVIEW")=="approved"
def large_enabled():
    return media_enabled() and os.getenv("CLOUD_LARGE_UPLOAD_PREVIEW")=="approved"
def async_speech_enabled():
    return media_enabled() and os.getenv("CLOUD_ASYNC_SPEECH_PREVIEW")=="approved"
def public_enabled():
    return media_enabled() and os.getenv("CLOUD_PUBLIC_FILE_PREVIEW")=="approved"
def data_scope(synthetic,public_data=False):
    if synthetic is True and public_data is False:return "synthetic"
    if synthetic is False and public_data is True and public_enabled():return "public_nonconfidential"
    raise ValueError("Explicit synthetic or approved public non-confidential scope required")
def scoped(result,scope):
    result["synthetic_only"]=scope=="synthetic"
    result["data_scope"]=scope
    return result
def upload_limit(): return (10 if large_enabled() else 5 if media_enabled() else 1)*1024*1024
# Must equal v8_core.ANALYSIS_MAX_BYTES and v7_local_files.MAX_LOCAL_BYTES. A literal
# and not an import: this file is also spawned as an isolated child worker with
# `python -I`, which keeps its directory off sys.path so untrusted file bytes cannot
# plant a sibling module. test_both_runtimes_share_one_analysis_ceiling enforces the match.
MAX_BYTES=10*1024*1024 # shared ceiling; upload_limit applies this runtime's feature gate
MAX_INLINE=96*1024
MAX_ZIP_BYTES=8*1024*1024
MAX_TEXT=2500
MAX_CELLS=10000
TTL=600
KINDS={
 "csv":"Delimited table","tsv":"Tab-delimited table","txt":"Plain text","md":"Markdown as text",
 "json":"Structured JSON","xml":"XML structure","xlsx":"Excel workbook","xls":"Legacy Excel workbook",
 "docx":"Word document","pptx":"PowerPoint presentation","odt":"OpenDocument text",
 "ods":"OpenDocument spreadsheet","odp":"OpenDocument presentation","pdf":"Text-based PDF",
 "png":"Image statistics","jpg":"Image statistics","jpeg":"Image statistics","webp":"Image statistics",
 "gif":"Image statistics (first frame)","bmp":"Image statistics","tif":"Image statistics (first frame)",
 "tiff":"Image statistics (first frame)","wav":"Audio metadata only"}
STATE={}
LOCK=threading.RLock()
SLOTS=threading.BoundedSemaphore(1)
# One analysis worker at a time is the memory bound and stays. Callers queue for it
# instead of being refused the instant it is taken: analyses are short, the HTTP server
# already caps concurrent connections, so the queue depth is bounded by that. A caller
# that waits this long still gets WORKER_BUSY, so the fail-closed contract is unchanged.
SLOT_WAIT_SECONDS=10.0

def acquire_slot(timeout=SLOT_WAIT_SECONDS):
    """Wait for the analysis worker. False means the wait ran out, not that it is free."""
    return SLOTS.acquire(timeout=timeout)

def formats():
    if not media_enabled():return KINDS.copy()
    from cloud_media import MEDIA_FORMATS,speech_enabled
    media={k:(v if (speech_enabled() or async_speech_enabled()) else ("Video frame and audio metadata preview" if k in ("mp4","mov","webm") else "Audio metadata and signal preview")) for k,v in MEDIA_FORMATS.items()}
    return {**KINDS,**{k:"Image statistics and first-frame OCR" for k in ("png","jpg","jpeg","webp","gif","bmp","tif","tiff")},**media,"pdf":"Text and bounded scanned PDF OCR","wav":("Audio metadata and transcription preview" if (speech_enabled() or async_speech_enabled()) else "Audio metadata and signal preview")}
def capabilities():
    return {"synthetic_only":not public_enabled(),"public_nonconfidential_enabled":public_enabled(),"formats":formats(),"max_upload_bytes":upload_limit(),"max_inline_bytes":MAX_INLINE,
            "ttl_seconds":TTL,"cloud_provider_calls":0,"raw_retention":False,
            "media_enabled":media_enabled(),
            "speech_enabled":media_enabled() and (os.getenv("CLOUD_SPEECH_PREVIEW")=="approved" or async_speech_enabled()),
            "async_speech_enabled":async_speech_enabled(),"async_audio_max_seconds":30 if async_speech_enabled() else None,
            "speech_job_wall_seconds":180 if async_speech_enabled() else None,
            "limitations":[("OCR English/Arabic, first image frame and up to two scanned PDF pages; first 10 seconds for audio and video; no full semantic video analysis" if media_enabled() else "No OCR, visual interpretation, audio transcription, or video analysis"),
              "Async speech (if independently approved): one worker, up to 30 seconds decoded audio, longer files explicitly truncated; poll file_analysis_result. No unlimited transcription.",
              "No password-protected documents, macros, embedded objects, executables, archives, legacy DOC/PPT",
              "Office formulas are not executed; cached values only; typed Excel numbers normalized to 15 significant digits. Incomplete numeric columns do not emit sums.",
              "Text output capped; no reading external links or Windows paths",
              "Do not upload patient or employee records, confidential business data, or any personal data; public files require explicit attestation and are never sent to Claude"]}

def clean_text(s):
    return str(s)[:MAX_TEXT]

def text_summary(s):
    return {"characters":len(s),"lines":len(s.splitlines()),"words":len(s.split()),"excerpt":clean_text(s)}

def xml_root(raw):
    if re.search(br"<!\s*(DOCTYPE|ENTITY)\b",raw,re.I) or b"\x00" in raw: raise ValueError("XML declarations/entities and UTF-16 not allowed")
    root=ET.fromstring(raw)
    if sum(1 for _ in root.iter())>MAX_CELLS: raise ValueError("XML node limit")
    return root

def lname(tag): return tag.rsplit("}",1)[-1]
def doc_text(root):
    return "\n".join(" ".join((t.text or "") for t in e.iter() if lname(t.tag) in ("t","span")) or "".join(e.itertext()) for e in root.iter() if lname(e.tag) in ("p","h"))

def table_summary(rows):
    from v7_file_engine import table_summary as shared
    # Excel/office tables use a bounded reader even when cells are sparse.
    return shared(rows,header=None,max_rows=2000,max_cells=MAX_CELLS,max_columns=256)


def archive(raw):
    z=zipfile.ZipFile(io.BytesIO(raw))
    items=z.infolist()
    if len(items)>160 or sum(i.file_size for i in items)>MAX_ZIP_BYTES: z.close();raise ValueError("archive limits")
    names=set()
    for i in items:
        p=PurePosixPath(i.filename)
        if i.filename in names or p.is_absolute() or ".." in p.parts or "\\" in i.filename or i.flag_bits&1 or i.file_size>MAX_ZIP_BYTES:
            z.close();raise ValueError("archive safety")
        low=i.filename.lower()
        if any(x in low for x in ("vbaproject","/embeddings/","/activex/","/externallinks/","object ")):
            z.close();raise ValueError("active or embedded content")
        names.add(i.filename)
    # Block all external relationships rather than dereferencing them.
    for name in names:
        if name.endswith(".rels"):
            if any(e.attrib.get("TargetMode","").lower()=="external" for e in xml_root(z.read(name)).iter()):
                z.close();raise ValueError("external relationship")
    return z,names

def office(raw,ext):
    with archive(raw)[0] as z:
        names=set(z.namelist())
        if ext=="xlsx":
            if "xl/workbook.xml" not in names:raise ValueError("not XLSX")
            ss=[]
            if "xl/sharedStrings.xml" in names:
                ss=["".join(t.text or "" for t in e.iter() if lname(t.tag)=="t") for e in xml_root(z.read("xl/sharedStrings.xml")) if lname(e.tag)=="si"]
            sheets=[]
            for name in sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet[0-9]+\.xml",n)):
                if len(sheets)>=20:raise ValueError("sheet limit")
                root=xml_root(z.read(name)); data=[]; formulas=0
                for row in (e for e in root.iter() if lname(e.tag)=="row"):
                    values=[]
                    for cell in row:
                        if lname(cell.tag)!="c":continue
                        addr=cell.attrib.get("r","");m=re.match(r"[A-Z]{1,3}",addr)
                        col=0
                        if m:
                            for c in m.group():col=col*26+ord(c)-64
                        else: col=len(values)+1
                        if not 1<=col<=256:raise ValueError("column limit")
                        while len(values)<col: values.append(None)
                        v=next((e.text for e in cell if lname(e.tag)=="v"),None)
                        if any(lname(e.tag)=="f" for e in cell):formulas+=1
                        kind=cell.attrib.get("t","n")
                        if kind=="s" and v is not None:v=ss[int(v)]
                        elif kind=="inlineStr":v="".join(e.text or "" for e in cell.iter() if lname(e.tag)=="t")
                        elif kind=="n" and v is not None:
                            from v7_file_engine import excel_number
                            # Reject unsupported numeric cell values rather than silently discarding them.
                            v=excel_number(v)
                        elif kind in {"b","e"} and v is not None:
                            v="[non-numeric cell]"
                        values[col-1]=v
                    data.append(values)
                sheets.append({"sheet":len(sheets)+1,"formulas_not_executed":formulas,**table_summary(data)})
            if not sheets:raise ValueError("no sheets")
            return {"sheets":sheets,"sheet_count":len(sheets)}
        if ext=="docx":
            if "word/document.xml" not in names:raise ValueError("not DOCX")
            root=xml_root(z.read("word/document.xml"));return {"paragraphs":sum(lname(e.tag)=="p" for e in root.iter()),**text_summary(doc_text(root))}
        if ext=="pptx":
            if "ppt/presentation.xml" not in names:raise ValueError("not PPTX")
            slides=sorted(n for n in names if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml",n))
            if not 1<=len(slides)<=40:raise ValueError("slides")
            return {"slides":len(slides),**text_summary("\n".join(doc_text(xml_root(z.read(n))) for n in slides))}
        if "content.xml" not in names or "mimetype" not in names:raise ValueError("not OpenDocument")
        expected={"odt":"text","ods":"spreadsheet","odp":"presentation"}[ext]
        if z.read("mimetype").decode()!="application/vnd.oasis.opendocument."+expected:raise ValueError("type")
        root=xml_root(z.read("content.xml"))
        # ODS summary uses materialized row elements only. Repeated cells/rows are not expanded.
        if ext=="ods":
            return {"tables":sum(lname(e.tag)=="table" for e in root.iter()),"materialized_rows":sum(lname(e.tag)=="table-row" for e in root.iter()),"materialized_cells":sum(lname(e.tag)=="table-cell" for e in root.iter()),"repeated_cells_not_expanded":True,**text_summary(doc_text(root))}
        return {"pages":sum(lname(e.tag)=="page" for e in root.iter()),**text_summary(doc_text(root))}

def analyze(ext,raw):
    if ext not in formats() or not 0<len(raw)<=upload_limit():raise ValueError("size or format")
    if ext in ("csv","tsv"):
        s=raw.decode("utf-8-sig")
        from v7_file_engine import table_summary as shared
        result=shared(csv.reader(io.StringIO(s),delimiter="\t" if ext=="tsv" else ",",strict=True),header=True,rectangular=True)
    elif ext in ("txt","md"):
        s=raw.decode("utf-8-sig");result=text_summary(s)
    elif ext=="json":
        value=json.loads(raw.decode("utf-8-sig")); stack=[(value,0)]; nodes=0; depth=0
        while stack:
            x,d=stack.pop();nodes+=1;depth=max(depth,d)
            if depth>32 or nodes>MAX_CELLS:raise ValueError("JSON limits")
            if isinstance(x,dict):stack.extend((v,d+1) for v in x.values())
            elif isinstance(x,list):stack.extend((v,d+1) for v in x)
        result={"root_type":type(value).__name__,"nodes":nodes,"depth":depth,"excerpt":clean_text(json.dumps(value,ensure_ascii=False))}
    elif ext=="xml":
        root=xml_root(raw);result={"elements":sum(1 for _ in root.iter()),"root":clean_text(lname(root.tag)),"excerpt":clean_text(" ".join(root.itertext()))}
    elif ext in ("xlsx","docx","pptx","odt","ods","odp"):
        result=office(raw,ext)
    elif ext=="xls":
        import xlrd
        wb=xlrd.open_workbook(file_contents=raw,on_demand=True,logfile=io.StringIO())
        try:
            if wb.nsheets>20:raise ValueError("sheet limit")
            result={"sheet_count":wb.nsheets,"sheets":[]}
            for idx in range(wb.nsheets):
                sh=wb.sheet_by_index(idx)
                if sh.nrows*sh.ncols>MAX_CELLS:raise ValueError("cells")
                from v7_file_engine import excel_number
                def cells(n):
                    return [excel_number(c.value) if c.ctype==xlrd.XL_CELL_NUMBER else c.value for c in sh.row(n)]
                result["sheets"].append({"sheet":idx+1,**table_summary(cells(n) for n in range(sh.nrows))})
        finally:wb.release_resources()
    elif ext=="pdf":
        from pypdf import PdfReader
        if not raw.startswith(b"%PDF-"):raise ValueError("type")
        reader=PdfReader(io.BytesIO(raw),strict=True)
        if reader.is_encrypted or len(reader.pages)>30:raise ValueError("encrypted or large PDF")
        pages=[page.extract_text() or "" for page in reader.pages]
        result={"pages":len(pages),"ocr_performed":False,**text_summary("\n".join(pages))}
        if media_enabled() and any(not s.strip() for s in pages):
            import cloud_media
            ocr=cloud_media.ocr_pdf(raw,pages)
            result.update(ocr_performed=any(r.get("ocr_performed") for r in ocr),ocr_pages=ocr,ocr_page_limit=2)
    elif ext=="wav":
        import wave
        with wave.open(io.BytesIO(raw)) as w:
            result={"channels":w.getnchannels(),"rate_hz":w.getframerate(),"duration_seconds":round(w.getnframes()/w.getframerate(),3),"transcription":False}
        if media_enabled():
            import cloud_media
            result.update(cloud_media.audio(raw,ext))
    elif ext not in KINDS and media_enabled():
        import cloud_media
        result=cloud_media.video(raw,ext) if ext in cloud_media.VIDEO_FORMATS else cloud_media.audio(raw,ext)
    else:
        from PIL import Image, ImageStat
        Image.MAX_IMAGE_PIXELS=4_000_000
        allowed={"jpg":"JPEG","jpeg":"JPEG","png":"PNG","webp":"WEBP","gif":"GIF","bmp":"BMP","tif":"TIFF","tiff":"TIFF"}
        with Image.open(io.BytesIO(raw)) as im:
            if im.format!=allowed[ext] or im.width*im.height>4_000_000:raise ValueError("image format or size")
            frames=getattr(im,"n_frames",1)
            im.seek(0); rgb=im.convert("RGB")
            result={"width":im.width,"height":im.height,"frames":frames,"first_frame_rgb_mean":[round(x,2) for x in ImageStat.Stat(rgb).mean],"ocr_performed":False}
            if media_enabled():
                import cloud_media
                result.update(cloud_media.ocr_image(rgb))
    return {"format":ext,"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),"synthetic_only":True,"analysis":result,"external_calls":0}

def _rss_tree_kib(pid):
    # Linux: bound resident memory across worker and any decoder children.
    # A failed probe is treated as zero only for a process that has already exited.
    try:
        with open(f"/proc/{pid}/status") as stat:
            rss=next((int(line.split()[1]) for line in stat if line.startswith("VmRSS:")),0)
        with open(f"/proc/{pid}/task/{pid}/children") as childfile:
            children=[int(x) for x in childfile.read().split()]
        return rss+sum(_rss_tree_kib(c) for c in children)
    except FileNotFoundError:return 0

def _media_worker(command,raw,env,timeout=28):
    proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,start_new_session=True)
    done=threading.Event()
    def monitor():
        while not done.wait(.05):
            try:
                if _rss_tree_kib(proc.pid)>300*1024:
                    os.killpg(proc.pid,signal.SIGKILL);return
            except (OSError,ValueError):return
    thread=threading.Thread(target=monitor,daemon=True);thread.start()
    try:
        out,_=proc.communicate(raw,timeout=timeout)
        return proc.returncode,out
    except subprocess.TimeoutExpired:
        try:os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        proc.communicate()
        raise
    finally:done.set();thread.join(timeout=.2)

def bounded_analyze(ext,raw,async_job=False,reserved=False):
    if ext not in formats() or not 0<len(raw)<=upload_limit():raise ValueError("size or type")
    if not reserved and not acquire_slot():raise ValueError("busy")
    try:
        # Pass bytes via stdin, not argv, logs, paths, or environment. No cloud keys in worker.
        env={key:os.environ[key] for key in ("PATH","LANG","LC_ALL") if key in os.environ}
        if media_enabled():
            env.update(CLOUD_MEDIA_PREVIEW="approved",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
            if large_enabled():env["CLOUD_LARGE_UPLOAD_PREVIEW"]="approved"
            if os.getenv("CLOUD_SYSTEM_FFMPEG")=="approved":env["CLOUD_SYSTEM_FFMPEG"]="approved"
            if os.getenv("CLOUD_SPEECH_PREVIEW")=="approved" or async_job:env["CLOUD_SPEECH_PREVIEW"]="approved"
            if async_job:env["CLOUD_ASYNC_SPEECH_PREVIEW"]="approved"
        command=[sys.executable,"-I",os.path.abspath(__file__),ext]
        if media_enabled():code,out=_media_worker(command,raw,env,timeout=180 if async_job else 28)
        else:
            r=subprocess.run(command,input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,timeout=12,check=False)
            code,out=r.returncode,r.stdout
        if code or len(out)>64*1024:raise ValueError("analysis rejected or resource limit")
        return json.loads(out)
    except (subprocess.TimeoutExpired,OSError,ValueError):raise ValueError("File rejected or exceeds supported limits") from None
    finally:SLOTS.release()

def async_format(ext):
    if not async_speech_enabled():return False
    import cloud_media
    return ext in cloud_media.AUDIO_FORMATS

def queue_audio(ext,raw,ref=None,scope="synthetic"):
    if not async_format(ext) or not 0<len(raw)<=upload_limit():raise ValueError("unsupported")
    if not SLOTS.acquire(blocking=False):raise ValueError("busy")
    try:
        with LOCK:
            prune()
            if ref is None:
                if len(STATE)>=32:raise ValueError("too many requests")
                ref=secrets.token_urlsafe(24)
            elif ref not in STATE or STATE[ref]["status"]!="processing":raise ValueError("expired")
            STATE[ref]={"status":"processing","scope":scope,"expires":time.monotonic()+TTL}
        def run():
            try:
                answer=scoped(bounded_analyze(ext,raw,async_job=True,reserved=True),scope)
                state={"status":"completed","result":answer}
            except Exception:
                state={"status":"failed","reason":"resource or format limit; no automatic retry"}
            with LOCK:
                if ref in STATE and STATE[ref]["expires"]>time.monotonic():
                    STATE[ref]={**state,"expires":time.monotonic()+TTL}
        threading.Thread(target=run,daemon=True).start()
    except Exception:
        SLOTS.release()
        with LOCK:
            if ref is not None:STATE.pop(ref,None)
        raise
    return {"file_ref":ref,"status":"processing","format":ext,"poll_tool":"file_analysis_result","external_calls":0,"max_audio_seconds":30}
def prune():
    now=time.monotonic()
    for ref in list(STATE):
        if STATE[ref]["expires"]<=now: STATE.pop(ref)

def start_upload(synthetic,public_data=False):
    scope=data_scope(synthetic,public_data)
    with LOCK:
        prune()
        if len(STATE)>=32:raise ValueError("Too many requests")
        ref=secrets.token_urlsafe(24)
        STATE[ref]={"status":"pending","scope":scope,"csrf":secrets.token_urlsafe(24),"expires":time.monotonic()+TTL}
        return {"file_ref":ref,"upload_url":"https://ask-claude-cloud-preview-2026.onrender.com/file-upload/"+ref,"expires_in":TTL,"synthetic_only":scope=="synthetic","data_scope":scope}
def pending(ref):
    with LOCK:
        prune(); t=STATE.get(ref)
        if not t or t["status"]!="pending":raise ValueError("Invalid or expired upload")
        return t["csrf"]

def upload_scope(ref):
    with LOCK:
        pending(ref)
        scope=STATE[ref].get("scope","synthetic")
        if scope=="public_nonconfidential" and not public_enabled():raise ValueError("scope disabled")
        return scope
def upload(ref,csrf,content_type,body):
    scope=upload_scope(ref)
    attestation="synthetic" if scope=="synthetic" else "public_data"
    if len(body)>upload_limit()+8192 or len(content_type)>200 or "\r" in content_type or "\n" in content_type:raise ValueError("body")
    msg=BytesParser(policy=default).parsebytes(b"Content-Type: "+content_type.encode("ascii")+b"\r\nMIME-Version: 1.0\r\n\r\n"+body)
    if not msg.is_multipart() or msg.get_content_type()!="multipart/form-data":raise ValueError("multipart")
    fields={}; ext=None
    for part in msg.iter_parts():
        name=part.get_param("name",header="content-disposition")
        if part.is_multipart() or name not in ("csrf","file",attestation) or name in fields:raise ValueError("field")
        fields[name]=part.get_payload(decode=True)
        if name=="file":
            filename=part.get_filename() or ""
            ext=filename.rsplit(".",1)[-1].lower() if "." in filename else ""
    if set(fields)!={"csrf","file",attestation} or fields[attestation]!=b"yes" or fields["csrf"].decode("ascii")!=csrf:raise ValueError("consent")
    with LOCK:
        if not secrets.compare_digest(pending(ref),csrf):raise ValueError("token")
        STATE[ref]["status"]="processing"
    try:
        if async_format(ext):return queue_audio(ext,fields["file"],ref,scope)
        result=scoped(bounded_analyze(ext,fields["file"]),scope)
    except ValueError:
        with LOCK:STATE.pop(ref,None)
        raise
    with LOCK:
        if ref not in STATE:raise ValueError("Expired")
        STATE[ref]={"status":"completed","result":result,"expires":time.monotonic()+TTL}
    return {"file_ref":ref,"status":"completed","format":ext}

def result(ref):
    with LOCK:
        prune()
        if ref not in STATE:raise ValueError("Unknown/expired")
        t=STATE[ref]
        return {"file_ref":ref,"status":t["status"],**({"result":t["result"]} if "result" in t else {}),**({"reason":t["reason"]} if "reason" in t else {})}

def inline(ext,data_base64,synthetic,public_data=False):
    scope=data_scope(synthetic,public_data)
    if len(data_base64)>MAX_INLINE*4//3+8:raise ValueError("inline size")
    data=base64.b64decode(data_base64,validate=True)
    if len(data)>MAX_INLINE:raise ValueError("inline size")
    if async_format(ext.lower()):return queue_audio(ext.lower(),data,scope=scope)
    return scoped(bounded_analyze(ext.lower(),data),scope)

def safe_metrics(ref):
    r=result(ref)
    if r["status"]!="completed":raise ValueError("Not completed")
    v=r["result"]; a=v["analysis"]
    if v.get("synthetic_only") is not True:raise ValueError("Public files cannot be previewed to Claude")
    # Whitelist aggregate metrics only. Never send file bytes, names, excerpts, hashes, keys or row values.
    allowed=("characters","lines","words","rows","columns","sheet_count","paragraphs","slides","pages","elements","nodes","depth","width","height","frames","channels","rate_hz","duration_seconds","tables","materialized_rows","materialized_cells")
    return {"format":v["format"],"bytes":v["bytes"],"metrics":{k:a[k] for k in allowed if type(a.get(k)) in (int,float)}}

if __name__=="__main__":
    try:
        import resource
        # Trusted sibling modules are loaded only from the repository, not CWD or user input.
        sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
        cap=(768 if media_enabled() else 256)*1024*1024
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
        resource.setrlimit(resource.RLIMIT_CPU,((20,21) if media_enabled() else (6,7)))
        data=sys.stdin.buffer.read(upload_limit()+1)
        print(json.dumps(analyze(sys.argv[1],data),ensure_ascii=False,allow_nan=False))
    except Exception:sys.exit(2)

