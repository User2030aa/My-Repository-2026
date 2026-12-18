"""Measure V8 tool latency under concurrency, so response time stops being an impression.

The RC.1 audit reported a median near 12 seconds locally and 7 in the cloud, but the
numbers mixed the tunnel, the transport and the tool itself, so nothing could be acted
on. This runs the same workload twice, once straight against `rpc()` with no sockets and
once over loopback HTTP, and prints both. The difference between them is the transport
cost; what remains is the tool cost. A tunnel, if any, sits outside both and is measured
by pointing `--port` at a server reached through it.

Synthetic data only. The workload calls read-side and analysis tools, never a provider:
the allowlist below is enforced, every result is checked for `external_calls == 0`, and
nothing here can stage a review or open an approval.

    python bench_v8_latency.py --concurrency 1 8 16 --repeat 4
    python bench_v8_latency.py --json results.json --port 18765
"""
import argparse
import base64
import hashlib
import json
import math
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection

import v7_local as local
import v7_mcp_adapter as v7

# No provider tool can appear here, and nothing else may be called.
ALLOWED = ("v8_status", "v8_diagnostics", "v7_file_capabilities", "v7_analyze_file",
           "v8_download_chunk", "v7_upload_start", "v7_upload_chunk", "v7_verify_transfer",
           "v7_release_transfer")
# Operations that are timed, in the order one caller performs them.
WORKLOAD = ("v8_status", "v8_diagnostics", "v7_file_capabilities", "v7_analyze_file",
            "v8_download_chunk")
ROWS = 1000


def fixture(rows=ROWS):
    """A synthetic amount/vat table whose columns cancel to zero, as the audit used."""
    out = ["amount,vat"]
    for i in range(rows // 2):
        value = f"{(i % 97) + 1}.{i % 100:02d}"
        out.append(f"{value},{value}")
        out.append(f"-{value},-{value}")
    return ("\n".join(out) + "\n").encode()


class Transport:
    """One way of reaching the runtime. Both answer the same JSON-RPC calls."""

    def send(self, message):
        raise NotImplementedError

    def call(self, name, **arguments):
        if name not in ALLOWED:
            raise ValueError(f"Tool not permitted in the benchmark: {name}")
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        reply = self.send(message)
        result = reply["result"]
        payload = json.loads(result["content"][0]["text"])
        if result["isError"]:
            raise RuntimeError(payload.get("error_code", "UNKNOWN"))
        if payload.get("external_calls", 0) != 0:
            raise RuntimeError("A benchmark call reported an external call")
        return payload


class InProcess(Transport):
    name = "in_process"

    def send(self, message):
        return local.rpc(message)

    def __enter__(self):
        return self

    def __exit__(self, *info):
        return False


class Loopback(Transport):
    name = "loopback_http"

    def __init__(self, port=None):
        self.port = port
        self.server = None
        self.local = threading.local()

    def __enter__(self):
        if self.port is None:
            # Port 0 lets the OS pick a free one, so an existing 18765 is never touched.
            self.server = local.make_server(0)
            self.port = self.server.server_port
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *info):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        return False

    def connection(self):
        # One connection per worker thread, reused, so the cost of a TCP handshake
        # is not counted once per call.
        if getattr(self.local, "conn", None) is None:
            self.local.conn = HTTPConnection("127.0.0.1", self.port, timeout=60)
        return self.local.conn

    def send(self, message):
        body = json.dumps(message).encode()
        conn = self.connection()
        try:
            conn.request("POST", "/mcp", body, {"Content-Type": "application/json",
                                                "Content-Length": str(len(body))})
            return json.loads(conn.getresponse().read())
        except OSError:
            self.local.conn = None
            raise


def stage(transport, raw):
    """Upload one synthetic fixture through the transport being measured. Not timed."""
    digest = hashlib.sha256(raw).hexdigest()
    ref = transport.call("v7_upload_start", size=len(raw), sha256=digest, synthetic=True)["transfer_ref"]
    chunk = v7.CHUNK
    for offset in range(0, len(raw), chunk):
        part = raw[offset:offset + chunk]
        transport.call("v7_upload_chunk", transfer_ref=ref, offset=offset,
                       data_base64=base64.b64encode(part).decode(),
                       sha256=hashlib.sha256(part).hexdigest())
    if not transport.call("v7_verify_transfer", transfer_ref=ref)["verified"]:
        raise RuntimeError("Fixture staging did not verify")
    return ref


def one_pass(transport, ref):
    """Time each workload operation once. Returns name -> milliseconds, or an error."""
    timings = {}
    for name in WORKLOAD:
        if name == "v7_analyze_file":
            arguments = {"transfer_ref": ref, "format": "csv"}
        elif name == "v8_download_chunk":
            arguments = {"transfer_ref": ref, "offset": 0, "length": 65536}
        else:
            arguments = {}
        start = time.perf_counter()
        try:
            transport.call(name, **arguments)
            error = None
        except (RuntimeError, ValueError, OSError) as exc:
            error = type(exc).__name__ + ": " + str(exc)
        timings[name] = ((time.perf_counter() - start) * 1000.0, error)
    return timings


