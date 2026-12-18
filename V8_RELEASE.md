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
- v8_prepare_review: verified synthetic amount/vat CSV, 4–1000 rows, caller's two decimal totals, unique request_id. Same request_id + same data is idempotent while the live process and TTL survive. Claude sees only two numeric buckets, not ChatGPT's submitted totals. Owner approval required, no send during preparation.
- v8_review_result: request_id + review_ref + preview_sha256; no new model call. Completed valid provider result is compared with sealed caller totals and deterministic Decimal reader. Automatically produces a JSON report if staging capacity permits.
- v8_download_chunk: verified synthetic report, chunk and file SHA-256. Report absence is explicit.
Both runtimes use the same V8 schemas and report structure. The new common review is **aggregate arithmetic**, not an independent semantic reading of every file format. Existing V7 local file reviews remain available. Actual provider success requires new owner-approved operational testing; simulated tests are not real Claude results.

## Recovery and release gates
Cloud free instance can sleep/restart and has ephemeral storage. Re-stage original permitted bytes; pending approval never replays on restart. Local synthetic staging can resume within TTL, but approval state is not persisted. If dispatch outcome is unknown, do not automatically retry. Local and cloud provider rate/quota errors are bounded and sanitized; external_sent is unknown when no verified reply arrived. Report retrieval may be retried without a second provider request.
CI covers exclusive listeners (including Windows), identical V8 schemas, correlation IDs, duplicate/parallel preparation, wrong preview hashes, expiry, provider-disabled and 429 fail-closed behavior, approval single use, disagreement by one cent, report SHA, V7 backward compatibility.
Stable 8.0.0 needs successful Windows/Linux CI, real tunnel checks, owner-approved Claude response, device-off cloud check, actual media prerequisites, and return of verifiable report. No paid plan or automatic provider request has been enabled.

## Standalone questions (proposed V8 update)
- Call `v8_prepare_question` with `question`, `public_nonconfidential=true`, and a unique `request_id`. Use only explicitly requested standalone public/non-confidential text; no files, conversation history, personal information, secrets or medical records. Attestation is not automatic content classification. The owner must inspect the exact preview before approval.
- After owner approval, call `v8_question_result` with the request ID, review reference and preview SHA-256. This is result-only, with no automatic provider retries. A repeated preparation with the same ID/text returns the same approval reference; modified text is rejected. Unknown outcomes are not retried. Approval state expires after 600 seconds and is not recovered after restart.
- Local uses the existing tool-disabled Claude Code CLI approval; cloud uses the existing API approval/credit gate (may incur charges). Neither route provides a live weather feed, browsing or automatic fact verification. Refresh connector tool discovery after deploying. Existing V7 tools and numeric review contract are retained.
