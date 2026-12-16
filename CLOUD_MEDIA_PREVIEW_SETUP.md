# Ask Claude 6 Cloud — Preview 6 candidate
No deployment or service configuration change is requested until independent authorized security/dependency review approves this exact branch and scope. Existing cloud and Windows connectors remain independent.

## What changes
- Existing 21 private MCP tools, same nine public demo tools. New optional feature gate: CLOUD_MEDIA_PREVIEW=approved; default off. When off, existing 23 synthetic formats/1 MiB remain.
- When approved: 31 suffixes (previous 23 + MP3, M4A, AAC, FLAC, OGG, MP4, MOV, WEBM), upload cap 5 MiB (inline remains 96 KiB). One-use browser upload continues to require existing Basic authentication, CSRF and synthetic attestation; one simultaneous file body read and parsing worker. 10-minute temporary summary, no raw persistence.
- Tesseract offline English/Arabic image OCR, first frame; up to two PDF pages with no extracted text; native PDFium renderer capped at 1400 pixels on longest side. OCR output is approximate and may be empty or contain errors.
- Whisper.cpp quantized multilingual tiny model on CPU: first 10 seconds of audio, not medical transcription; errors/hallucinations possible, especially Arabic. No external provider call or runtime model download. FFmpeg forced format and pipe-only input; video reports up to four sampled 160x90 frames every 3 seconds, RGB statistics/motion and audio transcription if present. Not semantic scene recognition, full video analysis, or guaranteed support for every codec/container (e.g. MP4 may require fast-start metadata). Unsupported or over-budget media fail closed.
- 20 CPU seconds, 28 wall seconds, 768 MiB *virtual address space* (not actual RAM) for approved worker, plus ~300 MiB resident-memory process-tree watchdog (best effort, not a hard cgroup guarantee). No parallel parse worker. Existing free instance may still reject large/complex files or restart; test memory and latency before activating; do not increase paid resources. Local sample Whisper used ~142 MB peak RSS and produced an approximate transcript, not word-perfect.
- Model assets are downloaded at build only from public official project resources and fixed SHA-256 verified. Dependencies pinned; reviewed wheels only. Do not bypass a missing wheel, hash mismatch, dependency vulnerability review or memory error. No API key is passed to worker. Actual native parser sandbox/host isolation and regulatory approval distinct; synthetic files only, no patient, employee, business or real personal data.
- Claude review remains separate, exact browser approval and aggregate metrics whitelist only; no raw files or OCR/transcript text sent.

## Proposed Render build (after reviewer approval)
Keep current free service and existing start command. First keep CLOUD_MEDIA_PREVIEW unset/disabled. Set build command:
```
python -m pip install --only-binary=:all: -r requirements-media.txt && python prepare_media_assets.py && CLOUD_FILE_PREVIEW=disabled CLOUD_MEDIA_PREVIEW=disabled python -m unittest -v test_cloud_preview test_cloud_private test_cloud_tunnel test_cloud_files test_cloud_media
```
Tests explicitly enable feature within test_cloud_media. Only after build/live/health verification set CLOUD_MEDIA_PREVIEW=approved, preserving all unrelated keys. Confirm 31 formats, test all 8 added formats via private MCP, OCR and transcription with synthetic data, and 401 without auth. Monitor memory, CPU and readiness after media; no paid plan change. If errors, leave gate disabled. Verify no more than included pipeline usage. No credential, paid service, or security bypass.

## Device test
The native iPhone attachment does not automatically pass bytes to this MCP server. Via a new conversation on iPhone, request file_upload_start(synthetic=true), open the resulting authenticated browser form within 10 minutes, select a synthetic fixture from Files, check synthetic consent, and upload. Return to ChatGPT and request file_analysis_result with the reference. Never share credentials in chat. Actual device test requires the user on their physical iPhone; browser cloud is not evidence of that device.

Sources: https://github.com/tesseract-ocr/tessdata_fast/releases/tag/4.1.0 ; https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-tiny-q5_1.bin ; https://github.com/absadiki/pywhispercpp ; https://pypi.org/project/tesserocr/ ; https://pypi.org/project/imageio-ffmpeg/ ; https://render.com/docs/free
