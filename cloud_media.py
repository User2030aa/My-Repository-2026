"""Bounded, offline synthetic OCR and media preview; no provider access.
Native dependencies and model weights must be reviewed before activation.
"""
import hashlib, io, os, subprocess, sys
from pathlib import Path

ASSETS=Path(__file__).resolve().parent/"media_assets"
MEDIA_FORMATS={"mp3":"Audio transcription preview","m4a":"Audio transcription preview",
               "aac":"Audio transcription preview","flac":"Audio transcription preview",
               "ogg":"Audio transcription preview","mp4":"Video frame and speech preview",
               "mov":"Video frame and speech preview","webm":"Video frame and speech preview"}
AUDIO_FORMATS={"wav":"wav","mp3":"mp3","m4a":"mov","aac":"aac","flac":"flac","ogg":"ogg",
               "mp4":"mov","mov":"mov","webm":"matroska"}
VIDEO_FORMATS={"mp4","mov","webm"}
MAX_SECONDS=10
FRAME_WIDTH=160
FRAME_HEIGHT=90
ASSET_HASHES={
 "eng.traineddata":"7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
 "ara.traineddata":"e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729",
 "ggml-tiny-q5_1.bin":"818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"}
def asset(name):
    p=ASSETS/name
    if not p.is_file():raise ValueError("Missing reviewed model assets")
    with p.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=ASSET_HASHES[name]:
            raise ValueError("Model integrity check failed")
    return p

def ocr_image(im):
    if im.width<16 or im.height<16:return {"ocr_performed":False,"ocr_reason":"image too small"}
    from tesserocr import PyTessBaseAPI, PSM
    asset("eng.traineddata");asset("ara.traineddata")
    # Restrict pixel count; first frame only.
    im=im.convert("RGB")
    im.thumbnail((1600,1600))
    with PyTessBaseAPI(path=str(ASSETS),lang="eng+ara",psm=PSM.AUTO) as api:
        api.SetImage(im)
        text=api.GetUTF8Text() or ""
        conf=api.MeanTextConf()
    return {"ocr_performed":True,"ocr_text":text.strip()[:2500],"ocr_mean_confidence":int(conf),"ocr_languages":["eng","ara"]}

def ocr_pdf(raw,pages):
    import pypdfium2 as pdfium
    doc=pdfium.PdfDocument(raw)
    result=[]
    try:
        for idx in [i for i,s in enumerate(pages) if not s.strip()][:2]:
            page=doc[idx]
            try:
                w,h=page.get_size()
                if w<=0 or h<=0:raise ValueError("page dimensions")
                scale=min(2,1400/max(w,h))
                bitmap=page.render(scale=scale)
                try:
                    im=bitmap.to_pil().copy()
                    result.append({"page":idx+1,**ocr_image(im)})
                finally:bitmap.close()
            finally:page.close()
    finally:doc.close()
    return result

def ffmpeg_executable():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        # Opt-in system package fallback for controlled Linux hosts only.
        # Never accept executable paths supplied through MCP or file contents.
        if os.getenv("CLOUD_SYSTEM_FFMPEG")=="approved" and sys.platform.startswith("linux"):
            path=Path("/usr/bin/ffmpeg")
            if path.is_file() and os.access(path,os.X_OK):
                return str(path)
        raise ValueError("Reviewed FFmpeg runtime unavailable")

def ffmpeg(raw,ext,opts,allow_empty=False):
    # All input bytes come from a pipe, with only that protocol allowed.
    # Force one known demuxer; never honor playlists, URLs or user arguments.
    command=[ffmpeg_executable(),"-hide_banner","-loglevel","error","-nostdin",
        "-protocol_whitelist","pipe","-format_whitelist",AUDIO_FORMATS[ext]+(",mp4,m4a,3gp,3g2,mj2" if AUDIO_FORMATS[ext]=="mov" else ",webm" if AUDIO_FORMATS[ext]=="matroska" else ""),
        "-threads","1","-filter_threads","1","-filter_complex_threads","1","-max_alloc","33554432","-f",AUDIO_FORMATS[ext],"-i","pipe:0"]+opts+["pipe:1"]
    p=subprocess.run(command,input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8)
    if p.returncode:
        if allow_empty:return b""
        raise ValueError("unsupported media or decode failure")
    return p.stdout

