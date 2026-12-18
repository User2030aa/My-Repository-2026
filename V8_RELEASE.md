# Ask Claude 8.0 release candidate 1

This is **8.0.0-rc.1**, not a guarantee of 100% availability. It preserves the owner-approved V7 tool names for cached connectors and adds a common V8 contract. The existing API and CLI approval/credit gates remain in force. No real patient, employee, personal or confidential data. Local staging is synthetic only; cloud may stage explicitly attested public non-confidential files (no provider send). No provider calls are made by health checks or tests.

## Windows (owner action only)
1. Extract the verified ZIP into a new directory. Run Install-AskClaude8.cmd. It checks Python 3.12 (including the fallback executable), copies into %LOCALAPPDATA%\AskClaude8\8.0.0-local-rc.1 and runs a self-test. It never overwrites other versions.
2. Identify the old V7 listener on 18765 and its owner-side approval listener 18767. Stop **only the old V7 process** using its own console; do not stop V6 or the tunnel monitor 18766. Verify both 18765 and 18767 are free. If neither can be freed safely, do not proceed.
3. Run Start-AskClaude8.cmd in the installed version directory (not System32). Exclusive socket binding refuses a conflicting listener rather than replacing it. Verify http://127.0.0.1:18765/healthz reports 8.0.0-local-rc.1. Use the existing local tunnel and check v7_status through MCP.
4. On the owner's computer run Python 3.12 v7_local.py --diagnose-claude to verify CLI prerequisites; no prompt is sent. Optional offline media requires vetted dependencies and SHA-verified assets; start via Start-V8-Local.ps1 -OfflineMedia.
5. Optional: register the startup task only after the runtime is proven and no legacy startup conflicts exist. Run Register-AskClaude8-Startup.ps1 from installed folder if Windows policy permits. This creates a limited current-user task only and does not change existing tasks. Supervisor uses a bounded restart budget and refuses busy ports. It never retries a Claude review.
6. Rollback: stop **only V8**, then start the prior V7 runtime and check its health; retain the tunnel. If the optional V8 task was registered, disable it explicitly before rollback.

## V8 connector
Keep v7_status as a compatibility check, then refresh the MCP developer connector's tool list if the new tools are absent:
- v8_status: runtime identity, common contract, data scope, media readiness and actual limits. Provider configured does not prove live response.
- v8_diagnostics: content-free process counters.
- v8_prepare_review: verified synthetic amount/vat CSV, 2–1000 rows (the floor is two because the reader fills two aggregate buckets; `review_row_bounds` in `v8_status` publishes it), caller's two decimal totals, unique request_id. Same request_id + same data is idempotent while the live process and TTL survive. Claude sees only two numeric buckets, not ChatGPT's submitted totals. Owner approval required, no send during preparation.
- v8_review_result: request_id + review_ref + preview_sha256; no new model call. Completed valid provider result is compared with sealed caller totals and deterministic Decimal reader. Automatically produces a JSON report if staging capacity permits.
- v8_download_chunk: verified synthetic report, chunk and file SHA-256. Report absence is explicit.
- Streaming CSV and TSV accept a quoted field spanning physical lines; `quoted_multiline_records` in the capabilities says so. A single logical record stays bounded by `max_record_characters`.
- A tool error names its cause: `INVALID_FILE_FORMAT`, `MINIMUM_ROWS_REQUIRED`, `REQUEST_ID_CONFLICT`, `PROVIDER_NOT_CONFIGURED` and `LIMIT_EXCEEDED` are distinct; a bounded-reader limit is no longer reported as a rejected request, and malformed content is no longer reported as a size limit.
- Both runtimes share one analysis ceiling, `v8_core.ANALYSIS_MAX_BYTES`, reported as `analysis_byte_ceiling`. A runtime's own feature gates may admit less: `max_analysis_bytes` is the effective limit and `analysis_limit_below_ceiling` says when the two differ, so the gap is reported rather than discovered by a failed call. Cloud still starts at 1 MiB until the media and large-upload gates are approved. Format coverage stays deliberately unequal: ZIP listing and XLSM run locally only. The cloud limitation list excludes archives and macro-bearing workbooks, and the owner decided on 18 December 2026 to keep that exclusion rather than widen a public endpoint. This is a recorded decision, not an open parity item, so a future audit should not reopen it as a defect.
Both runtimes use the same V8 schemas and report structure. The new common review is **aggregate arithmetic**, not an independent semantic reading of every file format. Existing V7 local file reviews remain available. Actual provider success requires new owner-approved operational testing; simulated tests are not real Claude results.

## Response time under concurrency
`bench_v8_latency.py` measures tool latency so this stops being an impression. It runs the
same synthetic workload twice, once straight against `rpc()` with no sockets and once over
loopback HTTP, and prints min/p50/p90/max per operation at each concurrency level. The
difference between the two transports is the transport cost; what remains is the tool cost.
A tunnel sits outside both and is measured with `--port` against a server reached through it.
It calls only read-side and analysis tools from a fixed allowlist, checks every reply for
`external_calls == 0`, releases its fixture, and starts its own server on a free port so
18765 is untouched.

    python bench_v8_latency.py --concurrency 1 8 16 --repeat 4 --json results.json

