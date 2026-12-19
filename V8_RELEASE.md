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

## Free-text questions are off by default

`v8_prepare_question` and `v8_question_result` send the caller's own text to the provider.
They are behind `V8_STANDALONE_QUESTIONS=approved`, like `CLOUD_V7_PUBLIC_STAGING`, and are
not part of the base contract.

The reason is scope, not implementation. The numeric review bounds the shape of what can be
sent, two numeric columns in two aggregate buckets. That is not the same as keeping private
data out, and this note previously overstated it: an amount can itself be confidential, and
at the two-row floor a bucket holds a single source row, so approving such a review shows
Claude that row's own figures. Both paths rest on the owner's review. The difference is
that the question path bounds nothing but length, and `public_nonconfidential` is the
caller's declaration about its own text, not a classification the runtime performs. An
audit of this path
confirmed the send controls hold: nothing leaves before approval, the owner sees the exact
text, `preview_sha256` binds that text to what is sent, the approval page escapes it under
a strict content-security policy, the local CLI runs with tools and MCP servers disabled
and a scrubbed environment, and the telemetry records codes rather than text. What it
cannot do is tell whether the text should have been sent at all. So the owner decides once,
per runtime, whether the tool exists.

The contract states this rather than implying a check: `attestation_is_caller_declared` is
true and `content_classification_performed` is false. With the gate off the two tools are
absent from `tools/list`, and a caller that calls one anyway gets `QUESTIONS_NOT_ENABLED`
naming the variable, not an unknown-tool error.

Four refusals that used to collapse into one `REQUEST_REJECTED` now carry their own codes:
`ATTESTATION_REQUIRED`, `QUESTION_LENGTH_REJECTED`, `QUESTION_TEXT_REJECTED` and
`INVALID_REQUEST_ID`. This is the same split already made on the review path.

Answers are capped at `ANSWER_MAX_CHARACTERS`, 8000, in both runtimes. The cap is applied
in `QuestionManager.result` and not in either backend, because that is the last point where
the answer's original length is known: a backend that truncated first would report a cut
answer as whole, with `answer_truncated` false. `v7_local_claude.MAX_ANSWER` stays at 20000,
since it also bounds V7 file analysis, which this gate has nothing to do with. The cloud
bounds provider output tokens at 2048, a different unit, so the character cap is what makes
the two runtimes agree, and it is the figure the contract publishes.

`ask_claude`, the cloud's older name for the same caller-supplied free text, carries the
same gate. Gating only the `v8_*` names would have left the path open on the cloud. Prompts
the runtime builds from a numeric review go through `stage_question` and are not gated.

## The local approval page authenticates the owner

Reaching `127.0.0.1` used to be the whole of the owner check. Any process on the machine
could open the reviews inbox, read a pending prompt in full, take the form's token from the
page and post an approval, and the review would be sent under the owner's Claude account
without the owner ever seeing it.

Each server run mints three values. `token` is the owner's unlock secret, good once. `id`
addresses the session in the URL. `secret` signs the approval forms and is never sent
anywhere. They are separate because signing with the unlock token left every form unsigned
the moment that token was consumed.

The owner exchanges the token once at `/unlock?token=...` for a session path, `/s/<id>/`.
Every page and every post lives under that path; without it the inbox and every review
return 401, and nothing in the response says whether a given review exists. A restart
invalidates the old path.

The session is in the path and not a cookie. Browser cookies are scoped by host and not by
port, so a cookie for `127.0.0.1` would also be sent to any other service the owner opens
on another loopback port, which could then read prompts and approve them. These pages
forbid scripts by their own content-security policy, so `sessionStorage` with a request
header is not available either. The cost is that the id appears in browser history, the
same exposure the unlock token already had.

The secret never reaches the MCP caller. `approval_url` stays bare, so ChatGPT cannot
authenticate. The owner gets the unlock link from the server's own startup output, from the
session file, or from the browser this process opens itself under `--open-approval`.

The session file sits at `%LOCALAPPDATA%\ask-claude-v7\approval-session-<port>.txt`, one
per port so two runtimes do not fight over one name. It is created exclusively, so a name
planted between the unlink and the create is not written through, then narrowed with
`icacls /inheritance:r /grant:r <account>:F` to a single ACL entry with no inherited ones,
then written. The grant is `F` and not `R`: `R` locked the owner out of rewriting their own
session file on the next start, so no token was published at all. There is no fallback to a
shared temporary directory, where another account could pre-create the path; with no
private directory the file is not published and the startup line is the only way to get the
token. The file is deleted once the token is used.

The approval form's token is now derived from the session secret,
`hmac_sha256(session_token, review_ref)`, rather than being the task's own `csrf`. The task
csrf is the same value for every reader, so one captured anywhere could be posted anywhere;
a session-derived token is useless in another session and useless without the cookie.

What this does not do: code running as the owner can read the session file and the browser's
cookie store. Nothing at this layer stops that. What it does stop is another user account on
the machine, which cannot read the file, and any process that probes loopback without having
read it.

## What each server calls itself

The three advertised names are unchanged, and not by neglect. `V8_RELEASE.md` already
records that the `v7_*` tool names are kept for connectors cached on the caller's side;
`serverInfo.name` is the connector's identity on that side too, so renaming it would make
the owner re-add the connector. The names stay:

| name | generation | contract |
|---|---|---|
| `ask-claude-v7-local-synthetic` | v8 | `ask-claude-v8.1` |
| `ask-claude-cloud-private` | v8 when the V7 exchange is on, else v6 | `ask-claude-v8.1`, else none |
| `ask-claude-cloud-public-demo` | v6 | none |

The first row is the confusion the audit reported: the name reads v7 while the runtime
serves the v8.1 contract. Since the name cannot change, it is no longer what tells a caller
which contract it reached. Every `initialize` now returns `generation` and `contract`
beside the name, so a caller reads the contract instead of guessing from a frozen string.

The V6 version is now one constant. `shared_v6.VERSION` had `6.0.0-preview.3`,
`cloud_tools` had `6.0.0-cloud-preview.3` and `cloud_private` had `6.0.0-cloud-preview.6.3`:
three strings for one generation, drifting apart because each was edited on its own. The
other two now import `shared_v6.VERSION`, which carries `6.0.0-cloud-preview.6.3`. The V8
versions stay separate, since they are a different generation.

