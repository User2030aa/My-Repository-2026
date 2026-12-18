"""Loopback MCP tests: discovery, host policy, staging, readers and the V8 contract.

Synthetic bytes only. urlopen is patched so a stray network call fails the test.

Supersedes the single end-to-end staging test the cloud repository carried: every
assertion it made is kept here, split into named tests.
"""
import base64
import hashlib
import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
import v7_local


def has(module):
    import importlib.util
    return importlib.util.find_spec(module) is not None


class ServerTestCase(unittest.TestCase):
    """One loopback server per test, on a port the operating system picks."""

    def setUp(self):
        self.server = v7_local.make_server(0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.staged = []
        self.addCleanup(self.release)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def release(self):
        while self.staged:
            try:
                self.value("v7_release_transfer", transfer_ref=self.staged.pop())
            except Exception:
                pass

    def request(self, method, path, body=None, headers=None):
        c = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            c.request(method, path, body, headers or {})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def call(self, method, params=None):
        status, body = self.request("POST", "/mcp", json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        return json.loads(body)["result"]

    def tool(self, name, **args):
        return self.call("tools/call", {"name": name, "arguments": args})

    def value(self, name, **args):
        r = self.tool(name, **args)
        self.assertFalse(r["isError"], r)
        return json.loads(r["content"][0]["text"])

    def stage(self, raw):
        sha = hashlib.sha256(raw).hexdigest()
        ref = self.value("v7_upload_start", size=len(raw), sha256=sha, synthetic=True)["transfer_ref"]
        self.staged.append(ref)
        self.value("v7_upload_chunk", transfer_ref=ref, offset=0,
                   data_base64=base64.b64encode(raw).decode(), sha256=sha)
        self.assertTrue(self.value("v7_verify_transfer", transfer_ref=ref)["verified"])
        return ref


class TransportTests(ServerTestCase):
    def test_only_loopback_hosts_and_the_mcp_verb(self):
        with patch("urllib.request.urlopen") as network:
            self.assertEqual(self.request("GET", "/healthz")[0], 200)
            self.assertEqual(self.request("GET", "/mcp")[0], 405)
            self.assertEqual(self.request("GET", "/healthz", headers={"Host": "untrusted.example"})[0], 403)
            self.assertEqual(self.request("POST", "/mcp", "{}", {
                "Origin": "https://untrusted.example", "Content-Type": "application/json"})[0], 403)
            network.assert_not_called()

    def test_a_refused_post_answers_instead_of_dropping_the_connection(self):
        # The handler must read a refused request's body before it answers.
        # Closing a socket that still holds unread bytes makes Windows reset
        # the connection, which showed up as roughly one dropped reply in four.
        # The drop is timing-dependent: without the drain, measured runs on
        # Windows 11 dropped between 1 and 9 of every 60 refusals, so this
        # catches a regression over repeated runs rather than on every run.
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                           "params": {"pad": "x" * 20000}})
        cases = (
            (403, "/mcp", {"Origin": "https://untrusted.example", "Content-Type": "application/json"}),
            (404, "/not-mcp", {"Content-Type": "application/json"}),
            (415, "/mcp", {"Content-Type": "text/plain"}),
        )
        for expected, path, headers in cases:
            with self.subTest(status=expected):
                for _ in range(40):
                    self.assertEqual(self.request("POST", path, body, headers)[0], expected)

    def test_health_names_the_release_and_contract(self):
        body = json.loads(self.request("GET", "/healthz")[1])
        self.assertEqual(body["version"], v7_local.VERSION)
        self.assertEqual(body["status"], "ready")
        self.assertIn("contract", body)


