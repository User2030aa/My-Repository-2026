"""Build-time only: download exact public model assets and verify SHA-256.
No credentials, user files, or runtime downloads.
"""
from pathlib import Path
import hashlib, os, urllib.request, tempfile
from cloud_media import ASSET_HASHES
ROOT=Path(__file__).resolve().parent/"media_assets"
SOURCES={
 "eng.traineddata":"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata",
 "ara.traineddata":"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/ara.traineddata",
 "ggml-tiny-q5_1.bin":"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin"}
def main():
    ROOT.mkdir(exist_ok=True)
    for name,url in SOURCES.items():
        target=ROOT/name
        if target.is_file() and not target.is_symlink():
            with target.open("rb") as src:
                if hashlib.file_digest(src,"sha256").hexdigest()==ASSET_HASHES[name]:
                    print("Verified existing asset:",name);continue
        # Close temporary file before reopening/replacing it (required on Windows).
        temp=None
        try:
            with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:
                temp=Path(f.name)
                with urllib.request.urlopen(url,timeout=60) as r:
                    n=0
                    while data:=r.read(1024*1024):
                        n+=len(data)
                        if n>40*1024*1024:raise RuntimeError("Model exceeds expected limit")
                        f.write(data)
                f.flush();os.fsync(f.fileno())
            with temp.open("rb") as src:
                if hashlib.file_digest(src,"sha256").hexdigest()!=ASSET_HASHES[name]:
                    raise RuntimeError("Model hash mismatch: "+name)
            os.replace(temp,target)
        finally:
            if temp is not None:temp.unlink(missing_ok=True)
        print("Verified asset:",name)
if __name__=="__main__":main()

