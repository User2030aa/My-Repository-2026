"""Local Windows file reading for the standalone V7 runtime. Synthetic files only.

The cloud parsers in cloud_files.py also run here, each in an isolated child process
with a time limit:

- documents: Word, Excel, PowerPoint, OpenDocument, PDF text, JSON, XML
- images: size, frames and mean colour (no OCR)
- audio and video: ffprobe metadata (duration, codecs, size), when ffprobe is installed
- zip archives: the list of entries, never extracted
- any other format: a generic profile (type signature, size, entropy, printable text)

Text and table formats keep using the existing streaming worker in v7_mcp_adapter.
No file leaves this computer here; Claude only sees a file through an owner-approved
review in v7_local_claude.
"""
import base64
import copy
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath

# Must equal v8_core.ANALYSIS_MAX_BYTES and cloud_files.MAX_BYTES. It is a literal
# and not an import because the child worker runs under `python -I`, which keeps
# this directory off sys.path so untrusted input cannot plant a sibling module.
# test_v8_core.test_both_runtimes_share_one_analysis_ceiling enforces the match.
MAX_LOCAL_BYTES = 10 * 1024 * 1024
MAX_OUTPUT = 256 * 1024
WORKER_SECONDS = 25
PROBE_SECONDS = 15
MAX_ENTRIES = 500
PREVIEW_ROWS = 25
FORMAT = re.compile(r"[a-z0-9]{1,12}\Z")
DOCUMENTS = {
    "json": "Structured JSON", "xml": "XML structure", "xlsx": "Excel workbook", "xlsm": "Excel workbook (macros ignored, not run)",
    "docx": "Word document", "pptx": "PowerPoint presentation", "odt": "OpenDocument text",
    "ods": "OpenDocument spreadsheet", "odp": "OpenDocument presentation", "pdf": "Text-based PDF (no OCR)",
    "xls": "Legacy Excel workbook", "wav": "WAV audio metadata",
}
IMAGES = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff"}
MEDIA = {"mp3": "audio", "m4a": "audio", "aac": "audio", "ogg": "audio", "oga": "audio", "opus": "audio",
         "flac": "audio", "wma": "audio", "mp4": "video", "m4v": "video", "mov": "video", "webm": "video",
         "mkv": "video", "avi": "video", "wmv": "video", "3gp": "video"}
