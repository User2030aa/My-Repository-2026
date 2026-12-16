import base64
import hashlib
import os
import time
import unittest
from unittest.mock import patch
import v7_mcp_adapter as v
import v7_local
from test_v7_mcp_adapter import rpc

FLAGS={"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"approved",
       "CLOUD_PUBLIC_FILE_PREVIEW":"approved","CLOUD_V7_PUBLIC_STAGING":"approved",
       "CLOUD_ASYNC_SPEECH_PREVIEW":"disabled","CLOUD_SPEECH_PREVIEW":"disabled"}
def sha(raw):return hashlib.sha256(raw).hexdigest()

class PublicStagingTests(unittest.TestCase):
    def test_public_requires_separate_flag(self):
        raw=b"amount,vat\n100,15\n200,30\n300,45\n400,60\n"
        args={"size":len(raw),"sha256":sha(raw),"synthetic":False,"public_data":True}
        for key in ("CLOUD_V7_PUBLIC_STAGING","CLOUD_PUBLIC_FILE_PREVIEW","CLOUD_MEDIA_PREVIEW"):
            with self.subTest(flag=key),patch.dict(os.environ,{**FLAGS,key:"disabled"}):
                self.assertTrue(rpc("v7_upload_start",**args)[0])
        with patch.dict(os.environ,FLAGS),patch("urllib.request.urlopen") as send:
            self.assertTrue(rpc("v7_upload_start",**{**args,"synthetic":True})[0])
            self.assertTrue(rpc("v7_file_capabilities")[1]["public_nonconfidential_staging_enabled"])
            bad,start=rpc("v7_upload_start",**args)
            self.assertFalse(bad,start)
            ref=start["transfer_ref"]
            try:
                self.assertEqual(start["data_scope"],"public_nonconfidential")
                self.assertFalse(rpc("v7_upload_chunk",transfer_ref=ref,offset=0,data_base64=base64.b64encode(raw).decode(),sha256=sha(raw))[0])
                out=rpc("v7_verify_transfer",transfer_ref=ref)[1]
                self.assertTrue(out["verified"])
                self.assertEqual(out["manifest"]["recipient"],"local_analysis")
                self.assertFalse(out["external_sent"])
                bad,out=rpc("v7_analyze_file",transfer_ref=ref,format="csv")
                self.assertFalse(bad,out)
                self.assertEqual(out["data_scope"],"public_nonconfidential")
                self.assertFalse(out["synthetic_only"])
                self.assertEqual(out["external_calls"],0)
                self.assertTrue(rpc("v7_prepare_review",transfer_ref=ref,chatgpt={"amount":"1000","vat":"150"})[0])
                with patch.dict(os.environ,{"CLOUD_V7_PUBLIC_STAGING":"disabled"}):
                    self.assertTrue(rpc("v7_resume_transfer",transfer_ref=ref)[0])
                    self.assertFalse(rpc("v7_release_transfer",transfer_ref=ref)[0])
            finally:
                if ref in v.STATE:rpc("v7_release_transfer",transfer_ref=ref)
            send.assert_not_called()

    def test_expiry_cleanup_and_standalone_scope(self):
        raw=b"public test fixture"
        with patch.dict(os.environ,FLAGS):
            bad,start=rpc("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=False,public_data=True)
            self.assertFalse(bad,start)
            ref=start["transfer_ref"]
            with v.LOCK:
                path=v.STATE[ref]["path"]
                v.STATE[ref]["expiry"]=time.monotonic()-1
                v._prune()
            self.assertFalse(path.exists())
            self.assertNotIn(ref,v.STATE)
            self.assertTrue(v.SWEEPER.is_alive())
            result=v7_local.rpc({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"v7_upload_start","arguments":{"size":len(raw),"sha256":sha(raw),"synthetic":False,"public_data":True}}})
            self.assertTrue(result["result"]["isError"])

if __name__=="__main__":unittest.main()
