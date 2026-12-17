import base64
import hashlib
import json
import re
import threading
import time
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
from urllib.parse import urlencode

import v7_local
import v7_local_claude as lc


def http(port, method, path, body=None, headers=None):
    c = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        return r.status, r.read().decode()
    finally:
        c.close()


class LocalClaudeTests(unittest.TestCase):
    def setUp(self):
        self.mcp = v7_local.make_server(0)
        threading.Thread(target=self.mcp.serve_forever, daemon=True).start()
        self.approval = None
        self.sent = []
        self.refs = []

    def tearDown(self):
        # Free the shared staging quota; other test modules expect it empty.
        for ref in self.refs:
            self.call("v7_release_transfer", transfer_ref=ref)
        self.mcp.shutdown(); self.mcp.server_close()
        if self.approval:
            self.approval.shutdown(); self.approval.server_close()
        v7_local.LOCAL_CLAUDE["enabled"] = False
        lc.STATE.clear()

    def call(self, name, **args):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        status, text = http(self.mcp.server_port, "POST", "/mcp", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        r = json.loads(text)["result"]
        return r["isError"], json.loads(r["content"][0]["text"])

    def names(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        return {t["name"] for t in json.loads(http(self.mcp.server_port, "POST", "/mcp", body, {"Content-Type": "application/json"})[1])["result"]["tools"]}

    def staged(self, raw=b"amount,vat\n100,15\n200,30\n300,45\n"):
        sha = hashlib.sha256(raw).hexdigest()
        _, v = self.call("v7_upload_start", size=len(raw), sha256=sha, synthetic=True)
        ref = v["transfer_ref"]
        self.refs.append(ref)
        self.call("v7_upload_chunk", transfer_ref=ref, offset=0, data_base64=base64.b64encode(raw).decode(), sha256=sha)
        self.assertTrue(self.call("v7_verify_transfer", transfer_ref=ref)[1]["verified"])
        return ref

    def fake(self, reply):
        def run(prompt):
            self.sent.append(prompt)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return patch.dict(lc.RUNNER, {"run": run})

    def wait(self, review, sha, totals=None):
        for _ in range(50):
            bad, v = self.call("v7_local_claude_result", review_ref=review, preview_sha256=sha, chatgpt=totals or {"amount": "600", "vat": "90"})
            if v.get("status") not in {"pending", "running"}:
                return bad, v
            time.sleep(0.05)
        self.fail("review did not finish")

    def test_off_by_default(self):
        self.assertNotIn("v7_local_claude_prepare", self.names())
        self.assertTrue(self.call("v7_local_claude_prepare", transfer_ref="x")[0])
        self.assertFalse(self.call("v7_status")[1]["live_provider_enabled"])

    def test_approved_review_end_to_end(self):
        self.approval = v7_local.enable_local_claude(0)
        port = self.approval.server_port
        self.assertTrue({"v7_local_claude_prepare", "v7_local_claude_result"} <= self.names())
        self.assertTrue(self.call("v7_status")[1]["live_provider_enabled"])
        ref = self.staged()
        with self.fake('Here you go.\n{"amount": "600", "vat": "90"}'):
            bad, p = self.call("v7_local_claude_prepare", transfer_ref=ref)
            self.assertFalse(bad, p)
            self.assertFalse(p["external_sent"])
            self.assertTrue(p["approval_url"].startswith(f"http://127.0.0.1:{port}/review/"))
            self.assertIn("300,45", p["claude_preview"])
            path = "/review/" + p["review_ref"]
            # Nothing runs before approval.
            self.assertEqual(self.call("v7_local_claude_result", review_ref=p["review_ref"], preview_sha256=p["preview_sha256"],
                                       chatgpt={"amount": "600", "vat": "90"})[1]["status"], "pending")
            self.assertEqual(self.sent, [])
            # Loopback only, no cross-site posts, no reuse, correct CSRF and hash.
            self.assertEqual(http(port, "GET", path, headers={"Host": "evil.example"})[0], 403)
            status, page = http(port, "GET", path)
            self.assertEqual(status, 200)
            csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
            form = {"Content-Type": "application/x-www-form-urlencoded"}
            good = urlencode({"csrf": csrf, "sha": p["preview_sha256"]})
            self.assertEqual(http(port, "POST", path, good, {**form, "Origin": "https://evil.example"})[0], 403)
            self.assertEqual(http(port, "POST", path, urlencode({"csrf": "wrong", "sha": p["preview_sha256"]}), form)[0], 400)
            self.assertEqual(http(port, "POST", path, good, form)[0], 200)
            self.assertEqual(http(port, "POST", path, good, form)[0], 400)
            bad, r = self.wait(p["review_ref"], p["preview_sha256"])
        self.assertFalse(bad, r)
        self.assertEqual(self.sent, [p["claude_preview"]])
        self.assertTrue(r["passed"])
        self.assertEqual(r["model_result_provenance"]["claude"], "claude_code_local_owner_approved")
        self.assertTrue(self.call("v7_local_claude_result", review_ref=p["review_ref"], preview_sha256="0" * 64,
                                  chatgpt={"amount": "600", "vat": "90"})[0])

    def test_mismatch_and_errors(self):
        self.approval = v7_local.enable_local_claude(0)
        ref = self.staged()
        for reply, check in [('{"amount": "601", "vat": "90"}', lambda r: not r["passed"]),
                             ("I cannot tell.", lambda r: r["status"] == "error"),
                             (ValueError("Sign in to Claude Code with claude auth login"), lambda r: "Sign in" in r["error"])]:
            with self.fake(reply):
                p = self.call("v7_local_claude_prepare", transfer_ref=ref)[1]
                lc.approve(p["review_ref"], lc.STATE[p["review_ref"]]["csrf"], p["preview_sha256"])
                bad, r = self.wait(p["review_ref"], p["preview_sha256"])
                self.assertFalse(bad, r)
                self.assertTrue(check(r), r)

    def test_large_csv_refused(self):
        self.approval = v7_local.enable_local_claude(0)
        raw = b"amount,vat\n" + b"100,15\n" * 3000
        self.assertTrue(self.call("v7_local_claude_prepare", transfer_ref=self.staged(raw))[0])

    def test_cli_call_is_locked_down(self):
        calls = []

        class Done:
            def __init__(self, out, code=0):
                self.stdout, self.returncode = out, code

        def fake_run(cmd, **kw):
            calls.append((cmd, kw))
            if cmd[1:3] == ["auth", "status"]:
                return Done(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}).encode())
            return Done(json.dumps({"result": '{"amount": "1", "vat": "2"}', "is_error": False}).encode())

        env = {"ANTHROPIC_API_KEY": "x", "CONTROL_PLANE_API_KEY": "x", "CLOUD_CLAUDE_LIVE": "approved", "CLAUDECODE": "1", "PATH": "p"}
        with patch.object(lc.subprocess, "run", fake_run), patch.object(lc.Path, "is_file", return_value=True), patch.dict("os.environ", env):
            self.assertEqual(lc.run_claude("hello"), '{"amount": "1", "vat": "2"}')
        cmd, kw = calls[1]
        self.assertEqual(cmd[1:], lc.FLAGS)
        self.assertIn("--safe-mode", cmd); self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(kw["input"], b"hello")
        for key in ("ANTHROPIC_API_KEY", "CONTROL_PLANE_API_KEY", "CLOUD_CLAUDE_LIVE", "CLAUDECODE"):
            self.assertNotIn(key, kw["env"])
        self.assertIn("ask-claude-v7-review-", kw["cwd"])

        def signed_out(cmd, **kw):
            return Done(json.dumps({"loggedIn": False, "authMethod": "none"}).encode())
        with patch.object(lc.subprocess, "run", signed_out), patch.object(lc.Path, "is_file", return_value=True):
            with self.assertRaisesRegex(ValueError, "claude auth login"):
                lc.run_claude("hello")

    def test_parse_totals(self):
        self.assertEqual(lc.parse_totals('x {"amount": "600.00", "vat": "90"}'), {"amount": "600.00", "vat": "90"})
        for reply in ("no json", '{"amount": 600, "vat": 90}', '{"amount": "1e9", "vat": "1"}'):
            with self.assertRaises(ValueError):
                lc.parse_totals(reply)


if __name__ == "__main__":
    unittest.main()
