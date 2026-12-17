# Ask Claude 7.0 — private MCP staging (development)

This release adds a feature-gated adapter to the existing private loopback MCP service.
It can run on a local Python host or the existing Render private loopback service,
behind its separately authorized tunnel. It does not update the installed Windows
connector, publish new connector tool schemas, or deploy Render automatically.

## Enable in a test environment

Set CLOUD_V7_EXCHANGE=approved on the private test host. Keep the public demo
unchanged. Start the existing private service, then list tools over its authorized
MCP connection. Leave the feature off in production pending review.

1. v7_status: inspect available limits and status. v7_self_test executes an in-process synthetic numeric smoke test without any API call. The existing bridge_status exposes preview version, enabled flag, tool count and smoke-test result.
2. v7_upload_start: provide size, SHA-256, and synthetic=true.
3. v7_upload_chunk: use sequential offsets, base64 chunks up to 65536 bytes and a
   SHA-256 per chunk. After a lost response, use v7_resume_transfer.
4. v7_verify_transfer: compare whole-file size and SHA-256 and obtain a manifest.
5. v7_csv_reference: compute amount and vat totals from a synthetic CSV.
6. v7_triple_verification: compare caller-supplied model totals against Python.
   This action does not authenticate or obtain either model's response.
7. v7_prepare_review: provide independent ChatGPT totals before requesting a browser approval. For verified synthetic CSV up to 128 KiB and 4–1000 exact amount,vat numeric rows, prepare two aggregate buckets, with no source rows transmitted.\n8. v7_confirm_review: after the existing one-time browser approval, retrieve the actual provider response and compare its strict decimal totals with Python and the submitted ChatGPT totals. No provider call is performed by this tool. Invalid provider output is unverified.\n9. v7_file_capabilities: list configured native parsers, text aliases, platform and missing Python dependencies.\n10. v7_analyze_file: use the existing isolated Linux worker for verified synthetic staged files. Native parsers retain their existing limits (1, 5, or 10 MiB depending on approved flags); source/configuration aliases are UTF-8 text previews only, never executed. Media prerequisite preflight reports decoder/module/model-file presence; asset hashes remain verified on use. On controlled Linux hosts only, CLOUD_SYSTEM_FFMPEG=approved permits /usr/bin/ffmpeg as an explicit fallback when imageio-ffmpeg is absent.\n11. v7_audio_result: poll an async speech job tied to the same verified staging reference, when async speech and its dependencies are available.\n12. v7_release_transfer: delete staging data when done.

No original bytes are sent to Claude. Existing provider preview and separate browser
approval remain unchanged. No patient, personal, employee, or confidential content is authorized. Preview.2 can optionally accept explicitly attested public non-confidential files for private parser analysis only, if CLOUD_V7_PUBLIC_STAGING=approved, CLOUD_V7_EXCHANGE=approved and the existing CLOUD_PUBLIC_FILE_PREVIEW and CLOUD_MEDIA_PREVIEW flags are approved. Use synthetic=false, public_data=true to reserve such a transfer. Both scopes cannot be selected together. Public files cannot enter the Claude review path, and the local standalone runtime remains synthetic-only. Public staging is disabled by default.
All staging is temporary, process-local, and restricted to a 32 MiB global budget,
eight transfers and a 600-second inactivity expiry, pruned on subsequent requests and by a background ten-second periodic cleanup sweep.
A process restart loses transfer state. General file analysis, real dual-model
delivery, installed Windows registration, persistence, production security review,
and deployment are separate outstanding work.

## Verification

From the repository root:

    python -m unittest -v test_v7_mcp_adapter test_v7_transfer test_v7_verification test_v7_file_engine test_cloud_private test_cloud_preview test_cloud_files test_v7_media test_v7_release test_v7_local test_v7_public_staging

The development test run passed 50 tests using Python 3.12 and synthetic fixtures.
The staged MCP path tested 23 native baseline formats and 19 text-only aliases, and a 2,240,000-byte chunked transfer (staging succeeds; the baseline 1 MiB parser limit still applies). The staged media path additionally decoded WAV, MP3, M4A, AAC, FLAC, OGG, MP4, MOV and WEBM (silence and generated video); eight new native extensions plus the baseline WAV. Async job binding was tested with a mock. OCR and real speech transcription require missing model assets/dependencies and were not verified; native Windows worker remains untested. The branch incorporates the latest main provider response limits, empty-text failures and partial-response handling. Existing provider tests mock external responses; no live Claude request was made.



## Preview 7 reliability

Both V7 runtimes use streaming CSV/TSV and text regardless of file size, with the
existing 32 MiB/2 million-cell/64-column bounds. Numeric columns with invalid or
missing cells return no sum and explicit counts; typed Excel numeric cells normalize
to the spreadsheet's 15 significant-digit precision. Exact comparison defaults to
zero tolerance. A live approved synthetic aggregate review returns a SHA-256-verified
ephemeral JSON report downloadable in chunks via `v7_download_chunk`. Public data
cannot enter this download or provider path. The existing provider approval and
synthetic-only policies are unchanged. Free cloud filesystem restarts still require
re-staging original bytes; the owner can opt into bounded synthetic-only restart
journaling on the standalone local runtime. See V7_LOCAL_SETUP.md.
