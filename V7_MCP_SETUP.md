# Ask Claude 7.0 — private MCP staging (development)

This branch adds a feature-gated adapter to the existing private loopback MCP service.
It can run on a local Python host or the existing Render private loopback service,
behind its separately authorized tunnel. It does not update the installed Windows
connector, publish new connector tool schemas, or deploy Render automatically.

## Enable in a test environment

Set CLOUD_V7_EXCHANGE=approved on the private test host. Keep the public demo
unchanged. Start the existing private service, then list tools over its authorized
MCP connection. Leave the feature off in production pending review.

1. v7_status: inspect available limits and status.
2. v7_upload_start: provide size, SHA-256, and synthetic=true.
3. v7_upload_chunk: use sequential offsets, base64 chunks up to 65536 bytes and a
   SHA-256 per chunk. After a lost response, use v7_resume_transfer.
4. v7_verify_transfer: compare whole-file size and SHA-256 and obtain a manifest.
5. v7_csv_reference: compute amount and vat totals from a synthetic CSV.
6. v7_triple_verification: compare caller-supplied model totals against Python.
   This action does not authenticate or obtain either model's response.
7. v7_prepare_review: provide independent ChatGPT totals before requesting a browser approval. For verified synthetic CSV up to 128 KiB and 4–1000 exact amount,vat numeric rows, prepare two aggregate buckets, with no source rows transmitted.\n8. v7_confirm_review: after the existing one-time browser approval, retrieve the actual provider response and compare its strict decimal totals with Python and the submitted ChatGPT totals. No provider call is performed by this tool. Invalid provider output is unverified.\n9. v7_file_capabilities: list configured native parsers, text aliases, platform and missing Python dependencies.\n10. v7_analyze_file: use the existing isolated Linux worker for verified synthetic staged files. Native parsers retain their existing limits (1, 5, or 10 MiB depending on approved flags); source/configuration aliases are UTF-8 text previews only, never executed. Media dependencies are not probed by the capability report.\n11. v7_release_transfer: delete staging data when done.

No original bytes are sent to Claude. Existing provider preview and separate browser
approval remain unchanged. No patient or confidential content is authorized.
All staging is temporary, process-local, and restricted to a 32 MiB global budget,
eight transfers and a 600-second inactivity expiry, pruned on subsequent requests.
A process restart loses transfer state. General file analysis, real dual-model
delivery, installed Windows registration, persistence, production security review,
and deployment are separate outstanding work.

## Verification

From the repository root:

    python -m unittest -v test_v7_mcp_adapter test_v7_transfer test_v7_verification test_v7_file_engine test_cloud_private test_cloud_preview test_cloud_files

The development test run passed 44 tests using Python 3.12 and synthetic fixtures.
The staged MCP path tested 23 native baseline formats and 19 text-only aliases, and a 2,240,000-byte chunked transfer (staging succeeds; the baseline 1 MiB parser limit still applies). The media/OCR extensions and native Windows worker were not tested. Existing provider tests mock external responses; no live Claude request was made.
