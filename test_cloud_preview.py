import base64
import os
import unittest
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlencode
import re
import subprocess
import sys
from pathlib import Path
import cloud_preview as app

def shared_v6_version():
    import shared_v6
    return shared_v6.VERSION


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.password = "test-only-password-not-a-secret"
        self.auth = "Basic " + base64.b64encode(("demo:" + self.password).encode()).decode()

    def request(self, method, path, body=None, auth=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        headers = {}
        if auth:
            headers["Authorization"] = auth
        if body:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def test_health_and_fail_closed(self):
        with patch.object(app, "READY", False):
            self.assertEqual(self.request("GET", "/healthz")[0], 200)
            self.assertEqual(self.request("GET", "/")[0], 503)

    def test_explicit_single_use_consent(self):
        with patch.object(app.cloud_private, "LIVE", True), patch.object(app, "READY", True), patch.object(app, "PASSWORD", self.password), patch.object(app, "LAST_CALL", -1000), patch.object(app, "answer", return_value="mocked") as mock:
            self.assertEqual(self.request("GET", "/")[0], 401)
            status, page = self.request("GET", "/", auth=self.auth)
            self.assertEqual(status, 200)
            mock.assert_not_called()
            token = re.search(r'name="token" value="([^"]+)"', page).group(1)
            payload = urlencode({"token": token, "approve": "yes"})
            self.assertEqual(self.request("POST", "/confirm", payload, self.auth)[0], 200)
            self.assertEqual(self.request("POST", "/confirm", payload, self.auth)[0], 403)
            mock.assert_called_once_with()


    def test_legacy_provider_also_disabled(self):
        with patch.object(app.cloud_private, "LIVE", False), patch.object(app, "READY", True), patch.object(app, "PASSWORD", self.password), patch.object(app, "answer") as mock:
            status, body = self.request("GET", "/", auth=self.auth)
            self.assertEqual(status, 200)
            self.assertNotIn('action="/confirm"', body)
            self.assertEqual(self.request("POST", "/confirm", "token=x&approve=yes", self.auth)[0], 403)
            mock.assert_not_called()

    def test_numeric_csv(self):
        from cloud_tools import analyze_csv, SAMPLE
        self.assertEqual(analyze_csv(SAMPLE), {"rows":3,"amount":"600.00","rejected":"30.00","rejection_rate_pct":"5.00"})
        for raw in (b"patient,amount\nname,1", b"amount,rejected\n1,2", b"amount,rejected\n=1,0", b"amount,rejected\n0,0"):
            with self.assertRaises(ValueError):
                analyze_csv(raw)

    def test_public_mcp_demo(self):
        from cloud_tools import rpc
        def call(method, params):
            return rpc({"jsonrpc":"2.0","id":1,"method":method,"params":params})
        self.assertEqual(call("initialize", {"protocolVersion":"2025-11-25"})["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(len(call("tools/list", {})["result"]["tools"]), 9)
        result = call("tools/call", {"name":"demo_csv_analysis","arguments":{}})
        self.assertIn("5.00", result["result"]["content"][0]["text"])
        self.assertIn("error", call("tools/call", {"name":"demo_csv_analysis","arguments":{"file":"private"}}))

    def test_shared_v6_tools(self):
        from cloud_tools import rpc
        from shared_v6 import HANDLERS
        for name in HANDLERS:
            msg={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":{}}}
            self.assertFalse(rpc(msg)["result"]["isError"])
            msg["params"]["arguments"]={"private":"not accepted"}
            self.assertIn("error",rpc(msg))
        from shared_v6 import reconciliation, rcm, score
        self.assertEqual(reconciliation()["absolute"], "25.00")
        self.assertEqual(rcm()["denial_pct"], "13.33")
        self.assertEqual(score()["model_answers"], {})

    def test_v6_dashboard_auth(self):
        with patch.object(app, "READY", True), patch.object(app, "PASSWORD", self.password):
            self.assertEqual(self.request("GET", "/v6-demo")[0], 401)
            status, body = self.request("GET", "/v6-demo", auth=self.auth)
            self.assertEqual(status, 200)
            # From shared_v6.VERSION, now the single V6 version for every V6 surface.
            self.assertIn(shared_v6_version(), body)

    def test_csv_route_requires_auth(self):
        with patch.object(app, "READY", True), patch.object(app, "PASSWORD", self.password):
            self.assertEqual(self.request("GET", "/csv")[0], 401)
            self.assertEqual(self.request("GET", "/csv", auth=self.auth)[0], 200)

    def test_approval_link_survives_a_client_tracking_query(self):
        """ChatGPT appends utm_source to the approval link it renders. The ref checks
        used to read it as part of the ref and answer 404 on a valid approval."""
        ref = app.cloud_private.create({"status": "pending", "prompt": "Synthetic question",
                                        "sha": "0" * 64, "csrf": "c" * 32})
        with patch.dict(os.environ, {"CLOUD_PRIVATE_LOOPBACK": "enabled"}), \
             patch.object(app, "READY", True), patch.object(app, "PASSWORD", self.password):
            plain = self.request("GET", "/private-review/" + ref, auth=self.auth)
            tracked = self.request("GET", "/private-review/" + ref + "?utm_source=chatgpt.com", auth=self.auth)
            unknown = self.request("GET", "/private-review/nosuchref?utm_source=chatgpt.com", auth=self.auth)
        self.assertEqual(plain[0], 200)
        self.assertIn("Synthetic question", plain[1])
        self.assertEqual(tracked, plain)
        # An unknown ref is an expired approval, not a missing route.
        self.assertEqual(unknown[0], 400)

    def test_multipart_upload(self):
        from cloud_tools import extract_upload, SAMPLE, analyze_csv
        boundary = "test-boundary"
        raw = (b'--test-boundary\r\nContent-Disposition: form-data; name="token"\r\n\r\nabc\r\n'
               b'--test-boundary\r\nContent-Disposition: form-data; name="synthetic"\r\n\r\nyes\r\n'
               b'--test-boundary\r\nContent-Disposition: form-data; name="file"; filename="synthetic.csv"\r\nContent-Type: text/csv\r\n\r\n'
               + SAMPLE + b'\r\n--test-boundary--\r\n')
        token, file = extract_upload("multipart/form-data; boundary=" + boundary, raw)
        self.assertEqual(token, "abc")
        self.assertEqual(analyze_csv(file)["rejection_rate_pct"], "5.00")

class V7DeploymentGate(unittest.TestCase):
    """Run the complete V7 suite in the existing Render build command."""

    def test_v7_suite_without_production_credentials(self):
        # Explicit module names fail if any required test module is missing.
        # Pass only runtime settings, never provider or tunnel credentials.
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TMP", "TEMP",
                   "LANG", "LC_ALL", "LD_LIBRARY_PATH"}
        env = {key: value for key, value in os.environ.items() if key in allowed}
        modules = [
            "test_v7_file_engine", "test_v7_local", "test_v7_mcp_adapter",
            "test_v7_media", "test_v7_public_staging", "test_v7_release",
            "test_v7_transfer", "test_v7_verification", "test_v7_hardening",
            "test_v7_local_claude", "test_v7_local_files", "test_v7_installer", "test_v8_core",
        ]
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", *modules],
            cwd=Path(__file__).resolve().parent, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=180, check=False,
        )
        print(result.stdout, flush=True)
        self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()


