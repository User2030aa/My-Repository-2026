import base64
import hashlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import cloud_private as app

def sha(data):
    return hashlib.sha256(data).hexdigest()

def rpc(name, **arguments):
    result=app.rpc({"jsonrpc":"2.0","id":1,"method":"tools/call",
                    "params":{"name":name,"arguments":arguments}})["result"]
    return result["isError"],json.loads(result["content"][0]["text"])

class V7MCPTests(unittest.TestCase):
    def test_idempotent_retry_and_disk_consistency(self):
        raw=b"amount,vat\n100,15\n"
        first,second=raw[:11],raw[11:]
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved"}):
            ref=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)[1]["transfer_ref"]
            def put(offset,data):
                return rpc("v7_upload_chunk",transfer_ref=ref,offset=offset,
                           data_base64=base64.b64encode(data).decode(),sha256=sha(data))
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    responses=list(pool.map(lambda _:put(0,first), range(2)))
                self.assertTrue(all(not bad for bad,_ in responses))
                self.assertEqual(sorted(out["replayed"] for _,out in responses),[False,True])
                self.assertTrue(all(out["offset"]==len(first) for _,out in responses))
                self.assertTrue(put(0,b"x"+first[1:])[0])
                self.assertTrue(put(len(first)-1,first[-1:]+second)[0])
                self.assertTrue(put(len(first)+1,second)[0])
                self.assertFalse(rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"])
                self.assertEqual(rpc("v7_resume_transfer",transfer_ref=ref)[1]["remaining_bytes"],len(second))
                self.assertFalse(put(len(first),second)[0])
                self.assertTrue(rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"])
                self.assertTrue(put(0,first)[1]["replayed"])
                self.assertTrue(rpc("v7_resume_transfer",transfer_ref=ref)[1]["complete"])
                with app.v7.LOCK:
                    with app.v7.STATE[ref]["path"].open("ab") as f:
                        f.write(b"x")
                self.assertTrue(rpc("v7_resume_transfer",transfer_ref=ref)[0])
                self.assertTrue(rpc("v7_verify_transfer",transfer_ref=ref)[0])
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)

    def test_disabled(self):
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":""}):
            names=[x["name"] for x in app.rpc({"jsonrpc":"2.0","method":"tools/list","id":1})["result"]["tools"]]
            self.assertNotIn("v7_upload_start",names)
            self.assertTrue(rpc("v7_status")[0])

    def test_transfer_and_compare(self):
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved"}):
            names=[x["name"] for x in app.rpc({"jsonrpc":"2.0","method":"tools/list","id":1})["result"]["tools"]]
            self.assertIn("v7_upload_start",names)
            raw=b"amount,vat\n100,15\n200,30\n"
            self.assertTrue(rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=False)[0])
            bad,start=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)
            self.assertFalse(bad)
            ref=start["transfer_ref"]
            try:
                self.assertTrue(rpc("v7_csv_reference",transfer_ref=ref)[0])
                for offset,chunk in ((0,raw[:10]),(10,raw[10:])):
                    args=dict(transfer_ref=ref,offset=offset,data_base64=base64.b64encode(chunk).decode())
                    self.assertTrue(rpc("v7_upload_chunk",**args,sha256="bad")[0])
                    bad,out=rpc("v7_upload_chunk",**args,sha256=sha(chunk))
                    self.assertFalse(bad)
                    self.assertEqual(out["offset"],offset+len(chunk))
                    self.assertEqual(rpc("v7_resume_transfer",transfer_ref=ref)[1]["offset"],out["offset"])
                self.assertTrue(rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"])
                totals=rpc("v7_csv_reference",transfer_ref=ref)[1]["totals"]
                self.assertEqual(totals,{"amount":"300","vat":"45"})
                bad,out=rpc("v7_triple_verification",transfer_ref=ref,chatgpt=totals,claude=totals)
                self.assertFalse(bad)
                self.assertTrue(out["passed"])
                self.assertEqual(out["model_result_provenance"],"caller_supplied_unverified")
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)
            self.assertTrue(rpc("v7_resume_transfer",transfer_ref=ref)[0])

    def test_approved_review(self):
        raw=b"amount,vat\n100,15\n200,30\n300,45\n400,60\n"
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved"}), \
             patch.multiple(app,LIVE=True,KEY="test-only",MODEL="mock"), \
             patch("urllib.request.urlopen") as send:
            ref=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)[1]["transfer_ref"]
            try:
                rpc("v7_upload_chunk",transfer_ref=ref,offset=0,data_base64=base64.b64encode(raw).decode(),sha256=sha(raw))
                rpc("v7_verify_transfer",transfer_ref=ref)
                bad,preview=rpc("v7_prepare_review",transfer_ref=ref,chatgpt={"amount":"1000","vat":"150"})
                self.assertFalse(bad)
                report=preview["report_ref"]
                phash=preview["preview_sha256"]
                self.assertFalse(preview["external_sent"])
                self.assertNotIn("100,15",preview["claude_preview"])
                self.assertTrue(rpc("v7_confirm_review",report_ref=report,preview_sha256="wrong")[0])
                self.assertEqual(rpc("v7_confirm_review",report_ref=report,preview_sha256=phash)[1]["status"],"pending")
                send.assert_not_called()
                task=app.approval_page(report)
                answer=json.dumps({"amount":"1000","vat":"150"})
                send.return_value.__enter__.return_value.read.return_value=json.dumps({"content":[{"type":"text","text":answer}]}).encode()
                self.assertEqual(app.approve(report,task["csrf"],phash)["status"],"completed")
                bad,out=rpc("v7_confirm_review",report_ref=report,preview_sha256=phash)
                self.assertFalse(bad)
                self.assertTrue(out["verification"]["passed"])
                self.assertEqual(out["model_result_provenance"]["claude"],"approved_provider_response")
                self.assertEqual(out["file_sha256"],sha(raw))
                artifact=out["report"];report_ref=artifact["transfer_ref"]
                try:
                    bad,chunk=rpc("v7_download_chunk",transfer_ref=report_ref)
                    self.assertFalse(bad,chunk)
                    report_bytes=base64.b64decode(chunk["data_base64"])
                    self.assertEqual(sha(report_bytes),artifact["sha256"])
                    self.assertTrue(json.loads(report_bytes)["verification"]["passed"])
                    again=rpc("v7_confirm_review",report_ref=report,preview_sha256=phash)[1]
                    self.assertEqual(again["report"],artifact)
                finally:rpc("v7_release_transfer",transfer_ref=report_ref)
                with self.assertRaises(ValueError):
                    app.approve(report,task["csrf"],phash)
                send.assert_called_once()
                # An invalid provider result must not become a successful match.
                with app.LOCK:
                    app.STATE[report]["answer"]='{"amount":"bad","vat":"150"}'
                bad,out=rpc("v7_confirm_review",report_ref=report,preview_sha256=phash)
                self.assertFalse(bad)
                self.assertEqual(out["verification_status"],"unverified")
                self.assertNotIn("verification",out)
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)

    def test_review_rejects_extra_columns(self):
        raw=b"amount,vat,name\n1,1,A\n2,2,B\n3,3,C\n4,4,D\n"
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved"}),patch("urllib.request.urlopen") as send:
            ref=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)[1]["transfer_ref"]
            try:
                rpc("v7_upload_chunk",transfer_ref=ref,offset=0,data_base64=base64.b64encode(raw).decode(),sha256=sha(raw))
                rpc("v7_verify_transfer",transfer_ref=ref)
                self.assertTrue(rpc("v7_prepare_review",transfer_ref=ref,chatgpt={"amount":"10","vat":"10"})[0])
                send.assert_not_called()
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)

    def test_staged_multiformat_analysis(self):
        from test_cloud_files import fixture
        import cloud_files
        flags={"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"disabled"}
        with patch.dict(os.environ,flags),patch("urllib.request.urlopen") as send:
            bad,caps=rpc("v7_file_capabilities")
            self.assertFalse(bad)
            self.assertEqual(set(caps["native_formats"]),set(cloud_files.KINDS))
            fixtures=[(ext,fixture(ext)) for ext in cloud_files.KINDS]
            fixtures.extend((ext,b"raise RuntimeError('Never execute this synthetic source')") for ext in caps["plain_text_formats"])
            for ext,raw in fixtures:
                with self.subTest(ext=ext):
                    ref=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)[1]["transfer_ref"]
                    try:
                        self.assertTrue(rpc("v7_analyze_file",transfer_ref=ref,format=ext)[0])
                        rpc("v7_upload_chunk",transfer_ref=ref,offset=0,data_base64=base64.b64encode(raw).decode(),sha256=sha(raw))
                        rpc("v7_verify_transfer",transfer_ref=ref)
                        bad,result=rpc("v7_analyze_file",transfer_ref=ref,format=ext)
                        self.assertFalse(bad,result)
                        self.assertEqual(result["requested_format"],ext)
                        self.assertEqual(result["sha256"],sha(raw))
                        self.assertEqual(result["external_calls"],0)
                        if ext in caps["plain_text_formats"]:
                            self.assertEqual(result["parser_format"],"txt")
                        if ext=="xlsx":
                            self.assertEqual(result["analysis"]["sheets"][0]["numeric_columns"][0]["sum"],"20")
                        self.assertTrue(rpc("v7_analyze_file",transfer_ref=ref,format="exe")[0])
                    finally:
                        rpc("v7_release_transfer",transfer_ref=ref)
            send.assert_not_called()

    def test_large_staged_transfer(self):
        raw=b"synthetic text\n" * 160000
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"disabled"}):
            self.assertGreater(len(raw),2*1024*1024)
            self.assertTrue(rpc("v7_upload_start",size=33*1024*1024,sha256=sha(raw),synthetic=True)[0])
            bad,start=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)
            self.assertFalse(bad)
            ref=start["transfer_ref"]
            try:
                chunk_size=start["max_chunk_bytes"]
                for offset in range(0,len(raw),chunk_size):
                    chunk=raw[offset:offset+chunk_size]
                    bad,out=rpc("v7_upload_chunk",transfer_ref=ref,offset=offset,
                                data_base64=base64.b64encode(chunk).decode(),sha256=sha(chunk))
                    self.assertFalse(bad,out)
                    self.assertEqual(rpc("v7_resume_transfer",transfer_ref=ref)[1]["offset"],offset+len(chunk))
                self.assertTrue(rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"])
                bad,result=rpc("v7_analyze_file",transfer_ref=ref,format="txt")
                self.assertFalse(bad,result)
                self.assertEqual(result["analysis_kind"],"streaming_summary")
                self.assertEqual(result["analysis"]["lines"],160000)
                self.assertEqual(result["sha256"],sha(raw))
                caps=rpc("v7_file_capabilities")[1]
                self.assertEqual(caps["max_analysis_bytes"],1024*1024)
                self.assertEqual(caps["max_streaming_analysis_bytes"],32*1024*1024)
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)

    def test_stream_above_ten_mib(self):
        raw=b"amount,vat\n"+b"100000000000.00,15000000000.00\n"*360000
        self.assertGreater(len(raw),10*1024*1024)
        flags={"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"approved",
               "CLOUD_LARGE_UPLOAD_PREVIEW":"approved"}
        with patch.dict(os.environ,flags),patch("urllib.request.urlopen") as send:
            ref=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)[1]["transfer_ref"]
            try:
                for offset in range(0,len(raw),65536):
                    chunk=raw[offset:offset+65536]
                    self.assertFalse(rpc("v7_upload_chunk",transfer_ref=ref,offset=offset,
                                         data_base64=base64.b64encode(chunk).decode(),sha256=sha(chunk))[0])
                self.assertTrue(rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"])
                bad,result=rpc("v7_analyze_file",transfer_ref=ref,format="csv")
                self.assertFalse(bad,result)
                self.assertEqual(result["analysis_kind"],"streaming_summary")
                self.assertEqual(result["analysis"]["rows"],360001)
                self.assertEqual(result["analysis"]["numeric_columns"][0]["sum"],"36000000000000000.00")
                self.assertEqual(result["sha256"],sha(raw))
                self.assertTrue(rpc("v7_analyze_file",transfer_ref=ref,format="xlsx")[0])
                send.assert_not_called()
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)

    def test_stream_at_staging_quota(self):
        raw=b"a\n"*(16*1024*1024)
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"disabled"}):
            digest=sha(raw)
            bad,start=rpc("v7_upload_start",size=len(raw),sha256=digest,synthetic=True)
            self.assertFalse(bad,start)
            ref=start["transfer_ref"]
            try:
                self.assertTrue(rpc("v7_upload_start",size=1,sha256=sha(b"x"),synthetic=True)[0])
                for offset in range(0,len(raw),65536):
                    chunk=raw[offset:offset+65536]
                    self.assertFalse(rpc("v7_upload_chunk",transfer_ref=ref,offset=offset,
                                         data_base64=base64.b64encode(chunk).decode(),sha256=sha(chunk))[0])
                self.assertTrue(rpc("v7_verify_transfer",transfer_ref=ref)[1]["verified"])
                bad,result=rpc("v7_analyze_file",transfer_ref=ref,format="txt")
                self.assertFalse(bad,result)
                self.assertEqual(result["bytes"],32*1024*1024)
                self.assertEqual(result["analysis"]["lines"],16*1024*1024)
                self.assertEqual(result["sha256"],digest)
            finally:
                rpc("v7_release_transfer",transfer_ref=ref)

if __name__=="__main__":
    unittest.main()

