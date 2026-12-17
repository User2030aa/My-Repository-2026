import base64
import hashlib
import importlib.util
import io
import json
import threading
import unittest
import wave
import zipfile
from unittest.mock import patch

import v7_local
import v7_local_claude as lc
import v7_local_files as lf
import v7_mcp_adapter as v7
from test_v7_local_claude import http


def zfile(parts):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return b.getvalue()


XLSX = zfile({"xl/workbook.xml": "<workbook/>", "xl/worksheets/sheet1.xml":
              '<worksheet><sheetData><row><c r="A1" t="inlineStr"><is><t>item</t></is></c><c r="B1" t="inlineStr"><is><t>net</t></is></c></row>'
              '<row><c r="A2" t="inlineStr"><is><t>a</t></is></c><c r="B2"><v>10.5</v></c></row>'
              '<row><c r="A3" t="inlineStr"><is><t>b</t></is></c><c r="B3"><f>2+2</f><v>4</v></c></row></sheetData></worksheet>'})
DOCX = zfile({"word/document.xml": "<document><body><p><r><t>Synthetic report</t></r></p><p><r><t>Second line here</t></r></p></body></document>"})
PPTX = zfile({"ppt/presentation.xml": "<presentation/>", "ppt/slides/slide1.xml": "<slide><p><r><t>Deck title</t></r></p></slide>",
              "ppt/slides/slide2.xml": "<slide><p><r><t>Second slide</t></r></p></slide>"})


def wav():
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        w.writeframes(b"\0\0" * 4000)
    return b.getvalue()


