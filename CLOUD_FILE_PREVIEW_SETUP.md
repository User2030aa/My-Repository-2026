# Cloud file analysis — synthetic preview (release candidate)

This update is **disabled by default**. It adds five private MCP tools to the existing 16 (21 total only when enabled). The current public nine-tool synthetic MCP endpoint and Windows integration remain unchanged.

## Scope
- Supported suffixes: CSV, TSV, TXT, MD, JSON, XML, XLSX, XLS, DOCX, PPTX, ODT, ODS, ODP, PDF, PNG, JPG, JPEG, WEBP, GIF, BMP, TIF, TIFF, WAV.
- CSV and spreadsheets: bounded row/cell counts and numeric-column sums. XLSX cached numbers are used; formulas are never run. ODS reports materialized element counts, not full spreadsheet formula data.
- Word, presentations, textual PDF, structured JSON and XML: limited extraction and structure; excerpts capped. No OCR for scanned PDFs or images. Images report dimensions/frames and first-frame RGB averages; WAV reports technical metadata, not transcript. No video, MP3, legacy DOC/PPT, macros, archive uploads or encrypted files.
- File uploads are only for **synthetic test files**. A user checkbox attests that files contain no private data; the service cannot prove a file is synthetic or anonymized. No patient, employee, insurance, confidential business, or real personal data.
- Browser upload size ≤ 1 MiB; inline base64 ≤ 96 KiB; temporary results in memory for 10 minutes, lost on restart. Synthetic source bytes go to Render; no raw source bytes persist or go to Claude. A short-lived summary may contain extracted synthetic text and column labels inside the private ChatGPT tool response. The optional Claude review tool whitelists numeric structural metadata only, no excerpt, original file, filenames, or hash.
- Parsing in a separate Linux process with bounded CPU, wall time, address space, concurrent workers, input/output, ZIP entry count and expanded size. XML entity declarations, Office macros/embedded objects/external relationships rejected. Worker receives bytes on stdin, no cloud keys. This is a defense-in-depth prototype, **not** a malware scanner, compliance certification, or production sandbox.

## Activation gates
1. Authorized independent security and dependency review must approve this branch, including pinned package versions, dependency vulnerability scan and Render Python compatibility. No production files.
2. Existing Render service stays free. Build command:
   `python -m pip install --only-binary=:all: -r requirements-files.txt && python -m unittest -v test_cloud_preview test_cloud_private test_cloud_tunnel test_cloud_files`.
   If a verified wheel is unavailable, stop the deployment; do not silently compile packages, downgrade, or bypass supply-chain review. Build verification is required on Render; local success does not prove compatibility. Check free instance memory, latency, and build output.
3. Leave `CLOUD_FILE_PREVIEW` unset/disabled until the deployment and reviewer approval are confirmed. Then set it to `approved` and deploy with existing private loopback/tunnel controls. No change to local configuration or Claude API billing.
4. Refresh the private plugin's discovered catalog; verify 21 tools. Use `file_capabilities`, then `file_upload_start(synthetic=true)` for a one-time browser upload. Authenticate using existing demo login and tick synthetic consent. `file_analysis_result(file_ref)` returns the bounded analysis. Inline tool accepts only synthetic base64 ≤ 96 KiB; ChatGPT attachment paths/Library IDs are not file contents and are not accessible to Render automatically.
5. Optional `file_preview_claude(file_ref)` prepares a review using aggregate structural metrics only. Existing exact browser approval must be used to send it. No automatic external calls and no new subscription/credit.

## Checks
`python -m unittest -v test_cloud_preview test_cloud_private test_cloud_tunnel test_cloud_files` ran 31 tests locally; file tests exercised each of 23 accepted suffixes with synthetic fixtures and checked malformed/active content rejection, feature gating, upload authentication and one-use token, and metadata-only Claude preview. Additional locally generated conventional XLSX/DOCX/PPTX files parsed successfully. This branch has not been deployed or tested via ChatGPT mobile, or audited independently.

References: https://pypi.org/project/pypdf/6.21.4/ ; https://pypi.org/project/Pillow/13.0.0/ ; https://pypi.org/project/xlrd/2.0.1/ ; https://render.com/docs/free
