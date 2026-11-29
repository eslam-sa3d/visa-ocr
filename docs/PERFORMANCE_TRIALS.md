# Performance trials for a public API (CPU only)

These are the levers from the OpenShift solution verification, section 5. Each needs measuring on the target CPU model,
with real photos, before it is used. None of them is on by default. Run `tools/accuracy_gate.py` and the real-photo run
(`tools/read_folder.py`, `tools/accuracy_real.py`) before and after each trial: a trial that changes any status, any
check-digit result or the number of silent wrong reads is not taken, whatever it gains in speed.

Whether any of this is needed depends on the response-time target (p95) the programme sets. With a target of several
seconds, scaling the workers (KEDA on queue depth) is enough: the queue wait goes away and the response time is the read
time. Only a target tighter than about 5 s p95 needs the work below.

| Lever | Switch | State | How to try it |
|---|---|---|---|
| Thread cap for RapidOCR's ONNX Runtime | `RAPIDOCR_THREADS` (default: the reader's share of the cores) | **On** | Nothing to do. On a large node, check CPU throttling of the worker pods (`container_cpu_cfs_throttled_periods_total`) stays near zero. |
| oneDNN kernels for PaddleOCR (AVX-512, VNNI) | `PADDLE_MKLDNN=1` | Off | oneDNN crashed on some x86 CPU builds with these models during development. On the target Xeons: run the accuracy gate and 200 real photos with `PADDLE_MKLDNN=1`, watch for crashes in the worker log, compare read times (`visa_ocr_read_seconds`). |
| INT8 ONNX models for the second reader | none yet | Not built | Needs quantised copies of the RapidOCR models, checked against the golden set. Plan it with the RapidOCR upgrade below. |
| Passport quick path | `OCR_FAST_FIRST_SECONDS` (default 3) | **On** | The Tesseract + RapidOCR pair reads the MRZ first; when both give the same lines and every check digit passes, the answer is taken without the full-page read. Lower or raise it from the real-photo run. |
| Hard limit per read | `OCR_DEADLINE_SECONDS` | Off | `tools/suggest_deadline.py` on the target server with real photos. A lower limit sends more readings to review. |
| Portal sends `doc_type_hint` | form field | Built in | Skips the MRZ search on card fronts. Portal change. |
| Long poll instead of polling | `GET /v1/jobs/{id}?wait=20` | **Built** | Removes the polling delay and most of the polling traffic. Portal change. |
| One reader stack less | measure first | Not changed | Measure what each reader adds: from `readers` and `fieldStatus` in the results of a real-photo run, count the decisions where the second reader changed the outcome (agreement that confirmed a field, a disagreement that sent it to review). Keep the second reader only where it changes decisions. |

## RapidOCR upgrade (verification finding S13)

`rapidocr-onnxruntime` is pinned at 1.2.3. The project has moved to the `rapidocr` 3.x packages, with a different API and
different bundled models. Plan:

1. In a branch, wrap the 3.x API behind the same `RapidOcrEngine` interface (`app/engines/rapid_ocr.py`).
2. Run the accuracy gate, the full test suite and the real-photo run; compare per field with the 1.2.3 results.
3. Take it only when no status, check-digit result or silent-wrong count gets worse; record the comparison in
   `docs/GO_LIVE_RECORD.md`.

**Trial, 29 Nov 2026:** `rapidocr-onnxruntime` 1.4.4 (the last release of the package line in use; it bundles PP-OCRv4
models and needs Python below 3.13) against 1.2.3, same machine, Python 3.12, `tools/accuracy_gate.py --n 2`: 1.2.3 read
90.0% of the 40 generated documents fully correct at a median of 3.2 s; 1.4.4 read 87.5% at 4.6 s; neither had a silent
wrong read. The adapter now accepts the result shapes of both versions (and caps both versions' threads), so a later trial
needs no code change, but 1.4.4 is not taken: it is less accurate and slower here. `rapidocr` 3.10 (the current line) bundles
its default models (PP-OCRv6 small) in the wheel and works offline. Through the same adapter it read 90.0% fully correct at a
median of 3.2 s, the same as 1.2.3 on these generated documents, with no silent wrong read.

**To take 3.10:** run the real-photo comparison on the development Mac first (generated documents do not show the real
error rate): read the test folder once with 1.2.3 and once with 3.10 (`tools/read_folder.py`, two output folders), compare
statuses, check-digit results and accepted counts with `tools/accuracy_real.py`, and take it only if nothing gets worse. Then
replace `rapidocr-onnxruntime==1.2.3` with `rapidocr==3.10.0` in `requirements.txt` and `requirements-lite.txt`, regenerate
both lock files with hashes (`pip-compile --generate-hashes`), and rebuild.

Until then, rebuild the image every month (`tools/build_release.sh`), so the base image and PDFium (pypdfium2) security
fixes are picked up, and run `pip-audit` (in CI on every change).
