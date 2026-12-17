# V7 Local Preview — Windows / Linux

This is a separate, no-provider, loopback-only MCP test runtime. It does not replace
the existing Windows Claude integration and does not open or configure a tunnel.
No raw user files or credentials are sent externally. Only synthetic fixtures are authorized.

## Windows one-click install (from the trusted ZIP or repository)

Extract the package and double-click Install-AskClaude7.cmd. Python 3.12 must already be available. The installer verifies the provided package hashes if present, copies only explicitly listed runtime files to %LOCALAPPDATA%\\AskClaude7\\7.0.0-local-preview.7, verifies copied bytes, runs the synthetic self-test, and starts the loopback MCP. It refuses to overwrite a changed existing installation and does not install a tunnel, configure credentials, request elevation, or modify firewall settings. Use Start-AskClaude7.cmd in the installed folder to start again. If the port is busy, stop only the new process or choose another port via install_v7_local.py --start --port PORT; do not stop the existing legacy integration.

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

Since preview.6 the local runtime reads verified synthetic files of almost any format,
8 MiB at most. `v7_analyze_file(transfer_ref, format)` picks the reader from the format:

| Formats | What the reader returns |
|---|---|
| txt, md, csv, tsv and source-text aliases | Streaming text and table summary, up to 32 MiB |
| docx, xlsx, xlsm, pptx, odt, ods, odp | Text, paragraphs, slides, sheets, numeric column sums; formulas and macros are never run |
| pdf | Text of text-based PDFs; encrypted PDFs are refused; no OCR |
| json, xml | Structure and an excerpt; XML entities are refused |
| png, jpg, webp, gif, bmp, tif | Size, frames and mean colour; no OCR |
| wav, and with ffprobe installed: mp3, m4a, aac, ogg, opus, flac, wma, mp4, m4v, mov, webm, mkv, avi, wmv, 3gp | Duration, streams, codecs, picture size; nothing is transcribed or decoded |
| zip | The entry list and sizes; nothing is extracted |
| any other format | A generic profile: type signature, size, entropy and printable text |

Each reader runs in a child Python process (`-I`) with a 25-second limit, one at a time.
Every result has `facts`: flat numbers such as rows, pages, sums or duration.
`v7_download_chunk(transfer_ref, offset, length)` reads a verified synthetic transfer back
in base64 chunks of up to 64 KiB, so ChatGPT can download files made on this computer.

The live Claude aggregate review and explicit approval flow remain on the separate
private Render service. By default this local MCP has no provider dispatch tool.

## Local Claude reviews (preview.6, off by default)

Start with `python v7_local.py --port 18765 --local-claude` to add five tools:

- `v7_local_claude_prepare(transfer_ref, columns)` stages a totals review of a verified
  synthetic CSV. `columns` lists 1 to 12 numeric columns and defaults to `amount`, `vat`.
- `v7_local_claude_ask(transfer_ref, question)` stages one question about a verified
  synthetic UTF-8 text file, such as a CSV, TSV, Markdown or plain text file.
- `v7_local_claude_file(transfer_ref, format, question, chatgpt_analysis)` stages a Claude
  analysis of a verified synthetic file of any format above, 8 MiB at most. Claude sees
  only the reader output, never the raw file. With `chatgpt_analysis`, Claude also says
  where it agrees and disagrees with ChatGPT. Claude must report the reader's `facts`.
- `v7_local_claude_result(review_ref, preview_sha256, chatgpt)` returns the status, then
  Claude's answer, or for totals the ChatGPT, Claude and Python totals compared. For a
  file review it returns Claude's analysis, the agree and disagree points, the facts
  compared (pass ChatGPT's facts as `chatgpt` to compare all three), and `report`: a
  Markdown report staged as a transfer that ChatGPT downloads with `v7_download_chunk`.
- `v7_local_claude_list()` lists open and recent reviews without their content.

Totals and ask reviews take files of 16 KiB at most. Prepare, ask and file send nothing. They return `approval_url`.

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

    python -m unittest -v test_v7_local test_v7_local_claude test_v7_local_files
    python v7_local.py --self-test

The local synthetic loopback test exercises discovery, blocked foreign Host/Origin,
blocked provider dispatch, verified file chunks, numeric totals, and zero network calls.



## Preview 7 reliability and optional features

- Numeric CSV/TSV parsing uses the same bounded streaming reader in both runtimes. Numeric columns with missing or invalid cells emit no sum; inspect `numeric_summary_complete` and the row-position examples.
- Typed Excel values are normalized to 15 significant decimal digits before exact Decimal aggregation. The reader does not calculate formulas, expand all ODS repeated cells, or certify the financial meaning of a column. Triple comparison defaults to exact equality (zero tolerance).
- Before a live review, run `py -3.12 v7_local.py --diagnose-claude`. It checks the installed CLI, required flags and subscription sign-in without sending a model prompt. Review errors return fixed categories and never echo raw CLI logs; a new approval is required for any retry.
- Optional synthetic-only restart recovery: add `--resume-local "%LOCALAPPDATA%\AskClaude7\synthetic-staging"` (in cmd.exe; use a private path appropriate to your environment). The dedicated journal retains only synthetic bytes for the normal 600-second TTL, validates committed prefix SHA-256 on reload, and forces final re-verification. Do not point it at a shared folder. Cloud free instances remain ephemeral; after a restart re-stage from original bytes. No approval state is persisted.
- Optional offline media, never enabled automatically: install compatible reviewed dependencies on the owner computer using `py -3.12 -m pip install --only-binary=:all: -r requirements-media.txt`, then `py -3.12 prepare_media_assets.py` from the installed folder. If pinned Windows wheels are unavailable, do not bypass version checks: keep metadata-only mode. Start with `--offline-media`, check capability readiness, and test synthetic fixtures. Model asset checksums are verified on use. This provides bounded OCR, speech and sampled-frame previews, not full media understanding. No provider call is made by these readers.
- Example after installation, using the current trusted folder: `py -3.12 v7_local.py --port 18765 --local-claude --resume-local "%LOCALAPPDATA%\AskClaude7\synthetic-staging" --offline-media`. Stop only the older V7 listener before starting its replacement. Keep the approved tunnel configuration and legacy connector unchanged.
