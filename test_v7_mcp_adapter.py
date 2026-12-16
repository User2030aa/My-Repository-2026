import base64
import hashlib
import json
import os
import unittest
from unittest.mock import patch
import cloud_private as app

def sha(data):
    return hashlib.sha256(data).hexdigest()

def rpc(name, **arguments):
    result=app.rpc({"jsonrpc":"2.0","id":1,"method":"tools/call",
                    "params":{"name":name,"arguments":arguments}})["result"]
    return result["isError"],json.loads(result["content"][0]["text"])

class V7MCPTests(unittest.TestCase):
    def test_disabled(self):
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":""}):
            names=[x["name"] for x in app.rpc({"method":"tools/list","id":1})["result"]["tools"]]
            self.assertNotIn("v7_upload_start",names)
            self.assertTrue(rpc("v7_status")[0])

    def test_transfer_and_compare(self):
        with patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":"approved"}):
            names=[x["name"] for x in app.rpc({"method":"tools/list","id":1})["result"]["tools"]]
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

if __name__=="__main__":
    unittest.main()