class LocalFilesTests(unittest.TestCase):
    def setUp(self):
        self.refs = []

    def tearDown(self):
        for ref in self.refs:
            try:
                v7.v7_release_transfer(ref)
            except ValueError:
                pass
        lc.STATE.clear()

    def stage(self, raw):
        ref = lf.stage_bytes(raw)["transfer_ref"]
        self.refs.append(ref)
        return ref

    def read(self, raw, ext):
        return lf.local_analyze(self.stage(raw), ext)

    def test_office_documents(self):
        x = self.read(XLSX, "xlsx")
        self.assertEqual(x["analysis_kind"], "local_reader")
        self.assertEqual(x["facts"]["sheet1_sum_net"], "14.5")
        self.assertEqual(x["analysis"]["sheets"][0]["formulas_not_executed"], 1)
        self.assertEqual(x["analysis"]["sheets"][0]["preview_rows"][1], ["a", "10.5"])
        self.assertEqual(self.read(XLSX, "xlsm")["facts"]["sheet1_rows"], "3")
        self.assertEqual(self.read(DOCX, "docx")["facts"]["paragraphs"], "2")
        self.assertEqual(self.read(PPTX, "pptx")["facts"]["slides"], "2")

    def test_wav_json_zip_and_generic(self):
        self.assertEqual(self.read(wav(), "wav")["facts"]["duration_seconds"], "0.5")
        self.assertEqual(self.read(b'{"a":[1,{"b":2}]}', "json")["facts"]["depth"], "3")
        z = self.read(zfile({"a.txt": "hello", "d/b.csv": "x\n1\n", "../evil": "x"}), "zip")
        self.assertEqual(z["facts"]["entries"], "3")
        self.assertFalse(z["analysis"]["extracted"])
        self.assertTrue(any(e["unsafe_path"] for e in z["analysis"]["first_entries"]))
        g = self.read(b"MZ" + bytes(range(256)) * 4, "exe")
        self.assertEqual(g["analysis_kind"], "generic_profile")
        self.assertEqual(g["analysis"]["detected_type"], "windows executable")
        self.assertFalse(g["analysis"]["parsed"])

    def test_text_keeps_streaming_reader(self):
        r = self.read(b"item,net\nA,1.5\nB,2\n", "csv")
        # Linux reads a small CSV as a bounded preview; Windows always streams it.
        self.assertIn(r["analysis_kind"], {"streaming_summary", "bounded_preview"})
        self.assertEqual(r["facts"]["sum_net"], "3.5")
        _, prep = None, lc.v7_local_claude_file(self.refs[-1], "csv")
        self.assertIn("File text:\nitem,net\nA,1.5", prep["claude_preview"])

    def test_bad_input_is_refused(self):
        with self.assertRaises(ValueError):
            self.read(b"not a zip", "docx")
        with self.assertRaises(ValueError):
            lf.local_analyze(self.stage(b"x"), "../x")
        with self.assertRaises(ValueError):
            lf.local_analyze("missing-ref", "txt")

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed")
    def test_image(self):
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (6, 4), (1, 2, 3)).save(b, "PNG")
        self.assertEqual(self.read(b.getvalue(), "png")["facts"]["width"], "6")

    @unittest.skipUnless(lf.ffprobe_path(), "ffprobe not installed")
    def test_media_probe(self):
        import os, subprocess, tempfile
        ffmpeg = str(lf.Path(lf.ffprobe_path()).with_name("ffmpeg" + (".exe" if os.name == "nt" else "")))
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "t.mp4")
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=32x24:rate=5:duration=1",
                            "-pix_fmt", "yuv420p", out], check=True, timeout=60)
            raw = lf.Path(out).read_bytes()
        facts = self.read(raw, "mp4")["facts"]
        self.assertEqual(facts["video_streams"], "1")
        self.assertEqual(facts["stream0_width"], "32")
        with self.assertRaises(ValueError):
            self.read(b"not media at all", "mp4")

    def test_download_round_trip(self):
        raw = bytes(range(256)) * 600  # spans three chunks
        ref = self.stage(raw)
        got, offset = b"", 0
        while True:
            c = lf.v7_download_chunk(ref, offset)
            data = base64.b64decode(c["data_base64"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), c["chunk_sha256"])
            got += data
            offset += len(data)
            if c["complete"]:
                break
        self.assertEqual(got, raw)
        with self.assertRaises(ValueError):
            lf.v7_download_chunk(ref, 0, v7.CHUNK + 1)

    def test_capabilities(self):
        with patch.object(lf.shutil, "which", side_effect=AttributeError("broken lookup")):
            self.assertIsNone(lf.ffprobe_path())
        caps = lf.capabilities()
        self.assertEqual(caps["worker_mode"], "windows_local_documents")
        for ext in ("docx", "xlsx", "pptx", "odt", "zip", "json", "wav"):
            self.assertIn(ext, caps["native_formats"])
        self.assertEqual(caps["external_provider_calls"], 0)


