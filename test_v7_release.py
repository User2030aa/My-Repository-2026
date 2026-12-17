"""Validate release readiness over actual local HTTP MCP endpoints."""
import json
import os
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
import cloud_private

class V7ReleaseTests(unittest.TestCase):
    def test_private_http_release_smoke(self):
        for flag in ("disabled","approved"):
            with self.subTest(flag=flag),patch.dict(os.environ,{"CLOUD_V7_EXCHANGE":flag}),patch("urllib.request.urlopen") as send:
                server=cloud_private.start(0)
                def call(method,params=None):
                    conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                    try:
                        body=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params or {}})
                        conn.request("POST","/mcp",body,{"Content-Type":"application/json"})
                        response=conn.getresponse()
                        self.assertEqual(response.status,200)
                        return json.loads(response.read())["result"]
                    finally:conn.close()
                try:
                    info=call("initialize")["serverInfo"]
                    tools=call("tools/list")["tools"]
                    names={t["name"] for t in tools}
                    report=json.loads(call("tools/call",{"name":"bridge_status","arguments":{}})["content"][0]["text"])
                    if flag=="approved":
                        self.assertEqual(info["version"],"7.0.0-preview.7")
                        self.assertEqual(report["v7_tool_count"],15)
                        self.assertEqual(sum(n.startswith("v7_") and n not in {x["name"] for x in cloud_private.TOOLS} for n in names),15)
                        self.assertTrue(report["v7_self_test"]["passed"])
                        self.assertEqual(report["v7_self_test"]["external_calls"],0)
                        result=call("tools/call",{"name":"v7_self_test","arguments":{}})
                        self.assertFalse(result["isError"])
                    else:
                        self.assertFalse(report["v7_exchange_enabled"])
                        self.assertNotIn("v7_self_test",names)
                    send.assert_not_called()
                finally:
                    server.shutdown()
                    server.server_close()

if __name__=="__main__":
    unittest.main()