ARCHIVES = {"zip"}
SIGNATURES = [
    (b"%PDF-", "pdf"), (b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"), (b"GIF8", "gif"),
    (b"PK\x03\x04", "zip container"), (b"7z\xbc\xaf\x27\x1c", "7z archive"), (b"Rar!", "rar archive"),
    (b"\x1f\x8b", "gzip"), (b"BZh", "bzip2"), (b"\xfd7zXZ", "xz"), (b"ID3", "mp3 audio"), (b"fLaC", "flac audio"),
    (b"OggS", "ogg container"), (b"\x1a\x45\xdf\xa3", "matroska/webm"), (b"MZ", "windows executable"),
    (b"\x7fELF", "linux executable"), (b"{\\rtf", "rtf document"), (b"\xd0\xcf\x11\xe0", "legacy office document"),
    (b"SQLite format 3\x00", "sqlite database"), (b"BM", "bmp"), (b"RIFF", "riff container"),
]
SLOT = threading.BoundedSemaphore(1)
# Longest a caller waits for the single reader before it gives up. A literal here for
# the same reason as MAX_LOCAL_BYTES: this file is also the `python -I` child.
SLOT_WAIT_SECONDS = 10.0
# Capability answers are cached this long; see capabilities() for why.
CAPS_TTL_SECONDS = 5.0
_CAPS = {}
_CAPS_LOCK = threading.Lock()


def ffprobe_path():
    """ffprobe on PATH, or next to ffmpeg. None when missing or when the lookup fails."""
    try:
        found = shutil.which("ffprobe")
        if found:
            return found
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            candidate = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
            if candidate.is_file():
                return str(candidate)
    except Exception:  # a broken PATH entry must not take the file reader down
        pass
    return None


def _has(module):
    import importlib.util
    return importlib.util.find_spec(module) is not None


def offline_media_readiness():
    """Require explicit local opt-in, reviewed assets and installed offline runtimes."""
    import cloud_media
    enabled=os.getenv("V7_LOCAL_OFFLINE_MEDIA")=="approved"
    ocr=enabled and _has("tesserocr") and _has("PIL") and all(
        (cloud_media.ASSETS/name).is_file() for name in ("eng.traineddata","ara.traineddata"))
    decoder=enabled and _has("imageio_ffmpeg") and _has("numpy")
    speech=decoder and _has("pywhispercpp") and (cloud_media.ASSETS/"ggml-tiny-q5_1.bin").is_file()
    return {"media_enabled":enabled,"ocr_prerequisites_present":ocr,
            "pdf_ocr_prerequisites_present":ocr and _has("pypdfium2"),
            "speech_prerequisites_present":speech,"ffmpeg_available":decoder,
            "asset_hashes_verified_on_use":True}


def document_formats():
    kinds = dict(DOCUMENTS)
    if not _has("xlrd"):
        kinds.pop("xls")
    if not _has("pypdf"):
        kinds.pop("pdf")
    if _has("PIL"):
        kinds.update({ext: "Image size, frames and mean colour (no OCR)" for ext in IMAGES})
    return kinds


def local_formats():
    kinds = document_formats()
    if ffprobe_path():
        kinds.update({ext: f"{kind.capitalize()} metadata through ffprobe" for ext, kind in MEDIA.items()})
    ready=offline_media_readiness()
    if ready["ocr_prerequisites_present"]:
        kinds.update({ext:"Image statistics and bounded offline OCR" for ext in IMAGES})
    if ready["pdf_ocr_prerequisites_present"] and "pdf" in kinds:kinds["pdf"]="PDF text and bounded offline scanned-page OCR"
    if ready["ffmpeg_available"]:
        import cloud_media
        kinds.update({ext:"Bounded offline video/audio preview" for ext in cloud_media.AUDIO_FORMATS})
    kinds.update({ext: "Archive entry list, never extracted" for ext in ARCHIVES})
    return kinds


# ---- worker side (runs in the child process) ----

def _entropy(raw):
    counts = [0] * 256
    for byte in raw:
        counts[byte] += 1
    total = len(raw)
    return round(-sum(c / total * math.log2(c / total) for c in counts if c), 3)


def generic_profile(raw):
    """What any file is, without parsing it: signature, entropy and printable text."""
    head = raw[:4096]
    detected = next((name for magic, name in SIGNATURES if raw.startswith(magic)), None)
    if raw[4:8] == b"ftyp":
        detected = "iso media (mp4/mov/m4a)"
    try:
        text = raw.decode("utf-8")
        detected = detected or "utf-8 text"
    except UnicodeDecodeError:
        text = None
    printable = sum(32 <= b < 127 or b in (9, 10, 13) for b in head)
    strings = re.findall(rb"[\x20-\x7e]{6,}", raw[:262144])[:40]
    return {"detected_type": detected or "unknown binary", "printable_ratio": round(printable / max(1, len(head)), 3),
            "entropy_bits_per_byte": _entropy(raw[:1048576]),
            "text_excerpt": text[:2500] if text is not None else None,
            "printable_strings": [s.decode()[:120] for s in strings], "parsed": False}


def zip_listing(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        items = z.infolist()
        if len(items) > MAX_ENTRIES:
            raise ValueError("archive entry limit")
        entries, kinds, total = [], {}, 0
        for item in items:
            path = PurePosixPath(item.filename)
            unsafe = path.is_absolute() or ".." in path.parts or "\\" in item.filename
            total += item.file_size
            ext = path.suffix.lower().lstrip(".") or "(none)"
            if not item.is_dir():
                kinds[ext] = kinds.get(ext, 0) + 1
            if len(entries) < 60:
                entries.append({"name": item.filename[:200], "bytes": item.file_size,
                                "compressed_bytes": item.compress_size, "encrypted": bool(item.flag_bits & 1),
                                "unsafe_path": unsafe})
        return {"entries": len(items), "files": sum(not i.is_dir() for i in items), "uncompressed_bytes": total,
                "compression_ratio": round(total / max(1, sum(i.compress_size for i in items)), 2),
                "extensions": dict(sorted(kinds.items())), "first_entries": entries, "extracted": False}


def media_probe(raw, ext, probe):
    """ffprobe on a private temporary copy; metadata only, nothing decoded to output."""
    work = tempfile.mkdtemp(prefix="v7-probe-")
    try:
        path = Path(work) / ("input." + ext)
        path.write_bytes(raw)
        done = subprocess.run([probe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                              timeout=PROBE_SECONDS, check=False)
        if done.returncode or len(done.stdout) > MAX_OUTPUT:
            raise ValueError("media not readable")
        info = json.loads(done.stdout)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    fmt = info.get("format", {})
    keep = ("codec_type", "codec_name", "width", "height", "sample_rate", "channels", "duration", "avg_frame_rate", "bit_rate")
    streams = [{k: s[k] for k in keep if k in s} for s in info.get("streams", [])[:8]]
    if not streams:
        raise ValueError("no audio or video streams")
    duration = fmt.get("duration")
    return {"container": fmt.get("format_name"), "duration_seconds": round(float(duration), 3) if duration else None,
            "bit_rate": fmt.get("bit_rate"), "streams": streams,
            "audio_streams": sum(s.get("codec_type") == "audio" for s in streams),
            "video_streams": sum(s.get("codec_type") == "video" for s in streams),
            "transcription": False, "frames_decoded": False}


def worker(ext, raw, probe=None):
    # The -I reader only loads sibling modules from this verified package.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    ready=offline_media_readiness()
    if ready["media_enabled"]:
        import cloud_media
        if ready["speech_prerequisites_present"]:os.environ["CLOUD_SPEECH_PREVIEW"]="approved"
        else:os.environ.pop("CLOUD_SPEECH_PREVIEW",None)
        if ready["ffmpeg_available"] and ext in cloud_media.AUDIO_FORMATS:
            analysis=cloud_media.video(raw,ext) if ext in cloud_media.VIDEO_FORMATS else cloud_media.audio(raw,ext)
            return {"format":ext,"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),
                    "synthetic_only":True,"analysis":analysis,"external_calls":0}
    if ext in document_formats():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import cloud_files
        cloud_files.upload_limit = lambda: MAX_LOCAL_BYTES
        cloud_files.media_enabled = lambda: False
        summary = cloud_files.table_summary

        def table_with_rows(rows):
            # Keep the first rows too, so an analysis can name the rows behind the sums.
            kept = []

            def walk():
                for row in rows:
                    row = list(row)
                    if len(kept) < PREVIEW_ROWS:
                        kept.append(["" if v is None else str(v)[:80] for v in row[:20]])
                    yield row
            out = summary(walk())
            out["preview_rows"] = kept
            return out
        cloud_files.table_summary = table_with_rows
        # cloud_files lists only its own kinds; xlsm is read the same way as xlsx.
        result = cloud_files.analyze("xlsx" if ext == "xlsm" else ext, raw)
        result["format"] = ext
        if ext in IMAGES and ready["ocr_prerequisites_present"]:
            from PIL import Image
            import cloud_media
            with Image.open(io.BytesIO(raw)) as im:
                im.seek(0);result["analysis"].update(cloud_media.ocr_image(im))
        elif ext=="pdf" and ready["pdf_ocr_prerequisites_present"]:
            import cloud_media
            from pypdf import PdfReader
            pages=[page.extract_text() or "" for page in PdfReader(io.BytesIO(raw),strict=True).pages]
            ocr=cloud_media.ocr_pdf(raw,pages)
            result["analysis"].update(ocr_performed=any(x.get("ocr_performed") for x in ocr),ocr_pages=ocr,ocr_page_limit=2)
        return result
    if ext in ARCHIVES:
        analysis = zip_listing(raw)
    elif ext in MEDIA and probe:
        analysis = media_probe(raw, ext, probe)
    else:
        analysis = generic_profile(raw)
    return {"format": ext, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "synthetic_only": True, "analysis": analysis, "external_calls": 0}


def _main():
    ext = sys.argv[1]
    probe = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else None
    raw = sys.stdin.buffer.read(MAX_LOCAL_BYTES + 1)
    if not FORMAT.fullmatch(ext) or not 0 < len(raw) <= MAX_LOCAL_BYTES:
        sys.exit(2)
    try:
        out = json.dumps(worker(ext, raw, probe), ensure_ascii=False, default=str).encode("utf-8")
    except Exception:  # any parser failure is a plain rejection, never a traceback
        sys.exit(3)
    # Write bytes. Text mode would encode Arabic and other non-ASCII through the
    # console code page (cp1256 on an Arabic Windows), which the parent cannot decode.
    sys.stdout.buffer.write(out)


# ---- parent side (runs in the V7 server) ----

def _v7():
    import v7_mcp_adapter
    return v7_mcp_adapter


def parser_for(ext):
    v7 = _v7()
    if ext in v7.TEXT_ALIASES or ext in v7.STREAM_FORMATS:
        return "stream"
    if ext in local_formats():
        return "local"
    return "generic"


def run_worker(ext, raw):
    # Queue for the single reader instead of refusing the instant it is taken. The limit
    # of one child process stays; only the instant refusal goes. A caller that waits out
    # SLOT_WAIT_SECONDS still gets the busy error, so nothing is queued without bound.
    if not SLOT.acquire(timeout=SLOT_WAIT_SECONDS):
        raise ValueError("File reader busy; try again in a moment")
    try:
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG") if k in os.environ}
        if os.getenv("V7_LOCAL_OFFLINE_MEDIA")=="approved":env["V7_LOCAL_OFFLINE_MEDIA"]="approved"
        command = [sys.executable, "-I", str(Path(__file__).resolve()), ext, ffprobe_path() or ""]
        done = subprocess.run(command, input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                              timeout=WORKER_SECONDS, check=False)
        if done.returncode or len(done.stdout) > MAX_OUTPUT:
            raise ValueError(f"The {ext} file could not be read, or it exceeds the reader's limits")
        try:
            return json.loads(done.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError(f"The {ext} reader returned an unreadable reply") from None
    except subprocess.TimeoutExpired:
        raise ValueError("File reading timed out") from None
    finally:
        SLOT.release()


def facts(result):
    """Flat numeric facts from one analysis, as decimal strings, for cross-checking."""
    a, out = result.get("analysis", result), {}

    def put(key, value):
        if isinstance(value, bool) or value is None:
            return
        from v7_file_engine import bounded_decimal
        try:
            number=bounded_decimal(value,aggregate=True)
        except ValueError:
            return
        out[key]=format(number,"f")

    def table(prefix, t):
        put(prefix + "rows", t.get("rows"))
        put(prefix + "columns", t.get("columns"))
        header = t.get("first_row") or []
        used=set()
        for col in t.get("numeric_columns", [])[:12]:
            i = col["column"]
            name = str(header[i - 1]).strip() if i - 1 < len(header) and str(header[i - 1]).strip() else f"column_{i}"
            name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:40] or f"column_{i}"
            key=f"{prefix}sum_{name}"
            if key in used:
                key=f"{key}__col{i}"
                while key in used:key+="_"
            used.add(key)
            if col.get("complete",True):put(key, col.get("sum"))

    for key in ("pages", "paragraphs", "slides", "words", "lines", "characters", "sheet_count", "width", "height",
                "frames", "duration_seconds", "entries", "files", "uncompressed_bytes", "audio_streams", "video_streams",
                "channels", "rate_hz", "nodes", "depth", "elements"):
        put(key, a.get(key))
    if "numeric_columns" in a:
        table("", a)
    for sheet in a.get("sheets", [])[:5]:
        table(f"sheet{sheet.get('sheet')}_", sheet)
    for i, stream in enumerate(a.get("streams", [])[:2]):
        for key in ("width", "height", "channels"):
            put(f"stream{i}_{key}", stream.get(key))
    put("bytes", result.get("bytes"))
    return dict(list(out.items())[:24])


def local_analyze(transfer_ref, format):
    """Read a verified synthetic staged file in the right local reader."""
    v7 = _v7()
    if not isinstance(format, str) or not FORMAT.fullmatch(format.lower()):
        raise ValueError("Give the file extension, for example docx, pdf or mp4")
    ext = format.lower()
    kind = parser_for(ext)
    if kind == "stream":
        result = v7.v7_analyze_file(transfer_ref, ext)
    else:
        with v7.LOCK:
            t = v7._get(transfer_ref)
            if not t["verified"] or t["scope"] != "synthetic":
                raise ValueError("Verify a synthetic transfer first")
            if not 0 < t["size"] <= MAX_LOCAL_BYTES:
                raise ValueError(f"Analysis size limit exceeded: local file reading takes {MAX_LOCAL_BYTES//(1024*1024)} MiB at most")
            raw, expected = t["path"].read_bytes(), t["sha"]
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("Staging integrity failed")
        result = run_worker(ext, raw)
        if result.get("sha256") != expected or result.get("external_calls") != 0:
            raise ValueError("Unexpected reader result")
        result.update(requested_format=ext, parser_format=ext, data_scope="synthetic", synthetic_only=True,
                      analysis_kind="local_reader" if kind == "local" else "generic_profile")
    result["facts"] = facts(result)
    return result


def reset_capability_cache():
    """Forget the cached capability answer. For tests that change what it probes."""
    with _CAPS_LOCK:
        _CAPS.clear()


def _capability_key():
    """Everything the answer depends on that a caller can change at runtime."""
    return (os.getenv("V7_LOCAL_OFFLINE_MEDIA"), os.getenv("CLOUD_MEDIA_PREVIEW"),
            os.getenv("CLOUD_V7_EXCHANGE"), os.getenv("PATH"))


def capabilities():
    """Cached for CAPS_TTL_SECONDS. Building this answer walks PATH looking for ffprobe
    and asks the import system about eight modules, which measured about 21 ms per call
    and roughly 160 ms once sixteen callers contended for the import lock. Every probe
    is a preflight: asset hashes are still verified on use, so a stale answer cannot let
    an unverified model run. A change in what is installed shows up within the TTL."""
    key = _capability_key()
    now = time.monotonic()
    with _CAPS_LOCK:
        cached = _CAPS.get(key)
        if cached is not None and cached[0] > now:
            return copy.deepcopy(cached[1])
    answer = _capabilities_uncached()
    with _CAPS_LOCK:
        _CAPS.clear()  # only the current key is worth keeping
        _CAPS[key] = (now + CAPS_TTL_SECONDS, answer)
    return copy.deepcopy(answer)


def _capabilities_uncached():
    v7 = _v7()
    base = v7.v7_file_capabilities()
    base.update(worker_mode="windows_local_documents", native_formats=local_formats(),
                max_analysis_bytes=MAX_LOCAL_BYTES, media_readiness=offline_media_readiness(), any_other_format="generic profile: type signature, size, entropy, printable text",
                ffprobe_available=bool(ffprobe_path()), download_tool="v7_download_chunk",
                analysis_scope="synthetic files: documents, tables, images, audio/video metadata, zip listings, generic profile for anything else",
                limitations=["Offline OCR/transcription and sampled video preview require --offline-media, installed reviewed runtimes and hash-verified assets; not full semantic video analysis.",
                             "Macros, formulas, embedded objects and external links are never run or followed.",
                             "Zip archives are listed, never extracted. Encrypted PDFs are refused.",
                             f"Each reader runs in a child process with a 25-second limit; {MAX_LOCAL_BYTES//(1024*1024)} MiB per file."])
    return base


def v7_download_chunk(transfer_ref, offset=0, length=None):
    return _v7().v7_download_chunk(transfer_ref,offset,length)

def stage_bytes(raw):
    return _v7().stage_synthetic_bytes(raw)


S = {"type": "string"}
I = {"type": "integer"}
TOOLS = [
    {"name": "v7_download_chunk",
     "description": "Download a verified synthetic staged file (for example a Claude report) in base64 chunks of "
                    "up to 64 KiB. Check chunk_sha256 and file_sha256.",
     "inputSchema": {"type": "object", "properties": {"transfer_ref": S, "offset": I, "length": I},
                     "required": ["transfer_ref"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False, "destructiveHint": False}},
]
CALLS = {"v7_file_capabilities": capabilities, "v7_analyze_file": local_analyze, "v7_download_chunk": v7_download_chunk}

if __name__ == "__main__":
    _main()