class LocalClaudeFileTests(unittest.TestCase):
    def setUp(self):
        self.mcp = v7_local.make_server(0)
        threading.Thread(target=self.mcp.serve_forever, daemon=True).start()
        self.approval = v7_local.enable_local_claude(0)
        self.sent = []
        self.refs = []

    def tearDown(self):
        for ref in self.refs:
            try:
                v7.v7_release_transfer(ref)
            except ValueError:
                pass
        self.mcp.shutdown(); self.mcp.server_close()
        self.approval.shutdown(); self.approval.server_close()
        v7_local.LOCAL_CLAUDE["enabled"] = False
        lc.STATE.clear()

    def call(self, name, **args):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        r = json.loads(http(self.mcp.server_port, "POST", "/mcp", body, {"Content-Type": "application/json"})[1])["result"]
        return r["isError"], json.loads(r["content"][0]["text"])

    def approve_and_wait(self, prep, reply):
        def fake(prompt):
            self.sent.append(prompt)
            return reply
        with patch.dict(lc.RUNNER, run=fake):
            task = lc.STATE[prep["review_ref"]]
            lc.approve(prep["review_ref"], task["csrf"], task["sha"])
            for _ in range(100):
                if lc.STATE[prep["review_ref"]]["status"] != "running":
                    break
                threading.Event().wait(0.02)

    def test_file_review_with_exchange_and_report(self):
        ref = lf.stage_bytes(XLSX)["transfer_ref"]
        self.refs.append(ref)
        bad, prep = self.call("v7_local_claude_file", transfer_ref=ref, format="xlsx", question="Check the totals.",
                              chatgpt_analysis="Two items; net total 14.5.")
        self.assertFalse(bad, prep)
        self.assertIn("ChatGPT analysis", prep["claude_preview"])
        self.assertIn('"sheet1_sum_net"', prep["claude_preview"])
        self.assertEqual(self.sent, [])
        facts = {k: v for k, v in lc.STATE[prep["review_ref"]]["reference"].items()}
        reply = ("The workbook has one sheet with two items.\n"
                 + json.dumps({"facts": facts, "agree": ["Net total is 14.5"], "disagree": []}))
        self.approve_and_wait(prep, reply)
        self.assertEqual(len(self.sent), 1)
        bad, out = self.call("v7_local_claude_result", review_ref=prep["review_ref"], preview_sha256=prep["preview_sha256"],
                             chatgpt={"sheet1_sum_net": "14.5"})
        self.assertFalse(bad, out)
        self.assertTrue(out["passed"])
        self.assertEqual(out["agree"], ["Net total is 14.5"])
        self.assertIn("one sheet", out["analysis"])
        report = out["report"]
        self.refs.append(report["transfer_ref"])
        bad, chunk = self.call("v7_download_chunk", transfer_ref=report["transfer_ref"])
        self.assertFalse(bad, chunk)
        text = base64.b64decode(chunk["data_base64"]).decode()
        self.assertIn("# Claude analysis of a synthetic xlsx file", text)
        self.assertIn("| sheet1_sum_net | 14.5 | 14.5 |", text)

    def test_wrong_claude_facts_fail(self):
        ref = lf.stage_bytes(DOCX)["transfer_ref"]
        self.refs.append(ref)
        _, prep = self.call("v7_local_claude_file", transfer_ref=ref, format="docx")
        facts = dict(lc.STATE[prep["review_ref"]]["reference"], paragraphs="9")
        self.approve_and_wait(prep, "Short text.\n" + json.dumps({"facts": facts}))
        _, out = self.call("v7_local_claude_result", review_ref=prep["review_ref"], preview_sha256=prep["preview_sha256"])
        self.assertFalse(out["passed"])
        self.assertEqual(out["rows"]["paragraphs"]["status"], "mismatch")
        self.refs.append(out["report"]["transfer_ref"])

    def test_reply_without_facts_is_an_error(self):
        ref = lf.stage_bytes(DOCX)["transfer_ref"]
        self.refs.append(ref)
        _, prep = self.call("v7_local_claude_file", transfer_ref=ref, format="docx")
        self.approve_and_wait(prep, "No JSON here.")
        _, out = self.call("v7_local_claude_result", review_ref=prep["review_ref"], preview_sha256=prep["preview_sha256"])
        self.assertEqual(out["status"], "error")

    def test_parse_file_reply(self):
        r = lc.parse_file_reply('Text {"x": 1}\n{"facts": {"a": "1.5"}, "agree": ["ok"]}', ["a"])
        self.assertEqual(r["facts"], {"a": "1.5"})
        self.assertEqual(r["analysis"], 'Text {"x": 1}')
        self.assertEqual(lc.parse_file_reply('Hi {"facts": {}}', [])["facts"], {})
        with self.assertRaises(ValueError):
            lc.parse_file_reply('{"facts": {"a": "x"}}', ["a"])

    def test_tools_listed(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in json.loads(http(self.mcp.server_port, "POST", "/mcp", body, {"Content-Type": "application/json"})[1])["result"]["tools"]}
        self.assertTrue({"v7_local_claude_file", "v7_download_chunk", "v7_analyze_file"} <= names)


if __name__ == "__main__":
    unittest.main()