class DiscoveryTests(ServerTestCase):
    def test_the_catalogue_keeps_v7_adds_v8_and_offers_no_provider_tool(self):
        with patch("urllib.request.urlopen") as network:
            self.assertEqual(self.call("initialize")["serverInfo"]["version"], v7_local.VERSION)
            names = {x["name"] for x in self.call("tools/list")["tools"]}
            # The owner-approved V7 names stay, so cached connectors keep working.
            self.assertLessEqual({"v7_status", "v7_upload_start", "v7_analyze_file",
                                  "v7_file_capabilities", "v7_download_chunk"}, names)
            self.assertLessEqual({"v8_status", "v8_diagnostics", "v8_prepare_review",
                                 "v8_review_result", "v8_download_chunk"}, names)
            # No raw provider dispatch, and no cloud review tool.
            self.assertNotIn("ask_claude", names)
            self.assertNotIn("v7_prepare_review", names)
            self.assertTrue(self.tool("ask_claude", prompt="test")["isError"])
            # Local Claude reviews are off unless the owner starts them.
            self.assertFalse(any(n.startswith("v7_local_claude") for n in names))
            self.assertFalse(self.value("v7_status")["live_provider_enabled"])
            self.assertTrue(self.value("v7_self_test")["passed"])
            network.assert_not_called()

    def test_v8_status_and_diagnostics_carry_no_content(self):
        status = self.value("v8_status")
        self.assertEqual(status["release"], v7_local.VERSION)
        self.assertEqual(status["runtime"], "local")
        self.assertTrue(status["approval_required"])
        self.assertFalse(status["provider_automatic_retry"])
        self.assertFalse(status["provider_verified_by_status_probe"])
        self.assertEqual(status["external_calls"], 0)
        diagnostics = self.value("v8_diagnostics")
        self.assertEqual(diagnostics["contract"], status["contract"])
        self.assertEqual(diagnostics["external_calls"], 0)
        # Outcomes are counters only: every value is a plain count, never text.
        for name, count in diagnostics["tool_outcomes"].items():
            self.assertIsInstance(count, int, name)
        self.assertLessEqual(set(diagnostics), {"contract", "runtime_instance", "uptime_seconds",
                                                "tool_outcomes", "telemetry_scope",
                                                "provider_automatic_retry", "external_calls"})

    def test_a_v8_review_needs_local_claude(self):
        ref = self.stage(b"amount,vat\n1.00,0.15\n2.00,0.30\n3.00,0.45\n4.00,0.60\n")
        self.assertTrue(self.tool("v8_prepare_review", transfer_ref=ref,
                                  chatgpt={"amount": "10.00", "vat": "1.50"},
                                  request_id="disabled-runtime")["isError"])


class StagingTests(ServerTestCase):
    RAW = b"amount,vat\n100,15\n200,30\n"

    def test_scope_must_be_declared_synthetic(self):
        sha = hashlib.sha256(self.RAW).hexdigest()
        self.assertTrue(self.tool("v7_upload_start", size=len(self.RAW), sha256=sha, synthetic=False)["isError"])

    def test_chunks_resume_and_replay_without_duplicating(self):
        sha = hashlib.sha256(self.RAW).hexdigest()
        ref = self.value("v7_upload_start", size=len(self.RAW), sha256=sha, synthetic=True)["transfer_ref"]
        self.staged.append(ref)
        for offset, data in [(0, self.RAW[:10]), (10, self.RAW[10:])]:
            args = dict(transfer_ref=ref, offset=offset,
                        data_base64=base64.b64encode(data).decode(),
                        sha256=hashlib.sha256(data).hexdigest())
            self.assertFalse(self.value("v7_upload_chunk", **args)["replayed"])
            self.assertTrue(self.value("v7_upload_chunk", **args)["replayed"])
        self.assertEqual(self.value("v7_resume_transfer", transfer_ref=ref)["remaining_bytes"], 0)
        self.assertTrue(self.value("v7_verify_transfer", transfer_ref=ref)["verified"])
        self.assertEqual(self.value("v7_csv_reference", transfer_ref=ref)["totals"],
                         {"amount": "300", "vat": "45"})

    def test_a_staged_file_comes_back_chunk_by_chunk(self):
        ref = self.stage(self.RAW)
        chunk = self.value("v7_download_chunk", transfer_ref=ref, offset=0, length=len(self.RAW))
        piece = base64.b64decode(chunk["data_base64"])
        self.assertEqual(piece, self.RAW)
        self.assertEqual(chunk["chunk_sha256"], hashlib.sha256(piece).hexdigest())
        self.assertEqual(chunk["file_sha256"], hashlib.sha256(self.RAW).hexdigest())
        self.assertTrue(chunk["complete"])


