"""Regression fixtures for the V7 preview.7 stress audit. No provider calls."""
import base64,hashlib,io,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import cloud_files,cloud_private,v7_local,v7_local_files,v7_local_claude,v7_mcp_adapter as v7
from v7_file_engine import stream_summary
from v7_verification import reconcile
from test_v7_local_files import zfile

def rpc(app,name,**args):
    r=app.rpc({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}})["result"]
    return r["isError"],json.loads(r["content"][0]["text"])

def sha(raw):return hashlib.sha256(raw).hexdigest()

class HardeningTests(unittest.TestCase):
    def checked(self,app,raw,format):
        bad,r=rpc(app,"v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)
        self.assertFalse(bad,r);ref=r["transfer_ref"]
        try:
            for offset in range(0,len(raw),32768):
                chunk=raw[offset:offset+32768]
                bad,out=rpc(app,"v7_upload_chunk",transfer_ref=ref,offset=offset,data_base64=base64.b64encode(chunk).decode(),sha256=sha(chunk))
                self.assertFalse(bad,out)
            self.assertTrue(rpc(app,"v7_verify_transfer",transfer_ref=ref)[1]["verified"])
            bad,result=rpc(app,"v7_analyze_file",transfer_ref=ref,format=format)
            self.assertFalse(bad,result)
            self.assertEqual(result["sha256"],sha(raw))
            self.assertEqual(result["external_calls"],0)
            return result
        finally:rpc(app,"v7_release_transfer",transfer_ref=ref)

    def test_same_stress_5000_and_excel_in_both_runtimes(self):
        pattern=b"1000000.01,150000.00\n-999999.99,-150000.00\n0.01,0.00\n0.00,0.00\n13.37,2.01\n-2.50,-0.38\n111.11,16.67\n0.99,0.15\n"
        raw=b"amount,vat\n"+pattern*625
        vals=["12.5","3.2","99.98999999999999","0.01","1200"]
        sheet='<worksheet><sheetData><row><c r="A1" t="inlineStr"><is><t>unit_cost</t></is></c></row>'+''.join(f'<row><c r="A{i+2}"><v>{x}</v></c></row>' for i,x in enumerate(vals))+'</sheetData></worksheet>'
        xlsx=zfile({"xl/workbook.xml":"<workbook/>","xl/worksheets/sheet1.xml":sheet})
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"disabled"}),patch("urllib.request.urlopen") as send:
            for app in (v7_local,cloud_private):
                with self.subTest(app=app.__name__):
                    a=self.checked(app,raw,"csv")
                    self.assertEqual(a["analysis_kind"],"streaming_summary")
                    self.assertEqual(a["analysis"]["data_rows"],5000)
                    self.assertEqual([c["sum"] for c in a["analysis"]["numeric_columns"]],["76875.00","11531.25"])
                    x=self.checked(app,xlsx,"xlsx")["analysis"]["sheets"][0]
                    self.assertEqual(x["numeric_columns"][0]["numeric_count"],5)
                    self.assertEqual(x["numeric_columns"][0]["sum"],"1315.70")
            send.assert_not_called()

    def test_invalid_missing_and_exact_cent(self):
        bad=b"amount,vat\n100.00,15.00\nNaN,2.00\n20.00,oops\n,3.00\n"
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"disabled"}):
            for app in (v7_local,cloud_private):
                a=self.checked(app,bad,"csv")["analysis"]
                self.assertFalse(a["numeric_summary_complete"])
                self.assertEqual([c["sum"] for c in a["numeric_columns"]],[None,None])
                self.assertEqual(a["numeric_columns"][0]["missing_count"],1)
                self.assertEqual(a["numeric_columns"][1]["invalid_count"],1)
        self.assertFalse(reconcile({"a":"100.01"},{"a":"100.00"},{"a":"100.00"})["passed"])
        self.assertEqual(reconcile({"a":"1.00"},{"a":"1"},{"a":"1"})["tolerance"],"0")

    def test_numeric_text_never_rounded_and_headerless_excel(self):
        a=stream_summary(io.BytesIO(b"amount\n99.98999999999999\n0.00000000000001\n"),"csv")["analysis"]
        self.assertEqual(a["numeric_columns"][0]["sum"],"99.99000000000000")
        x=zfile({"xl/workbook.xml":"<workbook/>","xl/worksheets/sheet1.xml":'<worksheet><sheetData><row><c r="A1"><v>1</v></c></row><row><c r="A2"><v>2</v></c></row></sheetData></worksheet>'})
        self.assertEqual(cloud_files.analyze("xlsx",x)["analysis"]["sheets"][0]["numeric_columns"][0]["sum"],"3")

    def test_sanitized_cli_errors(self):
        lc=v7_local_claude
        err=lc._classify_cli_failure("429 rate limit secret-private-token",True)
        self.assertEqual(err.code,"CLI_RATE_LIMIT")
        self.assertTrue(err.attempted)
        self.assertNotIn("secret-private-token",str(err))
        self.assertEqual(lc._classify_cli_failure("unknown option --safe-mode",True).code,"CLI_FLAGS_UNSUPPORTED")
        self.assertIn("--mcp-config",lc.FLAGS)
        self.assertEqual(lc.FLAGS[lc.FLAGS.index("--tools")+1],"")
        self.assertFalse(v7.safe_tool_error(ValueError("Unknown or expired transfer"))["retryable"])
        self.assertEqual(v7.safe_tool_error(ValueError("Worker busy"))["error_code"],"WORKER_BUSY")

    def test_real_process_restart_local_synthetic_journal(self):
        raw=b"amount,vat\n100,15\n200,30\n"
        with tempfile.TemporaryDirectory() as directory:
            seed="""import base64,hashlib,json,sys,v7_mcp_adapter as v
v.enable_local_resume(sys.argv[1]);data=base64.b64decode(sys.argv[2]);ref=v.v7_upload_start(len(data),hashlib.sha256(data).hexdigest(),True)['transfer_ref'];p=data[:10];v.v7_upload_chunk(ref,0,base64.b64encode(p).decode(),hashlib.sha256(p).hexdigest());print(json.dumps(ref))"""
            ref=json.loads(subprocess.check_output([sys.executable,"-c",seed,directory,base64.b64encode(raw).decode()],text=True))
            resume="""import base64,hashlib,json,sys,v7_mcp_adapter as v
v.enable_local_resume(sys.argv[1]);data=base64.b64decode(sys.argv[2]);ref=sys.argv[3];before=v.v7_resume_transfer(ref);p=data[10:];v.v7_upload_chunk(ref,10,base64.b64encode(p).decode(),hashlib.sha256(p).hexdigest());verified=v.v7_verify_transfer(ref);totals=v.v7_csv_reference(ref);v.v7_release_transfer(ref);print(json.dumps([before,verified,totals]))"""
            before,verified,totals=json.loads(subprocess.check_output([sys.executable,"-c",resume,directory,base64.b64encode(raw).decode(),ref],text=True))
            self.assertEqual(before["offset"],10);self.assertFalse(before["verified"])
            self.assertTrue(verified["verified"])
            self.assertEqual(totals["totals"],{"amount":"300","vat":"45"})
            self.assertFalse(list(Path(directory).glob("*.part")))
            self.assertFalse(list(Path(directory).glob("*.json")))

    def test_corrupt_restart_prefix_rejected(self):
        from v7_resume_store import ResumeStore
        import time,secrets
        raw=b"synthetic"
        with tempfile.TemporaryDirectory() as d:
            st=ResumeStore(d,600,1024,2)
            ref=secrets.token_urlsafe(32);p=st.path(ref);p.write_bytes(raw)
            t={"scope":"synthetic","size":len(raw),"sha":sha(raw),"offset":len(raw),
               "expiry":time.monotonic()+600,"_prefix":hashlib.sha256(raw)}
            st.save(ref,t);st.close()
            p.write_bytes(b"corrupted")
            st=ResumeStore(d,600,1024,2)
            try:
                self.assertEqual(st.restore(),{})
                self.assertFalse(p.exists())
            finally:st.close()

    def test_offline_real_ocr_if_installed(self):
        from media_test_fixtures import EN_PNG
        with patch.dict(os.environ,{"V7_LOCAL_OFFLINE_MEDIA":"approved"}):
            ready=v7_local_files.offline_media_readiness()
            if not ready["ocr_prerequisites_present"]:self.skipTest("Reviewed offline OCR prerequisites not installed")
            a=self.checked(v7_local,EN_PNG,"png")["analysis"]
            self.assertTrue(a["ocr_performed"])
            self.assertIn("SYNTHETIC TEST 123",a["ocr_text"])

    def test_offline_real_speech_if_installed(self):
        from media_test_fixtures import SPEECH_MP3
        with patch.dict(os.environ,{"V7_LOCAL_OFFLINE_MEDIA":"approved"}):
            ready=v7_local_files.offline_media_readiness()
            if not ready["speech_prerequisites_present"]:self.skipTest("Reviewed offline speech prerequisites not installed")
            a=self.checked(v7_local,SPEECH_MP3,"mp3")["analysis"]
            self.assertTrue(a["transcription"])
            self.assertTrue(a["transcript"].strip())

    def test_offline_opt_in_default_disabled(self):
        with patch.dict(os.environ,{"V7_LOCAL_OFFLINE_MEDIA":""}):
            ready=v7_local_files.offline_media_readiness()
            self.assertFalse(ready["media_enabled"]);self.assertFalse(ready["ocr_prerequisites_present"])

if __name__=="__main__":unittest.main()
