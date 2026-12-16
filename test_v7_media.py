"""V7 media transport tests using synthetic tones and color frames only."""
import base64
import io
import os
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
import cloud_files
import v7_mcp_adapter as adapter
from test_v7_mcp_adapter import rpc,sha

FLAGS={"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"approved",
       "CLOUD_SYSTEM_FFMPEG":"approved","CLOUD_SPEECH_PREVIEW":"disabled",
       "CLOUD_ASYNC_SPEECH_PREVIEW":"disabled","CLOUD_LARGE_UPLOAD_PREVIEW":"disabled"}

def stage(raw):
    bad,start=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)
    if bad:raise AssertionError(start)
    ref=start["transfer_ref"]
    for offset in range(0,len(raw),start["max_chunk_bytes"]):
        chunk=raw[offset:offset+start["max_chunk_bytes"]]
        bad,out=rpc("v7_upload_chunk",transfer_ref=ref,offset=offset,
                    data_base64=base64.b64encode(chunk).decode(),sha256=sha(chunk))
        if bad:raise AssertionError(out)
    if not rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"]:
        raise AssertionError("transfer verification failed")
    return ref

def wav():
    b=io.BytesIO()
    with wave.open(b,"wb") as w:
        w.setparams((1,2,16000,16000,"NONE","not compressed"))
        w.writeframes(b"\0"*32000)
    return b.getvalue()

class V7MediaTests(unittest.TestCase):
    def test_live_local_decoders(self):
        import cloud_media
        with patch.dict(os.environ,FLAGS),tempfile.TemporaryDirectory() as directory:
            exe=cloud_media.ffmpeg_executable()
            self.assertTrue(rpc("v7_file_capabilities")[1]["media_readiness"]["ffmpeg_available"])
            for ext,fmt in [("wav","wav"),("mp3","mp3"),("m4a","ipod"),("aac","adts"),("flac","flac"),("ogg","ogg")]:
                with self.subTest(ext=ext):
                    target=Path(directory)/("test."+ext)
                    subprocess.run([exe,"-hide_banner","-loglevel","error","-f","wav","-i","pipe:0","-threads","1","-f",fmt,str(target)],input=wav(),check=True,timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                    ref=stage(target.read_bytes())
                    try:
                        bad,result=rpc("v7_analyze_file",transfer_ref=ref,format=ext)
                        self.assertFalse(bad,result)
                        self.assertEqual(result["external_calls"],0)
                        self.assertFalse(result["analysis"]["transcription"])
                    finally:rpc("v7_release_transfer",transfer_ref=ref)
            for ext,codec in [("mp4","libx264"),("mov","libx264"),("webm","libvpx-vp9")]:
                with self.subTest(ext=ext):
                    target=Path(directory)/("test."+ext)
                    command=[exe,"-hide_banner","-loglevel","error","-f","lavfi","-i",
                             "testsrc=size=160x90:rate=3","-t","7","-an","-threads","1","-c:v",codec,"-pix_fmt","yuv420p"]
                    if ext in ("mp4","mov"):command+=["-movflags","+faststart"]
                    subprocess.run(command+[str(target)],check=True,timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                    ref=stage(target.read_bytes())
                    try:
                        bad,result=rpc("v7_analyze_file",transfer_ref=ref,format=ext)
                        self.assertFalse(bad,result)
                        self.assertGreaterEqual(result["analysis"]["sampled_frames"],2)
                        self.assertFalse(result["analysis"]["video_semantic_analysis"])
                        self.assertEqual(result["external_calls"],0)
                    finally:rpc("v7_release_transfer",transfer_ref=ref)

    def test_async_job_binding_mock(self):
        raw=wav()
        with patch.dict(os.environ,{**FLAGS,"CLOUD_ASYNC_SPEECH_PREVIEW":"approved"}), \
            patch.object(adapter,"media_readiness",return_value={"speech_prerequisites_present":True}), \
            patch.object(cloud_files,"queue_audio",return_value={"file_ref":"test-job"}) as queue, \
            patch.object(cloud_files,"result",return_value={"status":"completed","result":{
                "sha256":sha(raw),"external_calls":0,"synthetic_only":True,"analysis":{"transcription":True}}}):
            ref=stage(raw)
            try:
                bad,out=rpc("v7_analyze_file",transfer_ref=ref,format="wav")
                self.assertFalse(bad,out)
                self.assertEqual(out["status"],"processing")
                self.assertNotIn("file_ref",out)
                rpc("v7_analyze_file",transfer_ref=ref,format="wav")
                queue.assert_called_once()
                bad,out=rpc("v7_audio_result",transfer_ref=ref)
                self.assertFalse(bad,out)
                self.assertEqual(out["status"],"completed")
            finally:rpc("v7_release_transfer",transfer_ref=ref)

if __name__=="__main__":
    unittest.main()
