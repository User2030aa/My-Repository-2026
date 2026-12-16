# Ask Claude 6 Cloud — private preview.4

The existing public /mcp remains strictly synthetic and read-only (9 tools).
The optional private MCP listener binds **127.0.0.1:18765** only and exposes 16 tool names matching Ask Claude 6 Local. It is disabled by default. It is not a public HTTP service. Do not map this port publicly or replace the existing public app.

## Activation gates
1. Security reviewer reviews this branch and synthetic-only processing design. Never upload patient data, insurance records, secrets, or identifiers. CSV input is two aligned UTF-8 numeric-only `amount,vat` strings, not Windows file paths. Data/task state is in RAM with 10-minute expiry and is lost on restart.
2. Set up a **separate** OpenAI Secure MCP Tunnel for Cloud, using official tunnel-client Linux release and a restricted runtime credential. Never use the existing local tunnel ID/key. Keep secret configuration in Render dashboard; do not commit or send it in chat.
3. On the existing free Render service, configure `CLOUD_PRIVATE_LOOPBACK=enabled` only when the tunnel is configured to reach `http://127.0.0.1:18765/mcp`. A supervised tunnel-client process must run on the same service/container; the current code does not install it. Verify the official tunnel client health and tool list from ChatGPT. The free instance sleeps; wake the HTTPS health endpoint before trying the tunnel.
4. Browser approval uses the existing authenticated demo login, exact prompt and one-use CSRF reference. `confirm_round` and `review_files` only retrieve results. They cannot send the model request. No model results are fabricated.
5. **Keep `CLOUD_CLAUDE_LIVE` unset** until the owner separately verifies positive existing Anthropic prepaid credit, automatic reload disabled, and no additional charges; the code cannot verify the billing account. Then only after authorized review set `CLOUD_CLAUDE_LIVE=approved` via secret/config UI. Existing API key and model are used. No purchases, no retries. Browser confirmation is required for every exact prompt. No paid calls are made in tests.
6. Register the private tunnel as a separate ChatGPT plugin using official setup, never by selecting no authentication for a public private-data endpoint. Keep current local and public demo connections.

## Limits
- All 16 private names are present; the seven demo tools remain synthetic. The nine counterpart tools implement one synthetic numeric CSV batch, independent estimates, consent preview, review retrieval, and JSON/CSV export. No XLSX/PDF/DOCX, image or real record upload, durable storage, or multi-batch workflow in this release. Live Claude disabled by default.
- `blind_inputs.files` expects actual synthetic CSV strings rather than paths; no remote URL fetching. Only signed subtotals are sent for comparison; approved standalone questions must contain no personal data.
- The public endpoint remains backward compatible. No change to Windows files or tunnel.
- Unit tests: python -m unittest -v test_cloud_preview test_cloud_private. The provider call is mocked in tests; actual live Claude and secure tunnel are unverified.

References: https://developers.openai.com/api/docs/guides/custom-mcp-server ; https://github.com/openai/tunnel-client ; https://render.com/docs/free ; https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage
