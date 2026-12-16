import io,os,subprocess,unittest,wave,time,base64
from unittest.mock import patch
import cloud_files as f
import cloud_media as m
from media_test_fixtures import EN_PNG,AR_PNG,SPEECH_MP3

class MediaTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{"CLOUD_MEDIA_PREVIEW":"approved","CLOUD_LARGE_UPLOAD_PREVIEW":"disabled","CLOUD_ASYNC_SPEECH_PREVIEW":"disabled"})
        self.env.start();self.addCleanup(self.env.stop)
    def test_limit_and_gate(self):
        self.assertEqual(f.upload_limit(),5*1024*1024)
        self.assertEqual(len(f.formats()),31)
        self.assertEqual(f.bounded_analyze("txt",b"x"*(2*1024*1024))["bytes"],2*1024*1024)
        with self.assertRaises(ValueError):f.bounded_analyze("txt",b"x"*(5*1024*1024+1))
        with patch.dict(os.environ,{"CLOUD_MEDIA_PREVIEW":"disabled"}):
            self.assertEqual(f.upload_limit(),1024*1024);self.assertEqual(len(f.formats()),23)
            with self.assertRaises(ValueError):f.bounded_analyze("mp3",SPEECH_MP3)
    def test_ocr_english_arabic_and_scan(self):
        for png,expected in [(EN_PNG,"SYNTHETIC TEST 123"),(AR_PNG,"اختبار للنص العربي")]:
            with self.subTest(expected=expected):
                a=f.bounded_analyze("png",png)["analysis"]
                self.assertTrue(a["ocr_performed"]);self.assertIn(expected,a["ocr_text"])
        from PIL import Image
        b=io.BytesIO()
        with Image.open(io.BytesIO(EN_PNG)) as im:im.save(b,"PDF")
        a=f.bounded_analyze("pdf",b.getvalue())["analysis"]
        self.assertTrue(a["ocr_performed"]);self.assertIn("SYNTHETIC TEST 123",a["ocr_pages"][0]["ocr_text"])
    def test_actual_speech(self):
        with patch.dict(os.environ,{"CLOUD_SPEECH_PREVIEW":"approved"}):
            r=f.bounded_analyze("mp3",SPEECH_MP3)
        self.assertTrue(r["analysis"]["transcription"])
        self.assertTrue(r["analysis"]["transcript"].strip())
        self.assertEqual(r["external_calls"],0)
    def test_speech_gate(self):
        with patch.dict(os.environ,{"CLOUD_SPEECH_PREVIEW":"disabled"}):
            r=f.bounded_analyze("mp3",SPEECH_MP3)
            self.assertFalse(r["analysis"]["transcription"])
            self.assertIn("disabled",r["analysis"]["transcript_reason"])
            self.assertGreater(r["analysis"]["audio_peak"],0)
            self.assertFalse(f.capabilities()["speech_enabled"])
            self.assertEqual(len(f.formats()),31)
            self.assertEqual(r["external_calls"],0)
    def test_silent_audio_and_video_formats(self):
        import tempfile
        import imageio_ffmpeg
        from pathlib import Path
        b=io.BytesIO()
        with wave.open(b,"wb") as w:
            w.setparams((1,2,16000,16000,"NONE","not compressed"));w.writeframes(b"\0"*32000)
        with tempfile.TemporaryDirectory() as d:
            for ext,fmt in [("wav","wav"),("m4a","ipod"),("aac","adts"),("flac","flac"),("ogg","ogg")]:
                with self.subTest(ext=ext):
                    target=Path(d)/("test."+ext)
                    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-hide_banner","-loglevel","error","-f","wav","-i","pipe:0","-threads","1","-f",fmt,str(target)],input=b.getvalue(),check=True,timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                    a=f.bounded_analyze(ext,target.read_bytes())["analysis"];self.assertFalse(a["transcription"])
            for ext,codec in [("mp4","libx264"),("mov","libx264"),("webm","libvpx-vp9")]:
                with self.subTest(ext=ext):
                    target=Path(d)/("test."+ext)
                    args=[imageio_ffmpeg.get_ffmpeg_exe(),"-hide_banner","-loglevel","error","-f","lavfi","-i","testsrc=size=160x90:rate=3","-t","7","-an","-threads","1","-c:v",codec,"-pix_fmt","yuv420p"]
                    if ext in ("mp4","mov"):args+=["-movflags","+faststart"]
                    subprocess.run(args+[str(target)],check=True,timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                    a=f.bounded_analyze(ext,target.read_bytes())["analysis"]
                    self.assertGreaterEqual(a["sampled_frames"],2);self.assertFalse(a["video_semantic_analysis"])
    def test_bad_media_no_network_url(self):
        for ext in ("mp3","mp4","mov","webm"):
            with self.subTest(ext=ext),self.assertRaises(ValueError):f.bounded_analyze(ext,b"https://example.com/video")
    def test_large_upload_browser_multipart(self):
        with patch.dict(os.environ,{"CLOUD_LARGE_UPLOAD_PREVIEW":"approved"}):
            self.assertEqual(f.upload_limit(),10*1024*1024)
            raw=b"x"*(6*1024*1024);ref=f.start_upload(True)["file_ref"];csrf=f.pending(ref)
            body=(b"--xyz\r\nContent-Disposition: form-data; name=\"csrf\"\r\n\r\n"+csrf.encode()+b"\r\n--xyz\r\nContent-Disposition: form-data; name=\"synthetic\"\r\n\r\nyes\r\n--xyz\r\nContent-Disposition: form-data; name=\"file\"; filename=\"synthetic.txt\"\r\nContent-Type: text/plain\r\n\r\n"+raw+b"\r\n--xyz--\r\n")
            self.assertEqual(f.upload(ref,csrf,"multipart/form-data; boundary=xyz",body)["status"],"completed")
            self.assertEqual(f.result(ref)["result"]["bytes"],len(raw))
            self.assertNotIn("raw",f.STATE[ref])
            with self.assertRaises(ValueError):f.bounded_analyze("txt",b"x"*(10*1024*1024+1))
    def test_async_speech_and_single_worker(self):
        with patch.dict(os.environ,{"CLOUD_ASYNC_SPEECH_PREVIEW":"approved","CLOUD_SPEECH_PREVIEW":"disabled"}):
            self.assertTrue(f.capabilities()["async_speech_enabled"])
            r=f.inline("mp3",base64.b64encode(SPEECH_MP3).decode(),True)
            self.assertEqual(r["status"],"processing")
            ref=r["file_ref"];self.assertNotIn("raw",f.STATE[ref])
            self.assertFalse(f.SLOTS.acquire(blocking=False))
            deadline=time.monotonic()+60
            while time.monotonic()<deadline and f.result(ref)["status"]=="processing":time.sleep(.25)
            done=f.result(ref);self.assertEqual(done["status"],"completed",done)
            a=done["result"]["analysis"];self.assertTrue(a["transcription"]);self.assertTrue(a["transcript"].strip());self.assertTrue(a["decoded_audio_complete"]);self.assertEqual(done["result"]["external_calls"],0)
    def test_long_audio_explicit_truncation(self):
        b=io.BytesIO()
        with wave.open(b,"wb") as w:w.setparams((1,2,16000,31*16000,"NONE","not compressed"));w.writeframes(b"\0"*(31*32000))
        with patch.dict(os.environ,{"CLOUD_ASYNC_SPEECH_PREVIEW":"approved","CLOUD_SPEECH_PREVIEW":"disabled"}):
            a=m.audio(b.getvalue(),"wav")
            self.assertTrue(a["audio_truncated"]);self.assertFalse(a["decoded_audio_complete"]);self.assertEqual(a["audio_preview_max_seconds"],30)
    def test_model_hash(self):
        for name in m.ASSET_HASHES:self.assertTrue(m.asset(name).exists())
if __name__=="__main__":unittest.main()