def percentile(values, fraction):
    """Nearest-rank percentile. statistics.quantiles needs at least two points."""
    if not values:
        return None
    ordered = sorted(values)
    # ceil, not round: round() breaks ties to even, which puts p50 of two samples on
    # the second one. The inner round absorbs float error, e.g. 0.9 * 10 == 9.000...2.
    rank = math.ceil(round(fraction * len(ordered), 9))
    return ordered[max(0, min(len(ordered) - 1, rank - 1))]


def summarize(samples):
    out = {}
    for name, entries in samples.items():
        good = [ms for ms, error in entries if error is None]
        errors = sorted({error for ms, error in entries if error is not None})
        out[name] = {"calls": len(entries), "ok": len(good), "errors": len(entries) - len(good),
                     "error_kinds": errors,
                     "min_ms": round(min(good), 1) if good else None,
                     "p50_ms": round(statistics.median(good), 1) if good else None,
                     "p90_ms": round(percentile(good, 0.90) or 0.0, 1) if good else None,
                     "max_ms": round(max(good), 1) if good else None}
    return out


def measure(transport, ref, concurrency, repeat):
    samples = {name: [] for name in WORKLOAD}
    lock = threading.Lock()

    def worker():
        collected = []
        for _ in range(repeat):
            collected.append(one_pass(transport, ref))
        with lock:
            for timings in collected:
                for name, entry in timings.items():
                    samples[name].append(entry)

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for future in [pool.submit(worker) for _ in range(concurrency)]:
            future.result()
    elapsed = time.perf_counter() - started
    total = concurrency * repeat * len(WORKLOAD)
    return {"concurrency": concurrency, "repeat": repeat, "calls": total,
            "wall_seconds": round(elapsed, 2),
            "calls_per_second": round(total / elapsed, 1) if elapsed else None,
            "operations": summarize(samples)}


def run(concurrency_levels, repeat, rows, port, modes):
    raw = fixture(rows)
    report = {"runtime": "local", "contract": None, "fixture_bytes": len(raw),
              "fixture_rows": rows, "python": sys.version.split()[0],
              "platform": sys.platform, "provider_calls": 0, "transports": {}}
    for mode in modes:
        transport = InProcess() if mode == "in_process" else Loopback(port)
        with transport:
            ref = stage(transport, raw)
            try:
                report["contract"] = transport.call("v8_status")["contract"]
                report["transports"][transport.name] = [
                    measure(transport, ref, level, repeat) for level in concurrency_levels]
            finally:
                try:
                    transport.call("v7_release_transfer", transfer_ref=ref)
                except (RuntimeError, ValueError, OSError):
                    pass
    return report


def table(report):
    lines = []
    for transport, runs in report["transports"].items():
        lines.append(transport)
        lines.append(f"{'op':<22}{'conc':>5}{'calls':>7}{'err':>5}{'min':>9}{'p50':>9}{'p90':>9}{'max':>9}")
        for run_result in runs:
            for name, stats in run_result["operations"].items():
                lines.append(f"{name:<22}{run_result['concurrency']:>5}{stats['calls']:>7}"
                             f"{stats['errors']:>5}{str(stats['min_ms']):>9}{str(stats['p50_ms']):>9}"
                             f"{str(stats['p90_ms']):>9}{str(stats['max_ms']):>9}"
                             + ("  " + ", ".join(stats["error_kinds"]) if stats["error_kinds"] else ""))
            lines.append(f"  wall {run_result['wall_seconds']}s, {run_result['calls_per_second']} calls/s")
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 8, 16],
                        help="Concurrent callers per run; repeat the workload at each level.")
    parser.add_argument("--repeat", type=int, default=4, help="Workload passes per caller.")
    parser.add_argument("--rows", type=int, default=ROWS, help="Rows in the synthetic fixture.")
    parser.add_argument("--port", type=int, default=None,
                        help="Measure a server already listening on this loopback port, "
                             "including one reached through a tunnel. Default: start a "
                             "private server on a free port and leave 18765 alone.")
    parser.add_argument("--mode", choices=("in_process", "loopback_http", "both"), default="both")
    parser.add_argument("--json", help="Write the full report here as JSON.")
    args = parser.parse_args(argv)
    if any(level < 1 for level in args.concurrency) or args.repeat < 1 or args.rows < 2:
        parser.error("concurrency and repeat must be at least 1, rows at least 2")
    modes = ("in_process", "loopback_http") if args.mode == "both" else (args.mode,)
    report = run(args.concurrency, args.repeat, args.rows, args.port, modes)
    print(table(report))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=1, sort_keys=True)
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
