"""V8 parity/chaos release gates. Synthetic data and simulated provider only."""
import base64
import hashlib
import io
import json
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch
from http.client import HTTPConnection
from decimal import Decimal
import os
import v8_core as core
import v7_file_engine as engine
import v7_mcp_adapter as v7
import v7_local as local
import v7_local_claude as lc
import cloud_private as cloud

RAW=b"amount,vat\n100,15\n200,30\n300,45\n400,60\n"
TOTALS={"amount":"1000","vat":"150"}

def rpc(app,name,**args):
    r=app.rpc({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}})
    assert r["id"]==1
    result=r["result"]
    return result["isError"],json.loads(result["content"][0]["text"])

class V8Tests(unittest.TestCase):
    def setUp(self):
        self.patch=patch.dict("os.environ",{"CLOUD_V7_EXCHANGE":"approved","CLOUD_MEDIA_PREVIEW":"disabled"})
        self.patch.start();self.addCleanup(self.patch.stop)
        self.ref=v7.stage_synthetic_bytes(RAW)["transfer_ref"]
        self.refs=[self.ref]
        local.V8_MANAGER.jobs.clear();cloud.V8_MANAGER.jobs.clear()
    def tearDown(self):
        for ref in set(self.refs):
            try:v7.v7_release_transfer(ref)
            except ValueError:pass
        local.V8_MANAGER.jobs.clear();cloud.V8_MANAGER.jobs.clear()
    def get(self,app,name,**args):
        bad,r=rpc(app,name,**args);self.assertFalse(bad,r);return r
    def error(self,app,name,**args):
        bad,r=rpc(app,name,**args);self.assertTrue(bad,r);return r["error_code"]
    def prepare(self,app,key,totals=TOTALS):
        return self.get(app,"v8_prepare_review",transfer_ref=self.ref,chatgpt=totals,request_id=key)
    def result(self,app,p):
        r=self.get(app,"v8_review_result",request_id=p["request_id"],review_ref=p["review_ref"],preview_sha256=p["preview_sha256"])
        if r.get("report"):self.refs.append(r["report"]["transfer_ref"])
        return r
    def check_report(self,app,r):
        report=r["report"]
        d=self.get(app,"v8_download_chunk",transfer_ref=report["transfer_ref"])
        raw=base64.b64decode(d["data_base64"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(),report["sha256"])
        self.assertEqual(d["file_sha256"],report["sha256"])
        self.assertTrue(d["complete"])
        self.assertEqual(json.loads(raw)["verification"],r["verification"])
    def test_common_tools_same_schemas_and_contract(self):
        self.assertEqual(local.V8_TOOLS,cloud.V8_TOOLS)
        for app,kind in ((local,"local"),(cloud,"cloud")):
            status=self.get(app,"v8_status")
            self.assertEqual(status["contract"],core.CONTRACT)
            self.assertEqual(status["runtime"],kind)
            self.assertFalse(status["provider_automatic_retry"])
            self.assertTrue(status["approval_required"])
            self.assertEqual(self.get(app,"v8_diagnostics")["external_calls"],0)
    def test_exclusive_port_real_socket(self):
        with local.make_server(0) as listener:
            with self.assertRaises(OSError):local.make_server(listener.server_port)
            with self.assertRaises(OSError):lc.start_approval_server(listener.server_port)
    def test_invalid_tool_arguments_and_internal_error_sanitized(self):
        for app in (local,cloud):
            bad,r=rpc(app,"v8_status",unexpected="synthetic secret marker")
            self.assertTrue(bad);self.assertIn("request_id",r);self.assertNotIn("secret marker",json.dumps(r))
            with patch.dict(app.V8_CALLS,{"v8_diagnostics":lambda: (_ for _ in ()).throw(RuntimeError("secret marker"))}):
                bad,r=rpc(app,"v8_diagnostics")
                self.assertTrue(bad);self.assertEqual(r["error_code"],"INTERNAL_TOOL_ERROR")
                self.assertNotIn("secret marker",json.dumps(r))
    def test_cloud_blind_approved_once_report_and_replay(self):
        with patch.multiple(cloud,LIVE=True,KEY="test-only",MODEL="mock"),patch("urllib.request.urlopen") as send:
            p=self.prepare(cloud,"v8-cloud-001")
            replay=self.prepare(cloud,"v8-cloud-001")
            self.assertEqual(p["review_ref"],replay["review_ref"]);self.assertTrue(replay["replayed"])
            self.assertTrue(rpc(cloud,"v8_prepare_review",transfer_ref=self.ref,chatgpt={"amount":"999","vat":"150"},request_id="v8-cloud-001")[0])
            stored=cloud.STATE[p["review_ref"]]
            self.assertNotIn("1000",stored["prompt"]);self.assertNotIn("ChatGPT",stored["prompt"])
            self.assertFalse(self.result(cloud,p)["external_sent"]);send.assert_not_called()
            raw=json.dumps({"content":[{"type":"text","text":json.dumps(TOTALS)}]}).encode()
            send.return_value.__enter__.return_value.read.return_value=raw
            self.assertEqual(cloud.approve(p["review_ref"],stored["csrf"],stored["sha"])["status"],"completed")
            with self.assertRaises(ValueError):cloud.approve(p["review_ref"],stored["csrf"],stored["sha"])
            final=self.result(cloud,p)
            self.assertTrue(final["passed"]);self.assertTrue(final["all_three_checked"])
            self.check_report(cloud,final)
            self.assertEqual(self.result(cloud,p)["report"],final["report"])
            replay=self.prepare(cloud,"v8-cloud-001")
            self.assertEqual(replay["status"],"completed")
            self.assertIsNone(replay["approval_url"])
            self.assertTrue(replay["external_sent"])
            self.assertTrue(replay["provider_attempted"])
            send.assert_called_once()
    def test_local_blind_approved_once_and_disagreement(self):
        with patch.dict(local.LOCAL_CLAUDE,{"enabled":True}),patch.dict(lc.RUNNER,{"run":lambda prompt:json.dumps({"amount":"1000.01","vat":"150"})}),patch("urllib.request.urlopen") as send:
            p=self.prepare(local,"v8-local-001")
            stored=lc.STATE[p["review_ref"]];self.assertNotIn("1000",stored["prompt"]);self.assertNotIn("ChatGPT",stored["prompt"])
            self.assertFalse(self.result(local,p)["external_sent"])
            lc.approve(p["review_ref"],stored["csrf"],stored["sha"])
            for _ in range(100):
                final=self.result(local,p)
                if final["status"]=="completed":break
                time.sleep(.02)
            self.assertEqual(final["status"],"completed")
            self.assertFalse(final["passed"]);self.assertEqual(final["verification"]["rows"]["amount"]["claude_delta"],"0.01")
            self.check_report(local,final)
            self.assertTrue(final["provider_attempted"])
            replay=self.prepare(local,"v8-local-001")
            self.assertEqual(replay["status"],"completed")
            self.assertIsNone(replay["approval_url"])
            with self.assertRaises(ValueError):lc.approve(p["review_ref"],stored["csrf"],stored["sha"])
            send.assert_not_called()
    def test_provider_429_no_retry_and_no_false_delivery(self):
        with patch.multiple(cloud,LIVE=True,KEY="test-only",MODEL="mock"),patch("urllib.request.urlopen") as send:
            p=self.prepare(cloud,"v8-cloud-429");stored=cloud.STATE[p["review_ref"]]
            send.side_effect=urllib.error.HTTPError("https://example.invalid",429,"private message",{"Retry-After":"60"},io.BytesIO(b"secret marker"))
            failure=cloud.approve(p["review_ref"],stored["csrf"],stored["sha"])
            self.assertFalse(failure["retry"]);self.assertEqual(failure["error_code"],"PROVIDER_RATE_LIMIT")
            r=self.result(cloud,p);self.assertEqual(r["error_code"],"PROVIDER_RATE_LIMIT")
            self.assertIsNone(r["external_sent"]);self.assertTrue(r["provider_attempted"])
            self.assertEqual(r["retry_after_seconds"],60);self.assertNotIn("secret marker",json.dumps(r))
            self.result(cloud,p);send.assert_called_once()
            replay=self.prepare(cloud,"v8-cloud-429")
            self.assertEqual(replay["status"],"failed")
            self.assertIsNone(replay["approval_url"])
            self.assertIsNone(replay["external_sent"])
    def test_wrong_hash_expired_and_restart_never_dispatch(self):
        with patch.multiple(cloud,LIVE=True,KEY="test-only",MODEL="mock"),patch("urllib.request.urlopen") as send:
            p=self.prepare(cloud,"v8-cloud-expire")
            self.assertTrue(rpc(cloud,"v8_review_result",request_id=p["request_id"],review_ref=p["review_ref"],preview_sha256="0"*64)[0])
            cloud.V8_MANAGER.jobs[p["request_id"]]["expires"]=0
            self.assertTrue(rpc(cloud,"v8_review_result",request_id=p["request_id"],review_ref=p["review_ref"],preview_sha256=p["preview_sha256"])[0])
            send.assert_not_called()
    def test_provider_not_configured_fails_closed(self):
        with patch.dict(local.LOCAL_CLAUDE,{"enabled":False}),patch.object(cloud,"LIVE",False),patch("urllib.request.urlopen") as send:
            for app in (local,cloud):
                self.assertTrue(rpc(app,"v8_prepare_review",transfer_ref=self.ref,chatgpt=TOTALS,request_id="disabled-123")[0])
            send.assert_not_called()
    def test_cloud_tunnel_alive_but_unhealthy_recycles_child(self):
        import cloud_tunnel as tunnel
        from unittest.mock import MagicMock
        proc=MagicMock();proc.poll.return_value=None
        good=MagicMock();good.__enter__.return_value.status=200
        tunnel.STOP.clear()
        with patch.object(tunnel.subprocess,"Popen",return_value=proc),patch.object(tunnel.STOP,"wait",return_value=False),patch.object(tunnel,"_terminate") as terminate,patch("urllib.request.urlopen",side_effect=[good]+[urllib.error.URLError("test")] * tunnel.MAX_UNHEALTHY_AFTER_READY) as probe:
            tunnel._run_child("synthetic-tunnel","test-only","test-only")
            self.assertEqual(tunnel.status(),"unhealthy_restart_pending")
            self.assertIsNone(tunnel.PROC)
            self.assertEqual(probe.call_count,1+tunnel.MAX_UNHEALTHY_AFTER_READY)
            terminate.assert_called_once_with(proc)
    def test_tricky_column_names_never_overwrite_fact(self):
        from v7_local_files import facts
        out=facts({"analysis":{"numeric_columns":[{"column":1,"sum":"2"},{"column":2,"sum":"3"}],
                               "first_row":["A B","A_B"],"rows":2,"columns":2}})
        self.assertEqual(out["sum_A_B"],"2")
        self.assertEqual(out["sum_A_B__col2"],"3")
    def test_no_dispatch_for_notifications_and_malformed_protocol(self):
        for app in (local,cloud):
            self.assertIsNone(app.rpc({"jsonrpc":"2.0","method":"tools/call","params":{"name":"v8_prepare_review"}}))
            self.assertIn("error",app.rpc({"jsonrpc":"1.0","id":5,"method":"tools/list"}))
            self.assertTrue(rpc(app,["bad"])[0])
    def test_three_row_sample_prepares_and_two_is_the_floor(self):
        """RC.1 rejected every sample under four rows with a bare REQUEST_REJECTED."""
        for raw,totals in ((b"amount,vat\n100.01,15.00\n-99.99,-15.00\n4.45,0.67\n",{"amount":"4.47","vat":"0.67"}),
                           (b"amount,vat\n10.00,1.50\n-4.00,-0.60\n",{"amount":"6.00","vat":"0.90"})):
            ref=v7.stage_synthetic_bytes(raw)["transfer_ref"]
            self.refs.append(ref)
            source=v7.review_inputs(ref)
            self.assertEqual(len(source["groups"]),2)
            self.assertEqual(source["reference"],totals)
            self.assertEqual({k:str(sum(Decimal(g[k]) for g in source["groups"])) for k in totals},
                             {k:str(Decimal(v)) for k,v in totals.items()})
        one=v7.stage_synthetic_bytes(b"amount,vat\n1.00,0.15\n")["transfer_ref"]
        self.refs.append(one)
        with self.assertRaises(ValueError):
            v7.review_inputs(one)
        self.assertEqual(v7.safe_tool_error(ValueError("Minimum rows required: at least 2 numeric data rows"))["error_code"],
                         "MINIMUM_ROWS_REQUIRED")

    def test_multiline_quoted_csv_field_is_read_not_rejected(self):
        """RC.1 parsed each physical line on its own, so a quoted newline failed."""
        raw=('amount,vat,note\r\n'
             '100.00,15.00,"first line\r\nsecond line"\r\n'
             '50.00,7.50,"plain"\r\n').encode()
        out=engine.stream_summary(io.BytesIO(raw),"csv")
        self.assertEqual(out["analysis"]["rows"],3)
        self.assertEqual(out["analysis"]["columns"],3)
        sums={c["column"]:c["sum"] for c in out["analysis"]["numeric_columns"]}
        self.assertEqual(sums[1],"150.00")
        self.assertEqual(sums[2],"22.50")
        self.assertEqual(out["sha256"],hashlib.sha256(raw).hexdigest())
        # An unterminated quote still fails, and stays bounded.
        with self.assertRaises((ValueError,__import__("csv").Error)):
            engine.stream_summary(io.BytesIO(b'amount,vat\n"1.00,15.00\n'),"csv")

    def test_malformed_content_is_not_reported_as_a_size_limit(self):
        """A bare "limit" pattern also matched the word "delimiter" in RC.1."""
        cases={"Expecting ',' delimiter: line 3 column 5 (char 40)":"INVALID_FILE_FORMAT",
               "new-line character seen in unquoted field":"INVALID_FILE_FORMAT",
               "Invalid file format: the streaming parser could not read this content":"INVALID_FILE_FORMAT",
               "Streaming parser record or cell limit exceeded":"LIMIT_EXCEEDED",
               "Analysis size limit exceeded for this parser":"LIMIT_EXCEEDED",
               "Review row limit exceeded: at most 1000 numeric data rows":"LIMIT_EXCEEDED",
               "Review request id reused for different inputs":"REQUEST_ID_CONFLICT",
               "Verify file before analysis":"NOT_VERIFIED"}
        for message,code in cases.items():
            self.assertEqual(v7.safe_tool_error(ValueError(message))["error_code"],code,message)

    def test_both_runtimes_share_one_analysis_ceiling(self):
        """v7_local_files keeps a literal because its child runs under python -I,
        so this test is what stops the two ceilings from drifting apart."""
        import cloud_files
        from v7_local_files import MAX_LOCAL_BYTES
        self.assertEqual(core.ANALYSIS_MAX_BYTES,10*1024*1024)
        self.assertEqual(cloud_files.MAX_BYTES,core.ANALYSIS_MAX_BYTES)
        self.assertEqual(MAX_LOCAL_BYTES,core.ANALYSIS_MAX_BYTES)
        for app in (local,cloud):
            status=self.get(app,"v8_status")
            self.assertEqual(status["analysis_byte_ceiling"],core.ANALYSIS_MAX_BYTES)
            effective=status["max_analysis_bytes"]
            self.assertLessEqual(effective,core.ANALYSIS_MAX_BYTES)
            # A runtime whose gates admit less than the ceiling must say so.
            self.assertEqual(status["analysis_limit_below_ceiling"],
                             isinstance(effective,int) and 0<effective<core.ANALYSIS_MAX_BYTES)

    def test_isolated_child_workers_import_nothing_from_their_own_directory(self):
        """Each of these files is spawned as `python -I <file>`, which keeps its own
        directory off sys.path so untrusted file bytes cannot plant a sibling module.
        A module-level sibling import therefore breaks every spawn, and only on the
        platform whose parsers are installed. Two commits made that mistake."""
        import subprocess,sys,pathlib
        for name in ("cloud_files.py","v7_local_files.py","v7_file_engine.py"):
            path=pathlib.Path(__file__).with_name(name)
            done=subprocess.run([sys.executable,"-I",str(path),"csv"],input=b"",
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
            self.assertNotIn(b"ModuleNotFoundError",done.stderr,name)
            self.assertNotIn(b"ImportError",done.stderr,name)

    def test_capability_probe_is_cached_but_not_stale_across_a_gate_change(self):
        """Building this answer walks PATH and quizzes the import system. It was rebuilt
        on every v8_status call, which is what degraded under concurrency."""
        import v7_local_files as lf
        for module in (v7, lf):
            module.reset_capability_cache()
            self.addCleanup(module.reset_capability_cache)
        probe = v7._file_capabilities_uncached
        with patch.object(v7, "_file_capabilities_uncached", side_effect=probe) as counted:
            first = v7.v7_file_capabilities()
            second = v7.v7_file_capabilities()
            self.assertEqual(counted.call_count, 1)
            self.assertEqual(first, second)
            # A caller holding the answer must not be able to poison the cache.
            second["native_formats"] = {"poisoned": True}
            self.assertEqual(v7.v7_file_capabilities(), first)
            self.assertEqual(counted.call_count, 1)
            # A changed gate is a different answer, so the cache must not serve the old one.
            with patch.dict("os.environ", {"CLOUD_MEDIA_PREVIEW": "approved"}):
                v7.v7_file_capabilities()
            self.assertEqual(counted.call_count, 2)
            v7.reset_capability_cache()
            v7.v7_file_capabilities()
            self.assertEqual(counted.call_count, 3)

    def test_local_capability_cache_follows_the_offline_media_gate(self):
        import v7_local_files as lf
        lf.reset_capability_cache()
        self.addCleanup(lf.reset_capability_cache)
        probe = lf._capabilities_uncached
        with patch.object(lf, "_capabilities_uncached", side_effect=probe) as counted:
            lf.capabilities()
            lf.capabilities()
            self.assertEqual(counted.call_count, 1)
            with patch.dict("os.environ", {"V7_LOCAL_OFFLINE_MEDIA": "approved"}):
                self.assertTrue(lf.capabilities()["media_readiness"]["media_enabled"])
            self.assertEqual(counted.call_count, 2)
            self.assertFalse(lf.capabilities()["media_readiness"]["media_enabled"])

    def test_a_concurrent_analysis_waits_for_the_worker_instead_of_being_refused(self):
        """RC.1 refused the instant the single slot was taken, so 57 of 64 calls at
        sixteen callers came back WORKER_BUSY while the parser itself was never slow."""
        import cloud_files
        self.assertTrue(cloud_files.SLOTS.acquire(timeout=5))
        released = threading.Event()

        def hold():
            released.wait(5)
            cloud_files.SLOTS.release()

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        self.addCleanup(holder.join, 6)
        try:
            # The slot is taken, so this must block rather than fail at once.
            start = time.monotonic()
            with patch.object(cloud_files, "SLOT_WAIT_SECONDS", 5.0):
                waiter = {}

                def claim():
                    waiter["got"] = cloud_files.acquire_slot()

                thread = threading.Thread(target=claim, daemon=True)
                thread.start()
                time.sleep(0.2)
                self.assertTrue(thread.is_alive(), "acquire_slot returned without waiting")
                released.set()
                thread.join(6)
            self.assertTrue(waiter["got"])
            self.assertLess(time.monotonic() - start, 6)
        finally:
            released.set()
            try:
                cloud_files.SLOTS.release()
            except ValueError:
                pass

    def test_a_caller_that_waits_out_the_timeout_still_gets_the_busy_error(self):
        """Queueing must not become unbounded: fail-closed still applies at the end."""
        import cloud_files
        self.assertTrue(cloud_files.SLOTS.acquire(timeout=5))
        try:
            start = time.monotonic()
            self.assertFalse(cloud_files.acquire_slot(timeout=0.2))
            self.assertGreaterEqual(time.monotonic() - start, 0.15)
        finally:
            cloud_files.SLOTS.release()

    def test_free_text_questions_need_a_separate_owner_opt_in(self):
        """The numeric review keeps private data out by its two-column scope. This path
        sends whatever the caller sends, so it is off until the owner turns it on."""
        import v7_local_claude as lc
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop(core.QUESTION_GATE, None)
            self.assertFalse(core.questions_enabled())
            names = [t["name"] for t in local.tools()]
            for hidden in core.QUESTION_TOOLS:
                self.assertNotIn(hidden, names)
            self.assertFalse(self.get(local, "v8_status")["standalone_questions"]["enabled"])
            # Hidden from discovery, but a caller that tries anyway must learn why.
            with patch.dict(local.LOCAL_CLAUDE, {"enabled": True}), \
                 patch.dict(lc.RUNNER, {"run": lambda p: self.fail("sent while the gate was off")}):
                self.assertEqual(self.error(local, "v8_prepare_question", question="Capital of France?",
                                            public_nonconfidential=True, request_id="gate-off-1"),
                                 "QUESTIONS_NOT_ENABLED")
                self.assertEqual(self.error(local, "v8_question_result", request_id="gate-off-1",
                                            review_ref="x" * 32, preview_sha256="y" * 64),
                                 "QUESTIONS_NOT_ENABLED")
        with patch.dict("os.environ", {core.QUESTION_GATE: "approved"}):
            self.assertIn("v8_prepare_question", [t["name"] for t in local.tools()])
            published = self.get(local, "v8_status")["standalone_questions"]
            self.assertTrue(published["owner_opt_in_granted"])
            self.assertEqual(published["owner_opt_in_variable"], core.QUESTION_GATE)
            # The caller attests about its own text; say so rather than implying a check.
            self.assertTrue(published["attestation_is_caller_declared"])
            self.assertFalse(published["content_classification_performed"])

    def test_each_question_refusal_carries_its_own_code(self):
        """Four causes used to collapse into one REQUEST_REJECTED, so a caller could not
        tell a missing attestation from text the runtime would never accept."""
        cases = {
            "ATTESTATION_REQUIRED": dict(question="Capital of France?", public_nonconfidential=False, request_id="code-0001"),
            "QUESTION_LENGTH_REJECTED": dict(question="x" * 1001, public_nonconfidential=True, request_id="code-0002"),
            "QUESTION_TEXT_REJECTED": dict(question="a\x00b", public_nonconfidential=True, request_id="code-0003"),
            "INVALID_REQUEST_ID": dict(question="Capital of France?", public_nonconfidential=True, request_id="no"),
        }
        with patch.dict("os.environ", {core.QUESTION_GATE: "approved"}), \
             patch.dict(local.LOCAL_CLAUDE, {"enabled": True}):
            for expected, arguments in cases.items():
                self.assertEqual(self.error(local, "v8_prepare_question", **arguments), expected, expected)
            self.assertEqual(self.error(local, "v8_prepare_question", question="   ",
                                        public_nonconfidential=True, request_id="code-0004"),
                             "QUESTION_LENGTH_REJECTED")

    def test_a_truncated_answer_is_reported_as_truncated(self):
        """The cap is applied where the original length is still known. A backend that cut
        the text first would hand back a short answer with answer_truncated false."""
        import hashlib
        long_answer = "y" * (core.ANSWER_MAX_CHARACTERS + 500)
        state = {"status": "pending"}
        def prepare(q):
            return {"review_ref": "trunc-review", "preview_sha256": hashlib.sha256(q.encode()).hexdigest(),
                    "approval_url": "http://127.0.0.1/approval", "external_sent": False}
        def result(ref, sha):
            return {"status": state["status"], "external_sent": True, "answer": long_answer}
        manager = core.QuestionManager("local", prepare, result)
        with patch.dict("os.environ", {core.QUESTION_GATE: "approved"}):
            staged = manager.prepare("How long is a piece of string?", True, "trunc-0001")
            state["status"] = "done"
            out = manager.result("trunc-0001", staged["review_ref"], staged["preview_sha256"])
        self.assertEqual(out["status"], "completed")
        self.assertEqual(len(out["answer"]), core.ANSWER_MAX_CHARACTERS)
        self.assertTrue(out["answer_truncated"])
        self.assertEqual(out["answer_character_limit"], core.ANSWER_MAX_CHARACTERS)

    def test_the_legacy_cloud_question_name_carries_the_same_gate(self):
        """ask_claude is the cloud's older name for the same caller-supplied free text.
        Gating only the v8_* names left the path open there."""
        self.assertIn("ask_claude", core.QUESTION_TOOLS)
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop(core.QUESTION_GATE, None)
            self.assertNotIn("ask_claude", cloud_tool_names())
            with self.assertRaises(ValueError) as caught:
                cloud.ask_claude("Capital of France?", True)
            self.assertIn(core.QUESTION_GATE, str(caught.exception))
            # A review prompt the runtime built is not caller text and must still stage.
            self.assertEqual(cloud.stage_question("Synthetic numeric check", True)["external_sent"], False)
        # Every runtime-built prompt must reach stage_question, not the gated name, or it
        # breaks whenever the gate is off. Checked at the source because the paths that
        # call it need parsers that are not installed on every platform, so a test that
        # exercises them is skipped or already failing on Windows and would hide this.
        import inspect
        for builder in (cloud.file_preview_claude, cloud._prepare_v8, cloud.prepare_round):
            body = inspect.getsource(builder)
            self.assertNotIn("ask_claude(", body, builder.__name__)
        with patch.dict("os.environ", {core.QUESTION_GATE: "approved"}):
            self.assertIn("ask_claude", cloud_tool_names())

    def test_the_v7_answer_limit_is_not_lowered_by_the_v8_ceiling(self):
        """The V8 cap belongs to the question result. Lowering the V7 constant would also
        shorten V7 file analysis, which this gate has nothing to do with."""
        import v7_local_claude as lc
        self.assertGreater(lc.MAX_ANSWER, core.ANSWER_MAX_CHARACTERS)

    def test_both_runtimes_share_one_answer_ceiling(self):
        with patch.dict("os.environ", {core.QUESTION_GATE: "approved"}):
            for app in (local, cloud):
                self.assertEqual(self.get(app, "v8_status")["standalone_questions"]["max_answer_characters"],
                                 core.ANSWER_MAX_CHARACTERS)

    def test_every_runtime_declares_its_generation_and_contract(self):
        """The advertised names are frozen for connectors cached on the caller's side, so
        the local one still reads v7 while serving the v8.1 contract. The name cannot be
        what tells a caller which contract it reached."""
        import cloud_tools
        for app in (local, cloud):
            info = app.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {}})["result"]["serverInfo"]
            self.assertEqual(info["generation"], "v8", info["name"])
            self.assertEqual(info["contract"], core.CONTRACT, info["name"])
        demo = cloud_tools.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                "params": {}})["result"]["serverInfo"]
        self.assertEqual(demo["generation"], "v6")
        self.assertIsNone(demo["contract"], "the V6 demo speaks no V8 contract")

    def test_one_version_string_for_every_v6_surface(self):
        """Three constants for one generation had drifted to 6.0.0-preview.3,
        6.0.0-cloud-preview.3 and 6.0.0-cloud-preview.6.3."""
        import cloud_tools, shared_v6
        self.assertEqual(shared_v6.VERSION, cloud_tools.VERSION)
        self.assertEqual(shared_v6.VERSION, cloud.VERSION)
        self.assertNotEqual(shared_v6.VERSION, core.VERSION)

    def test_contract_publishes_the_review_row_bounds(self):
        for app in (local,cloud):
            status=self.get(app,"v8_status")
            self.assertEqual(status["review_row_bounds"]["min_rows"],v7.MIN_REVIEW_ROWS)
            self.assertEqual(status["review_row_bounds"]["max_rows"],v7.MAX_REVIEW_ROWS)
            self.assertTrue(status["quoted_multiline_records"])

    def test_parallel_identical_prepare_allocates_one_review(self):
        with patch.multiple(cloud,LIVE=True,KEY="test-only",MODEL="mock"),patch("urllib.request.urlopen") as send:
            out=[]
            t=[threading.Thread(target=lambda:out.append(self.prepare(cloud,"v8-parallel-001"))) for _ in range(8)]
            for x in t:x.start()
            for x in t:x.join()
            self.assertEqual(len(out),8)
            self.assertEqual(len({x["review_ref"] for x in out}),1)
            self.assertEqual(sum(not x["replayed"] for x in out),1)
            send.assert_not_called()