class ReaderTests(ServerTestCase):
    RAW = b"amount,vat\n100,15\n200,30\n"

    def test_the_windows_routing_policy_holds_on_any_host(self):
        # Patching the platform exercises the Windows routing rules on a Linux runner;
        # on a Windows runner parent and worker are genuinely Windows.
        ref = self.stage(self.RAW)
        with patch.object(v7_local.v7.sys, "platform", "win32"), \
                patch.dict("os.environ", {"CLOUD_MEDIA_PREVIEW": "approved"}):
            caps = self.value("v7_file_capabilities")
            self.assertEqual(caps["worker_mode"], "windows_local_documents")
            self.assertLessEqual({"docx", "xlsx", "pptx", "odt", "json", "zip"}, set(caps["native_formats"]))
            # The cloud opt-in must not switch on the local offline readers.
            self.assertFalse(caps["media_readiness"]["media_enabled"])
            self.assertEqual(self.value("v7_analyze_file", transfer_ref=ref, format="csv")["analysis_kind"],
                             "streaming_summary")
            # The bytes are CSV text, so the zip-based reader must refuse them. This
            # holds with or without the optional readers: xlsx needs only zipfile.
            self.assertTrue(self.tool("v7_analyze_file", transfer_ref=ref, format="xlsx")["isError"])

    def test_capabilities_follow_the_installed_readers(self):
        caps = self.value("v7_file_capabilities")
        self.assertEqual(caps["worker_mode"], "windows_local_documents")
        formats = set(caps["native_formats"])
        self.assertLessEqual({"json", "xml", "docx", "xlsx", "pptx", "zip"}, formats)
        self.assertEqual("pdf" in formats, has("pypdf"))
        self.assertEqual({"png", "jpg"} <= formats, has("PIL"))
        self.assertLessEqual({"csv", "tsv", "txt", "md"}, set(caps["streaming_formats"]))
        self.assertTrue(formats.isdisjoint({"csv", "tsv", "txt", "md"}))

    def test_tables_go_to_the_streaming_worker(self):
        with patch("urllib.request.urlopen") as network:
            ref = self.stage(self.RAW)
            result = self.value("v7_analyze_file", transfer_ref=ref, format="csv")
            self.assertEqual(result["analysis_kind"], "streaming_summary")
            self.assertEqual(result["analysis"]["numeric_columns"][0]["sum"], "300")
            self.assertEqual(result["sha256"], hashlib.sha256(self.RAW).hexdigest())
            self.assertEqual(result["external_calls"], 0)
            self.assertEqual(result["facts"]["sum_amount"], "300")
            # Source text is read as text, never run.
            self.assertEqual(self.value("v7_analyze_file", transfer_ref=ref, format="py")["parser_format"], "txt")
            network.assert_not_called()

    def test_documents_go_to_a_local_reader(self):
        ref = self.stage(json.dumps({"rows": [1, 2, 3]}).encode())
        result = self.value("v7_analyze_file", transfer_ref=ref, format="json")
        self.assertEqual(result["analysis_kind"], "local_reader")
        self.assertEqual(result["external_calls"], 0)

    def test_an_unverified_or_unknown_transfer_is_refused(self):
        self.assertTrue(self.tool("v7_analyze_file", transfer_ref="no-such-ref", format="json")["isError"])
        sha = hashlib.sha256(self.RAW).hexdigest()
        ref = self.value("v7_upload_start", size=len(self.RAW), sha256=sha, synthetic=True)["transfer_ref"]
        self.staged.append(ref)
        self.assertTrue(self.tool("v7_analyze_file", transfer_ref=ref, format="json")["isError"])


if __name__ == "__main__":
    unittest.main()
