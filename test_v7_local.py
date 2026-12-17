import base64
import hashlib
import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
import v7_local

class LocalTests(unittest.TestCase):
    def test_local_http_staging(self):
        server=v7_local.make_server(0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def request(method,path,body=None,headers=None):
            c=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
            try:
                c.request(method,path,body,headers or {})
                r=c.getresponse();return r.status,r.read()
            finally:c.close()
        def call(method,params=None):
            status,body=request("POST","/mcp",json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params or {}}),{"Content-Type":"application/json"})
            self.assertEqual(status,200)
            return json.loads(body)["result"]
        def tool(name,**args):
            return call("tools/call",{"name":name,"arguments":args})
        def value(name,**args):
            r=tool(name,**args);self.assertFalse(r["isError"],r)
            return json.loads(r["content"][0]["text"])
        ref=None
        try:
            with patch("urllib.request.urlopen") as network:
                self.assertEqual(request("GET","/healthz")[0],200)
                self.assertEqual(request("GET","/mcp")[0],405)
                self.assertEqual(request("GET","/healthz",headers={"Host":"untrusted.example"})[0],403)
                self.assertEqual(request("POST","/mcp","{}",{"Origin":"https://untrusted.example","Content-Type":"application/json"})[0],403)
                self.assertEqual(call("initialize")["serverInfo"]["version"],v7_local.VERSION)
                names={x["name"] for x in call("tools/list")["tools"]}
                self.assertIn("v7_upload_start",names)
                self.assertNotIn("ask_claude",names)
                self.assertNotIn("v7_prepare_review",names)
                self.assertTrue(tool("ask_claude",prompt="test")["isError"])
                self.assertFalse(value("v7_status")["live_provider_enabled"])
                self.assertTrue(value("v7_self_test")["passed"])
                raw=b"amount,vat\n100,15\n200,30\n"
                sha=lambda b:hashlib.sha256(b).hexdigest()
                self.assertTrue(tool("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=False)["isError"])
                ref=value("v7_upload_start",size=len(raw),sha256=sha(raw),synthetic=True)["transfer_ref"]
                for offset,data in [(0,raw[:10]),(10,raw[10:])]:
                    args=dict(transfer_ref=ref,offset=offset,data_base64=base64.b64encode(data).decode(),sha256=sha(data))
                    self.assertFalse(value("v7_upload_chunk",**args)["replayed"])
                    self.assertTrue(value("v7_upload_chunk",**args)["replayed"])
                self.assertEqual(value("v7_resume_transfer",transfer_ref=ref)["remaining_bytes"],0)
                self.assertTrue(value("v7_verify_transfer",transfer_ref=ref)["verified"])
                self.assertEqual(value("v7_csv_reference",transfer_ref=ref)["totals"],{"amount":"300","vat":"45"})
                # On Linux this exercises the Windows routing policy; on a
                # Windows runner both parent and worker are actually Windows.
                with patch.object(v7_local.v7.sys,"platform","win32"),patch.dict("os.environ",{"CLOUD_MEDIA_PREVIEW":"approved","ANTHROPIC_API_KEY":"test-only-not-a-secret"}):
                    caps=value("v7_file_capabilities")
                    self.assertEqual(caps["worker_mode"],"windows_local_documents")
                    self.assertTrue({"docx","xlsx","pptx","odt","json","zip"}<=set(caps["native_formats"]))
                    self.assertFalse(caps["media_readiness"]["media_enabled"])
                    result=value("v7_analyze_file",transfer_ref=ref,format="csv")
                    self.assertEqual(result["analysis_kind"],"streaming_summary")
                    self.assertEqual(result["analysis"]["numeric_columns"][0]["sum"],"300")
                    self.assertEqual(result["sha256"],sha(raw))
                    self.assertEqual(result["external_calls"],0)
                    self.assertEqual(value("v7_analyze_file",transfer_ref=ref,format="py")["parser_format"],"txt")
                    self.assertTrue(tool("v7_analyze_file",transfer_ref=ref,format="xlsx")["isError"])
                network.assert_not_called()
        finally:
            if ref:value("v7_release_transfer",transfer_ref=ref)
            server.shutdown();server.server_close();thread.join(timeout=2)

if __name__=="__main__":unittest.main()