def speech_enabled():
    return os.getenv("CLOUD_SPEECH_PREVIEW")=="approved"

def transcript_pcm(pcm,limit=MAX_SECONDS):
    import numpy as np
    if len(pcm)%2 or len(pcm)>limit*16000*2:raise ValueError("audio sample limit")
    if not pcm:return {"transcription":False,"transcript_reason":"no decodable audio track"}
    samples=np.frombuffer(pcm,dtype="<i2").astype(np.float32)/32768
    seconds=round(len(samples)/16000,3)
    if len(samples)<8000 or float(np.max(np.abs(samples)))<0.005:
        return {"transcription":False,"transcript_reason":"silence or very short clip","audio_seconds_analyzed":seconds}
    if not speech_enabled():
        return {"transcription":False,"transcript_reason":"speech transcription disabled on constrained cloud instance","audio_seconds_analyzed":seconds,"audio_peak":round(float(np.max(np.abs(samples))),4)}
    from pywhispercpp.model import Model
    # Explicit reviewed local model location; no auto-downloading or remote API.
    model=Model(str(asset("ggml-tiny-q5_1.bin")),n_threads=1,language="auto",context_params={"use_gpu":False},
                print_progress=False,print_realtime=False,print_timestamps=False,
                redirect_whispercpp_logs_to=sys.stderr)
    segments=model.transcribe(samples)
    return {"transcription":True,"transcript":" ".join(s.text.strip() for s in segments)[:2500],
            "audio_seconds_analyzed":seconds,"transcript_model":"whisper-tiny-q5_1",
            "transcript_warning":"Experimental automatic transcription; may be inaccurate or hallucinated, especially for Arabic."}

def audio(raw,ext,optional=False):
    limit=30 if os.getenv("CLOUD_ASYNC_SPEECH_PREVIEW")=="approved" else MAX_SECONDS
    pcm=ffmpeg(raw,ext,["-t",str(limit+0.1),"-map","0:a:0","-vn","-sn","-dn","-ac","1","-ar","16000","-f","s16le"],allow_empty=optional)
    truncated=len(pcm)>limit*16000*2
    return {**transcript_pcm(pcm[:limit*16000*2],limit),"audio_preview_max_seconds":limit,"audio_truncated":truncated,"decoded_audio_complete":bool(pcm) and not truncated}

def video(raw,ext):
    from PIL import Image,ImageChops,ImageStat
    # At most four small sampled frames, not full semantic interpretation.
    data=ffmpeg(raw,ext,["-t",str(MAX_SECONDS),"-map","0:v:0","-an","-sn","-dn",
        "-vf",f"fps=1/3:start_time=0,scale={FRAME_WIDTH}:{FRAME_HEIGHT}:force_original_aspect_ratio=decrease,pad={FRAME_WIDTH}:{FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2",
        "-frames:v","4","-threads","1","-pix_fmt","rgb24","-f","rawvideo"])
    size=FRAME_WIDTH*FRAME_HEIGHT*3
    if not data or len(data)%size or len(data)>4*size:raise ValueError("no frames or limit")
    frames=[Image.frombytes("RGB",(FRAME_WIDTH,FRAME_HEIGHT),data[i:i+size]) for i in range(0,len(data),size)]
    changes=[round(sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3,2) for a,b in zip(frames,frames[1:])]
    return {"sampled_frames":len(frames),"sample_interval_seconds":3,"video_preview_max_seconds":MAX_SECONDS,
            "mean_rgb_per_frame":[[round(v,2) for v in ImageStat.Stat(x).mean] for x in frames],
            "frame_difference_mean":changes,"video_semantic_analysis":False,**audio(raw,ext,optional=True)}
