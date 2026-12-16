# V7 Local Preview — Windows / Linux

This is a separate, no-provider, loopback-only MCP test runtime. It does not replace
the existing Windows Claude integration and does not open or configure a tunnel.
No raw user files or credentials are sent externally. Only synthetic fixtures are authorized.

## Windows (from a checked-out copy of this repository)

1. Install or use an existing Python 3.12 interpreter. No paid service is required.
2. Run `py -3.12 v7_local.py --self-test`, then `py -3.12 v7_local.py --port 18765`.
   Alternatively open PowerShell in the repository and run `./Start-V7-Local.ps1`
   under your existing execution policy.
3. Check `http://127.0.0.1:18765/healthz`. The MCP endpoint is
   `http://127.0.0.1:18765/mcp`.
4. Register/refresh the MCP tools using your existing approved OpenAI Secure Tunnel
   configuration. Use a separate authorized tunnel/connector if needed. Never share
   control-plane credentials or expose the loopback port directly to the internet.
   The legacy Ask Claude 6 Local tool catalogue is not automatically updated by this code.

If the port is occupied, choose another loopback port and configure the approved
connector accordingly. Do not stop or overwrite a working legacy installation.
Host validation accepts localhost or 127.0.0.1 only; tunnel URL/Host behavior must
be verified before declaring connectivity.

## Scope

The Windows-native runtime supports the staging, integrity, CSV totals, and
caller-supplied reconciliation tools. The existing isolated multi-format analysis
worker intentionally requires Linux. Use an appropriately configured Linux or WSL
environment for bounded file previews, with the reviewed dependencies and assets.
Actual Windows execution, desktop setup, and tunnel registration are not verified
in this release; local HTTP tests were run on Linux.

The live Claude aggregate review and explicit approval flow remain on the separate
private Render service. There is no paid-provider dispatch tool in this local MCP.

## Local verification

    python -m unittest -v test_v7_local
    python v7_local.py --self-test

The local synthetic loopback test exercises discovery, blocked foreign Host/Origin,
blocked provider dispatch, verified file chunks, numeric totals, and zero network calls.