First local run, 1000-row fixture, Windows, in-process then loopback: `v8_diagnostics` and
`v8_download_chunk` stay near a millisecond at every level. `v8_status` and
`v7_file_capabilities` rise from about 21 ms at one caller to about 160 ms at sixteen,
because each call re-probes media readiness. `v7_analyze_file` stays near 110-160 ms
whenever it runs, but at eight callers 27 of 32 calls and at sixteen 57 of 64 return
`WORKER_BUSY`: `cloud_files.SLOTS` admits one streaming analysis at a time and refuses the
rest outright rather than queueing them. So the audit's slowness under load is mostly a
single-slot refusal and a repeated readiness probe, not a slow parser.

Both causes are now addressed. The capability answer is cached for `CAPS_TTL_SECONDS`,
keyed on the gates and `PATH` it depends on, in both `v7_mcp_adapter.v7_file_capabilities`
and `v7_local_files.capabilities`; every probe is a preflight and asset hashes are still
verified on use, so a stale answer cannot let an unverified model run. A caller now queues
for the single analysis worker up to `SLOT_WAIT_SECONDS` instead of being refused the
instant it is taken; one worker is still the memory bound, and a caller that waits that
long still gets the busy error, so nothing queues without bound.

Same workload at sixteen callers, before and after:

| operation | p50 before | p50 after | refused before | refused after |
|---|---:|---:|---:|---:|
| `v8_status` | 173.0 ms | 0.2 ms | 0 of 64 | 0 of 64 |
| `v7_file_capabilities` | 164.8 ms | 0.1 ms | 0 of 64 | 0 of 64 |
| `v7_analyze_file` | 119.7 ms | 739.2 ms | 55 of 64 | 0 of 64 |

Read the last row with care. Analyses are no longer refused, so all 64 run instead of 9,
and the wait that was hidden behind an instant refusal is now visible in the number: p90
3.2 s and max 5.8 s at sixteen callers, with wall time up from 1.5 s to 7.0 s. One worker
remains the throughput ceiling. Raising it means more concurrent parser processes and is a
memory decision for the free cloud instance, not a latency fix; it is not taken here.

## Recovery and release gates
Cloud free instance can sleep/restart and has ephemeral storage. Re-stage original permitted bytes; pending approval never replays on restart. Local synthetic staging can resume within TTL, but approval state is not persisted. If dispatch outcome is unknown, do not automatically retry. Local and cloud provider rate/quota errors are bounded and sanitized; external_sent is unknown when no verified reply arrived. Report retrieval may be retried without a second provider request.
CI covers exclusive listeners (including Windows), identical V8 schemas, correlation IDs, duplicate/parallel preparation, wrong preview hashes, expiry, provider-disabled and 429 fail-closed behavior, approval single use, disagreement by one cent, report SHA, V7 backward compatibility.
Stable 8.0.0 needs successful Windows/Linux CI, real tunnel checks, owner-approved Claude response, device-off cloud check, actual media prerequisites, and return of verifiable report. No paid plan or automatic provider request has been enabled.

## Standalone questions (proposed V8 update)
- Call `v8_prepare_question` with `question`, `public_nonconfidential=true`, and a unique `request_id`. Use only explicitly requested standalone public/non-confidential text; no files, conversation history, personal information, secrets or medical records. Attestation is not automatic content classification. The owner must inspect the exact preview before approval.
- After owner approval, call `v8_question_result` with the request ID, review reference and preview SHA-256. This is result-only, with no automatic provider retries. A repeated preparation with the same ID/text returns the same approval reference; modified text is rejected. Unknown outcomes are not retried. Approval state expires after 600 seconds and is not recovered after restart.
- Local uses the existing tool-disabled Claude Code CLI approval; cloud uses the existing API approval/credit gate (may incur charges). Neither route provides a live weather feed, browsing or automatic fact verification. Refresh connector tool discovery after deploying. Existing V7 tools and numeric review contract are retained.

## Independent deterministic verification
- `v8_verify_balance_tree`: ideal balance-scale, one abnormal ball, unknown heavier/lighter; bounded 2–40 balls and 1–5 weighings. Submit nodes with path (empty root, L/E/R outcomes), equal disjoint left/right groups or terminal ball/heavier diagnosis or impossible=true. All branches explicit. Simulates every one of 2N physical scenarios and checks unreachable diagnoses. Reports counterexamples and claim SHA-256. A completed structured proof is accepted only when every scenario passes and no unreachable branch makes a false diagnosis.
- `v8_verify_arithmetic`: exact equality of bounded rational expression trees, decimal-string constants plus add/sub/mul/div operations. Returns exact values and deltas; divide-by-zero, arbitrary code, floats, excessive depth/size are rejected.
- Both tools run locally inside their chosen runtime, make no model calls, incur no additional API charges, and have matching schemas. Free-text standalone answers remain explicitly unverified. Caller must faithfully transcribe the model's claim into the supported structured form; the digest binds only that submitted structure, not the original prose. Unsupported domains, ambiguous wording, factual claims, and general mathematical proofs require different verifiers or human review; they must not be described as verified.
