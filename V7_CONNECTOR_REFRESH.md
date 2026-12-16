# V7 connector discovery and acceptance

The private cloud MCP server is updated independently of the ChatGPT app's tool
catalogue. Existing V6 tool definitions may remain visible even if bridge_status
reports V7. Do not delete a working app or expose a new public endpoint.

## Refresh the existing custom MCP connection

After the intended Render deploy is live, open the existing private app's details
in ChatGPT Plugins, select Refresh, and confirm the new tools and their schemas.
Start a new conversation, select that app explicitly using @, then repeat the
synthetic acceptance checks. A published plugin may require its own review and
version update instead of the direct custom-connection refresh flow.

Official OpenAI guide:
https://developers.openai.com/plugins/deploy/connect-chatgpt#refresh-metadata

## Acceptance checks

1. Run bridge_status; confirm version, v7_exchange_enabled, v7_tool_count=14
   and v7_self_test.passed. This uses no external provider.
2. Call v7_status and v7_file_capabilities directly; verify enabled scope, chunk
   and parser limits. If these names are not available, tool discovery has not
   been refreshed.
3. Stage a new small synthetic amount,vat CSV with v7_upload_start,
   v7_upload_chunk and v7_verify_transfer. Check the final size/hash.
4. Call v7_csv_reference; compare with independent expected totals.
5. Call v7_analyze_file on a synthetic fixture and ensure external_calls=0.
6. If separately approved public staging is enabled, test public scope only with
   a public/non-confidential fixture. Check that v7_prepare_review rejects it.
7. Release each transfer. Verify that an expired or released reference is rejected.
8. For a live Claude review use only synthetic numeric aggregates and the existing
   one-time browser approval; confirm results afterwards. This can incur API fees.

The local standalone runtime intentionally excludes provider dispatch and remains
synthetic-only. Existing Windows connector software/tunnel registration must be
updated and verified separately. Never disclose tunnel credentials or upload
patient, employee, personal or confidential information.

## Connection recovery (Preview 5)

A terminated tunnel child can restart at most three times, after 5, 15 and 45 seconds. The supervisor reuses the verified binary, never repeats provider requests, and stops on shutdown or an exhausted budget. Invalid archive/configuration remains fail-closed. A running child with pending OAuth or MCP readiness is not forcibly restarted. Check the existing non-secret status endpoint:
https://ask-claude-cloud-preview-2026.onrender.com/cloud-tunnel-status

Render Free can sleep after inactivity. A normal user request to this status page can wake the service; then allow startup time and retry the connector. The supervisor is not an always-on hosting guarantee and it does not resume transfers lost during process restart. Do not generate artificial traffic to evade hosting limits.