def cloud_tool_names():
    r=cloud.rpc({"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}})
    return [t["name"] for t in r["result"]["tools"]]


class StandaloneQuestionTests(unittest.TestCase):
    def setUp(self):
        # These exercise the path itself, so they opt in. That the path is off by default
        # is covered by test_free_text_questions_need_a_separate_owner_opt_in.
        gate=patch.dict("os.environ",{core.QUESTION_GATE:"approved"})
        gate.start();self.addCleanup(gate.stop)

    def test_question_manager_no_dispatch_and_replay(self):
        import hashlib
        sent=[]
        state={"status":"pending","external_sent":False}
        def prepare(q):
            sent.append(q)
            return {"review_ref":"test-review","preview_sha256":hashlib.sha256(q.encode()).hexdigest(),
                    "approval_url":"http://127.0.0.1/approval","external_sent":False}
        manager=core.QuestionManager("local",prepare,lambda *_:dict(state))
        q="متى يبدأ البرد؟"
        p=manager.prepare(q,True,"question-123")
        self.assertEqual(p["claude_preview"],q)
        self.assertFalse(p["external_sent"])
        self.assertTrue(manager.prepare(q,True,"question-123")["replayed"])
        self.assertEqual(sent,[q])
        with self.assertRaises(ValueError):manager.prepare("different",True,"question-123")
        with self.assertRaises(ValueError):manager.prepare(q,False,"question-456")
        with self.assertRaises(ValueError):manager.prepare("x"*1001,True,"question-456")
        with self.assertRaises(ValueError):manager.result("question-123","test-review","bad")
        self.assertEqual(manager.result("question-123","test-review",p["preview_sha256"])["status"],"pending")
        state.update(status="done",external_sent=True,answer="Simulated answer")
        result=manager.result("question-123","test-review",p["preview_sha256"])
        self.assertEqual(result["status"],"completed")
        self.assertEqual(result["answer"],"Simulated answer")
        self.assertTrue(result["provider_attempted"])
        self.assertIsNone(manager.prepare(q,True,"question-123")["approval_url"])
        self.assertEqual(sent,[q])
    def test_question_cloud_partial_no_retry(self):
        import hashlib
        prepare=lambda q:{"report_ref":"abc","preview_sha256":hashlib.sha256(q.encode()).hexdigest(),
                          "approval_url":"https://example.invalid","external_sent":False}
        manager=core.QuestionManager("cloud",prepare,lambda *_:{"status":"partial","external_sent":True,"claude_response":"Incomplete"})
        p=manager.prepare("Public question",True,"question-abc")
        r=manager.result("question-abc","abc",p["preview_sha256"])
        self.assertEqual(r["status"],"partial")
        self.assertEqual(r["answer"],"Incomplete")
        self.assertFalse(r["provider_automatic_retry"])
        self.assertIsNone(manager.prepare("Public question",True,"question-abc")["approval_url"])

    def test_direct_question_both_runtime_approval_paths(self):
        question="What is the freezing point of water?"
        with patch.dict("os.environ",{"CLOUD_V7_EXCHANGE":"approved"}),patch.dict(local.LOCAL_CLAUDE,{"enabled":True}),patch.multiple(cloud,LIVE=True,KEY="test-only",MODEL="mock"),patch.dict(lc.RUNNER,{"run":lambda prompt:"0 degrees Celsius"}),patch("urllib.request.urlopen") as send:
            for app,backend in ((local,lc),(cloud,cloud)):
                key="question-"+("local" if app is local else "cloud")
                args={"question":question,"public_nonconfidential":True,"request_id":key}
                bad,p=rpc(app,"v8_prepare_question",**args)
                self.assertFalse(bad,p)
                ref=p["review_ref"];stored=backend.STATE[ref]
                try:
                    self.assertEqual(stored["prompt"],question)
                    fields={k:p[k] for k in ("request_id","review_ref","preview_sha256")}
                    bad,pending=rpc(app,"v8_question_result",**fields)
                    self.assertFalse(bad,pending)
                    self.assertFalse(pending["external_sent"])
                    send.assert_not_called()
                    if app is cloud:
                        send.return_value.__enter__.return_value.read.return_value=json.dumps({"content":[{"type":"text","text":"0 degrees Celsius"}]}).encode()
                    backend.approve(ref,stored["csrf"],stored["sha"])
                    for _ in range(100):
                        bad,result=rpc(app,"v8_question_result",**fields)
                        self.assertFalse(bad,result)
                        if result["status"]=="completed":break
                        time.sleep(.02)
                    self.assertEqual(result["status"],"completed")
                    self.assertEqual(result["answer"],"0 degrees Celsius")
                    self.assertEqual(result["verification_status"],"unverified_free_text")
                    with self.assertRaises(ValueError):backend.approve(ref,stored["csrf"],stored["sha"])
                    self.assertEqual(rpc(app,"v8_question_result",**fields)[1],result)
                    self.assertIsNone(rpc(app,"v8_prepare_question",**args)[1]["approval_url"])
                    if app is cloud:send.assert_called_once()
                    else:send.assert_not_called()
                finally:
                    backend.STATE.pop(ref,None)
                    app.V8_QUESTIONS.jobs.pop(key,None)


class DeterministicVerifierTests(unittest.TestCase):
    def tree(self):
        nodes=[{"path":"","left":[1,2,3,4],"right":[5,6,7,8]},
               {"path":"E","left":[9,10,11],"right":[1,2,3]}]
        nodes.extend({"path":s,"left":[1,2,5],"right":[3,6,9]} for s in "LR")
        table={
            "EE":([12],[1],[(12,True),None,(12,False)]),
            "EL":([9],[10],[(9,True),(11,True),(10,True)]),
            "ER":([9],[10],[(10,False),(11,False),(9,False)]),
            "LL":([1],[2],[(1,True),(6,False),(2,True)]),
            "LE":([7],[8],[(8,False),(4,True),(7,False)]),
            "LR":([3],[9],[(3,True),(5,False),None]),
            "RL":([3],[9],[None,(5,True),(3,False)]),
            "RE":([7],[8],[(7,True),(4,False),(8,True)]),
            "RR":([1],[2],[(2,False),(6,True),(1,False)])}
        for path,(left,right,outcomes) in table.items():
            nodes.append({"path":path,"left":left,"right":right})
            for side,outcome in zip("LER",outcomes):
                leaf={"path":path+side}
                if outcome is None:leaf["impossible"]=True
                else:leaf.update(ball=outcome[0],heavier=outcome[1])
                nodes.append(leaf)
        return nodes
    def test_all_24_balance_scenarios_both_runtimes(self):
        nodes=self.tree()
        with patch.dict("os.environ",{"CLOUD_V7_EXCHANGE":"approved"}),patch("urllib.request.urlopen") as send:
            for app in (local,cloud):
                bad,result=rpc(app,"v8_verify_balance_tree",ball_count=12,max_weighings=3,nodes=nodes)
                self.assertFalse(bad,result)
                self.assertTrue(result["passed"])
                self.assertEqual(result["scenario_count"],24)
                self.assertEqual(result["passed_scenarios"],24)
                self.assertEqual(result["distinct_terminal_outcomes"],24)
                self.assertEqual(result["provider_calls"],0)
            send.assert_not_called()
    def test_wrong_diagnosis_counterexample(self):
        nodes=self.tree()
        next(n for n in nodes if n["path"]=="EEE").update(impossible=True)
        victim=next(n for n in nodes if n["path"]=="EEL");victim["heavier"]=False
        result=core.verify_balance_tree(12,3,nodes)
        self.assertFalse(result["passed"])
        self.assertEqual(result["passed_scenarios"],23)
        self.assertEqual(result["counterexamples"][0]["scenario"],{"ball":12,"heavier":True})
    def test_incomplete_or_illegal_tree_fails_closed(self):
        nodes=self.tree()
        with self.assertRaises(ValueError):core.verify_balance_tree(12,3,nodes[:-1])
        nodes[0]["left"]=[1,2,3,5]
        with self.assertRaises(ValueError):core.verify_balance_tree(12,3,nodes)
        with self.assertRaises(ValueError):core.verify_balance_tree(12,6,self.tree())
    def test_false_impossible_path_claim_not_accepted(self):
        nodes=self.tree()
        leaf=next(n for n in nodes if n["path"]=="EEE")
        leaf.pop("impossible")
        leaf.update(ball=12,heavier=True)
        result=core.verify_balance_tree(12,3,nodes)
        self.assertFalse(result["passed"])
        self.assertEqual(result["passed_scenarios"],24)
        self.assertEqual(result["false_diagnoses_on_impossible_paths"],["EEE"])
    def test_exact_arithmetic_and_wrong_claim_both_runtimes(self):
        claims=[{"left":{"op":"add","args":["0.1","0.2"]},"right":"0.3"},
                {"left":{"op":"div","args":["1","3"]},"right":"0.333"}]
        with patch.dict("os.environ",{"CLOUD_V7_EXCHANGE":"approved"}),patch("urllib.request.urlopen") as send:
            for app in (local,cloud):
                bad,result=rpc(app,"v8_verify_arithmetic",claims=claims)
                self.assertFalse(bad,result);self.assertFalse(result["passed"])
                self.assertEqual(result["passed_claims"],1)
                self.assertEqual(result["rows"][1]["delta_exact"],"1/3000")
                self.assertTrue(core.verify_arithmetic(claims[:1])["passed"])
            send.assert_not_called()
    def test_arithmetic_invalid_and_resource_bounds(self):
        for expr in ({"op":"div","args":["1","0"]},"__import__('os')","1e1000",3,{"op":"pow","args":["2","1000"]}):
            with self.assertRaises(ValueError):core.verify_arithmetic([{"left":expr,"right":"1"}])
        deep="1"
        for _ in range(10):deep={"op":"add","args":[deep,"1"]}
        with self.assertRaises(ValueError):core.verify_arithmetic([{"left":deep,"right":"11"}])

if __name__=="__main__":unittest.main()
