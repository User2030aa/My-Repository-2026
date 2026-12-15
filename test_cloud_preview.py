import base64
import os
import unittest
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlencode
import re
import cloud_preview as app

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
        with patch.object(app, "READY", True), patch.object(app, "PASSWORD", self.password), patch.object(app, "LAST_CALL", -1000), patch.object(app, "answer", return_value="mocked") as mock:
            self.assertEqual(self.request("GET", "/")[0], 401)
            status, page = self.request("GET", "/", auth=self.auth)
            self.assertEqual(status, 200)
            mock.assert_not_called()
            token = re.search(r'name="token" value="([^"]+)"', page).group(1)
            payload = urlencode({"token": token, "approve": "yes"})
            self.assertEqual(self.request("POST", "/confirm", payload, self.auth)[0], 200)
            self.assertEqual(self.request("POST", "/confirm", payload, self.auth)[0], 403)
            mock.assert_called_once_with()

if __name__ == "__main__":
    unittest.main()
