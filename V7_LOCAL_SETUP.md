# V7 Local Preview — Windows / Linux

This is a separate, no-provider, loopback-only MCP test runtime. It does not replace
the existing Windows Claude integration and does not open or configure a tunnel.
No raw user files or credentials are sent externally. Only synthetic fixtures are authorized.

## Windows one-click install (from the trusted ZIP or repository)

Extract the package and double-click Install-AskClaude7.cmd. Python 3.12 must already be available. The installer verifies the provided package hashes if present, copies only explicitly listed runtime files to %LOCALAPPDATA%\\AskClaude7\\7.0.0-local-preview.5, verifies copied bytes, runs the synthetic self-test, and starts the loopback MCP. It refuses to overwrite a changed existing installation and does not install a tunnel, configure credentials, request elevation, or modify firewall settings. Use Start-AskClaude7.cmd in the installed folder to start again. If the port is busy, stop only the new process or choose another port via install_v7_local.py --start --port PORT; do not stop the existing legacy integration.

## Windows (manual launch from a checked-out copy of this repository)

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

Windows-native local preview.3 supports verified synthetic UTF-8 text, Markdown, CSV, TSV and source-text aliases using the same staged streaming worker up to 32 MiB. It uses bounded buffers, table limits, one worker at a time, and a 22-second parent timeout; POSIX OS memory/CPU limits are not available on Windows. No binary or compressed document, PDF, image, audio or video parser is exposed in the Windows route. Use Linux/WSL for the broader bounded parser set. See the Windows compatibility workflow for runner results; installing and registering on the user's Windows computer is a separate unverified step.

The live Claude aggregate review and explicit approval flow remain on the separate
private Render service. By default this local MCP has no provider dispatch tool.

## Local Claude reviews (preview.5, off by default)

Start with `python v7_local.py --port 18765 --local-claude` to add four tools:

- `v7_local_claude_prepare(transfer_ref, columns)` stages a totals review of a verified
  synthetic CSV. `columns` lists 1 to 12 numeric columns and defaults to `amount`, `vat`.
- `v7_local_claude_ask(transfer_ref, question)` stages one question about a verified
  synthetic UTF-8 text file, such as a CSV, TSV, Markdown or plain text file.
- `v7_local_claude_result(review_ref, preview_sha256, chatgpt)` returns the status, then
  Claude's answer, or for totals the ChatGPT, Claude and Python totals compared.
- `v7_local_claude_list()` lists open and recent reviews without their content.

Files may be 16 KiB at most. Prepare and ask send nothing. They return `approval_url`.

The approval pages listen on `127.0.0.1:18767`, a separate port the secure tunnel does
not forward. Only the owner, on this computer, can open them. Each page shows the exact
text and its SHA-256, with Approve and Reject buttons. One approval sends that text once.
`http://127.0.0.1:18767/` lists all reviews. Requests expire after 10 minutes, at most 4
are open at once, and Claude Code runs one review at a time.

Options:

- `--open-approval` opens each new approval page in the default browser.
- `--audit-log FILE` appends one JSON line per event: prepared, approved, rejected,
  done, error or expired, with the time, a review prefix and the SHA-256. It never
  records file content, questions or answers.

Approval runs the per-user Claude Code CLI (`%USERPROFILE%\.local\bin\claude.exe`) with
`-p --safe-mode --tools "" --strict-mcp-config --no-session-persistence`, in an empty
temporary folder, with API, tunnel and cloud variables removed from its environment.
It requires a Claude.ai sign-in (`claude auth login`) and uses that subscription, not an
API key. A totals reply counts only as one JSON object with exactly the requested columns.

## Local verification

    python -m unittest -v test_v7_local
    python v7_local.py --self-test

The local synthetic loopback test exercises discovery, blocked foreign Host/Origin,
blocked provider dispatch, verified file chunks, numeric totals, and zero network calls.
