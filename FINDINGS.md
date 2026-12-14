# TrueZone OCR: findings and compliance report

Owner: TrueZone. Started 13 December 2026, on 2.2.2 plus the unreleased photo-check changes. Updated each time an item is
fixed: ID, severity, status, fix, evidence.

## Requirements this report checks against

- Fully offline at runtime and in tests.
- Each container: 1 CPU core and 2 GB RAM; every API answers within 5 seconds.
- The same latency for up to 2,000 concurrent users on 4 containers.
- Applicants upload the MRZ side only; no front-side reading for permits or cards.
- Training on collected images only when MOFA, the data owner, allows it: configurable and off by default.

## Baseline (before any change in this review)

Measured 13 December 2026 on the development Mac, one reader process on one thread (`READER_PROCESSES=1`, `JOB_THREADS=1`,
`OMP_NUM_THREADS=1`), PaddleOCR mobile models, Arabic Tesseract data installed. One Apple core is faster than a typical
server core, so the server is expected to be slower than these figures, not faster.

| Measure | Set | Result |
|---|---|---|
| Fields fully correct | 111 generated scenarios (11 document types x 9 photo conditions, 4 negative cases) | 111 of 111 |
| Latency per document, 1 thread | the 107 readable scenarios | median 4.1 s, p95 8.5 s, p99 10.7 s, max 10.8 s |
| Documents over 5 s, 1 thread | the 107 readable scenarios | 16 (15%) |
| Peak memory, one process with every model loaded | same run | 1.93 GB |
| Accepted without a person when the form is sent | 225 real test passports (kept outside the repo), several cores | 94% (190 of 201 with every check digit passing), median 6.3 s, max 23.0 s |
| Unit and API tests | `python -m pytest -q` | 1,115 passed, 25 skipped (after F-04: 1,116) |

The 2.2.2 image is built for linux/amd64. On this Mac (arm64) it runs emulated, so it gives no valid timings. The
container figures must come from the server (see F-01).

## Change log of measured steps

### Step 1 (13 December 2026): MRZ side only on the passport, visa and residence-card endpoints

The 225 real passports were read through the passport endpoint on one thread, as in a one-core container, with
`MRZ_ONLY_ENDPOINTS` off and then on.

| | Before | MRZ only |
|---|---|---|
| Median | 6.5 s | **2.2 s** |
| p95 / p99 / slowest | 19.2 / 21.0 / 22.8 s | 18.8 / 19.7 / 23.2 s |
| Over 5 s | 177 of 225 | **58 of 225** |
| MRZ read | 214 | 214 (one lost, one gained) |
| Every check digit passing | 201 | 194 |
| Accepted without a person when the form is sent | 193 (96% of 201) | 186 (95% of 194) |
| Wrong value accepted without a flag | 0 | 0 |

Without the printed page, the document number has no second copy to confirm it. More numbers are then flagged
`document_number_ambiguous_characters` (the applicant's form clears that flag), and 7 more MRZs keep a repaired check
digit. Kept: the median is three times faster and nothing is silently wrong. The slowest 25% are hard photos that need
the whole-page MRZ search; they are the next step.

### Step 2 (13 December 2026): a 5 s deadline on the MRZ-only endpoints (default from 14 December: `MRZ_ONLY_DEADLINE_SECONDS=5`)

The same 225 passports through the passport endpoint, MRZ only, on one thread.

| | Deadline 20 s (now) | Deadline 5 s | 5 s, searches allowed from 2.5 s left |
|---|---|---|---|
| Median / p95 / slowest | 2.2 / 18.8 / 23.2 s | **1.8 / 3.1 / 4.5 s** | 2.1 / 8.0 / 13.8 s |
| Over 5 s | 58 | **0** | 24 |
| MRZ read | 214 | 182 | 195 |
| Asked to retake (MRZ not found) | 8 | 38 | 26 |
| Accepted without a person when the form is sent | 186 | 151 | 166 |
| Wrong value accepted without a flag | 0 | 0 | 0 |

`RESPONSE_DEADLINE_SECONDS=5` meets the limit for every passport, at the cost of 30 more retakes (13% of passports). Letting
the whole-page MRZ search start with less time left recovers about half of those, but breaks the limit: once started, a
search runs to its end (up to 10 s). See F-12.

### Step 3 (14 December 2026): start a slow search only when it fits (tried, not kept)

Each slow stage on the MRZ-only endpoints (quick look, whole-page search, second pair, last search, second opinion) was
made to start only when its recent 90th-percentile time fitted in the time left, and the page read was limited to boxes
shaped like MRZ lines. On the same 225 passports, one thread, 5 s deadline:

| | 5 s deadline (step 2) | Step 3 |
|---|---|---|
| MRZ read | 182 | 182 |
| Every check digit passing | 159 | 160 |
| Median / p95 / slowest | 1.8 / 3.1 / 4.5 s | 1.9 / 3.6 / 12.2 s |
| Over 5 s | 0 | 4 |

There was no gain, so the change was reverted. On one core the MRZ strip read alone takes 2 to 3 s (6 s on the worst
photos), so a 5 s answer leaves no room for any slower search. The 4 late answers came from the strip read itself and from
the parallel early page read, which no gate covers. Making the strip read stop at the deadline is the remaining part of
F-12.

### Step 4 (14 December 2026): two threads instead of one (measurement only, no code change)

The same 225 passports, 5 s deadline, with `JOB_THREADS`, `OMP_NUM_THREADS`, `PADDLE_CPU_THREADS` and
`RAPIDOCR_THREADS` set to 2 instead of 1:

| | One thread | Two threads |
|---|---|---|
| MRZ read | 182 | 182 |
| Every check digit passing | 159 | 159 |
| Accepted with the applicant's form | 151 (94%) | 151 (94%) |
| Not read (retake) | 43 | 43 |
| Median / p95 / slowest | 1.76 / 3.09 / 4.48 s | 1.77 / 3.15 / 4.50 s |
| Over 5 s | 0 | 0 |

A second thread neither speeds up a single answer nor reads more passports. The MRZ strip read handles one small image
at a time, so it does not use the extra thread, and the same stages fit before the deadline. A 2-core container helps
throughput (two requests at once), not the latency or accuracy of one request. Recovering the 43 retakes within 5 s needs a
faster MRZ strip model, not more cores. Measured on a laptop with other load; the server-side load test remains the
figure for capacity.

### Step 5 (14 December 2026): the golden set and its gate (F-06)

90 generated documents, frozen in `golden/` with their values: passports, visa stickers (MRV-A, MRV-B) and residence cards
(TD1, TD2), each in 9 image conditions (clean, two rotations, blur, noise, low resolution, low contrast, glare, shear). Visas
and cards come from UK, US and Schengen issuers only, as their endpoints require. First baseline (this laptop, default
settings, 5 s deadline):

| | Result |
|---|---|
| Documents fully correct | 79 of 90 (87.8%) |
| Not read (retake) | 10, all of them the low-contrast images |
| False accepts (wrong field accepted without review) | 0 |
| Character error rate, all fields | 11.5% (almost all of it the 10 unread documents) |
| Per-field accuracy | 87.8% to 88.9% |
| Median / slowest | 0.65 / 3.35 s |

The gate (`tools/golden_gate.py`, run in CI) fails on any false accept, on more than 2 documents fewer fully correct or more
not read, on a field 3 points less accurate, or on a CER 0.5 points higher. The set is generated, so it guards against
regressions; it is not an accuracy claim on real documents. The baseline was recorded on arm64 macOS: if the CI machine
reads differently, record its baseline from the first CI run (`--update-baseline`) and say so in the commit.

### Step 6 (14 December 2026): faint photos with sharp print are read

All 10 unread golden documents were the low-contrast images. The clarity check refused them before any reading (overall
contrast about 10 against a limit of 12), though the MRZ print was crisp (sharpness about 240; soft is below 60). A faint
photo is now refused only when it is also soft; faint but sharp is a doubt and is read. New baseline:

| | Step 5 | Step 6 |
|---|---|---|
| Documents fully correct | 79 of 90 | 89 of 90 |
| Not read | 10 | 0 |
| False accepts | 0 | 0 |
| Character error rate | 11.5% | 0.04% |
| Median / slowest | 0.65 / 3.35 s | 0.68 / 2.69 s |

The one remaining error is a given name on a passport, sent to review (not accepted).

### Step 7 (14 December 2026): the strip read and the early page read stop at the deadline (F-12)

The MRZ strip read checks the clock before each further step (the rows read turned over, Tesseract on the rows, the sideways
try) and starts it only when it ends before the answer is due, judged by what the same step cost on this upload. The early
page read beside the quick look is waited for only until the deadline; the page read after an unconfirmed strip reading is
skipped when less than `PAGE_READ_SECONDS` is left. Same 225 passports, one thread:

| | 5 s, before | 5 s, with the stops | 3 s, with the stops |
|---|---|---|---|
| MRZ read | 182 | 182 | 150 |
| Every check digit passing | 159 | 159 | 130 |
| Accepted with the applicant's form | 151 (94%) | 151 (94%) | 124 (95%) |
| Median / p95 / slowest | 1.76 / 3.09 / 4.48 s | 1.77 / 3.12 / 3.59 s | 1.59 / 1.95 / 3.49 s |
| Over the deadline | 0 | 0 | 1 (3.49 s, the first upload, models still loading) |
| Strip read stopped at the deadline | - | 0 | 17 |

At 5 s nothing is lost and no stop was needed on a quiet machine; the stops guard a loaded server, where earlier runs answered
in 6 to 12 s. The 3 s run shows them working: answers end on time and the strip's reading is kept, a retake otherwise. A
dropped early read finishes in its thread, so on one core it can slow the next upload a little.

### Step 8 (14 December 2026): memory (F-03)

Measured in one reader process, one core: PaddleOCR loaded is about 0.9 GB; the Tesseract + RapidOCR pair adds about 0.7 GB
(1.1 GB at its peak) although it answered none of the 225 passports on the passport endpoint; PaddlePaddle and ONNX Runtime
kept the largest buffers they had ever needed, so memory between uploads stayed at 1.2 to 1.9 GB. Three changes:

- Start-up loads PaddleOCR only; the pair loads on the first upload that needs it, mainly the documents endpoint
  (`WARM_UP_PAIR=1` restores the old start-up).
- RapidOCR's ONNX Runtime sessions keep no memory arena and plan no memory patterns.
- PaddlePaddle uses the system allocator (`FLAGS_use_system_allocator=1`, set by default; 0 restores its pool).

| | Before | After |
|---|---|---|
| 225 passports, passport endpoint: peak (`/usr/bin/time -l`) | 1.93 GB | 0.92 GB |
| Passport, visa and residence-card endpoints after warm-up and 130 uploads: peak | 1.86 GB | 1.02 GB |
| Documents endpoint, 12 passports: highest peak | 2.31 GB | 1.82 GB |
| Documents endpoint: memory between uploads | 1.1 to 1.9 GB | 0.4 to 1.1 GB |
| 225 passports: read / every check digit passing / accepted with form | 182 / 159 / 151 | 182 / 159 / 151 |
| 225 passports: median / p95 / slowest, over 5 s | 1.76 / 3.09 / 4.48 s, 0 | 1.76 / 3.0 / 3.71 s, 0 |
| Golden set | 89 of 90, gate passes | 89 of 90, gate passes |

On the MRZ endpoints a 2 GB container now has room for its peak with half to spare. The documents endpoint still nears 2 GB
on its worst page (Arabic page read and the pair together). Measured on macOS: the figures in the 2 GB Linux container, and
memory growth over 1,000 uploads, are still to be measured there.

## Findings

Severity: Critical blocks a stated requirement; High is a defect or a gap with real impact; Medium should be fixed before
go-live; Low is a clean-up.

| ID | Severity | Finding | Status | Fix / next step | Evidence |
|---|---|---|---|---|---|
| F-01 | Critical | **The 5 s limit is not met.** On one thread, 15% of the generated documents take more than 5 s (p95 8.5 s). Real passports take a median of 6.3 s even on several cores. The service's own deadline is 20 s (`RESPONSE_DEADLINE_SECONDS`). | Open | Measure p50/p95/p99 in a 1 core / 2 GB container on the target servers (`tools/load_test.py`). Then cut work per document in this order: the MRZ strip only on the passport and permit endpoints, no page-text and Arabic reading on the time-critical path, one recogniser instead of the ensemble, a quantised recogniser. Each step is measured against this baseline. | Baseline table; `scenarios/report.json` of the run |
| F-02 | Critical | **2,000 concurrent users on 4 one-core containers cannot each get an answer within 5 s.** One container reads about one document every 4 s, so 4 containers read about 1 document a second. 2,000 users sending at once would wait in a queue for many minutes. | Open: needs a business figure | Agree the peak *arrival rate* (uploads per second), not concurrent sessions, and size the servers from it: at 4 s a document, each upload per second needs about 4 cores. The service already answers `busy` instead of timing out when the queue is full (`MAX_PENDING_JOBS`). | Throughput from the baseline latency |
| F-03 | High | **Memory sits at the 2 GB limit.** One process with PaddleOCR, Tesseract, RapidOCR and the face models peaks at 1.93 GB, so under 2 GB a second reader process cannot run. A larger upload, or memory fragmentation over time, risks the container being killed. | Partly fixed (14 Dec 2026, step 8) | Done: start-up loads PaddleOCR only, no ONNX arena, PaddlePaddle on the system allocator: peak 1.93 to 0.92 GB on the passport endpoint. Open: measure in the 2 GB Linux container and over 1,000 uploads; the documents endpoint still peaks at 1.8 GB. | `/usr/bin/time -l` on the baseline run |
| F-04 | High | **A missing Arabic language pack fails silently.** When Tesseract lacks `ara`, Arabic reading is skipped without any warning, and every Saudi Iqama answers `mrz_not_found`. This happened on the development Mac. `/readyz` stays ready. | **Fixed** (13 Dec 2026) | `/readyz` answers 503 `not_ready` naming the missing pack (`TESSERACT_TEXT_LANGS`, default `ara+eng`), and the reason goes to the service log. Checked every 60 s. | Test `test_readyz_is_not_ready_when_a_text_language_pack_is_missing`; on this Mac, without `ara`: 503 "Tesseract language data missing: ara"; with it: 200 |
| F-05 | High (partly fixed, step 1) | **The scope differs from the requirement.** The service also reads card fronts, the printed page and Arabic text, while the requirement is the MRZ side only. This costs time (F-01) and widens what is processed. | Open: needs confirmation | Assumption: keep the per-family endpoints and make reading the MRZ only the rule on the passport, visa and permit endpoints. Front-side reading becomes a setting that is off by default. | `app/pipeline.py`, `app/visual_zone.py`, `app/permits.py` |
| F-06 | High | **Accuracy is not measured against confirmed values.** The real-passport figure is an acceptance rate, not CER or per-field accuracy. No held-out set has values confirmed by a person. | Partly fixed (14 Dec 2026) | Done: a frozen golden set of 90 generated documents in `golden/` (5 MRZ formats x 9 image conditions x 2), each read on its own endpoint; CER, per-field accuracy, exact match and false accepts are scored (`tools/golden_gate.py`), and CI fails on any false accept or a drop from `golden/baseline.json`. Open: a real set with values confirmed by a person (`tools/accuracy_real.py`, `labels.json`), kept outside the repository. | `golden/baseline.json`, `tests/test_golden_set.py` |
| F-07 | Medium | Earlier commits on GitHub carry tool attribution lines in their messages. The unpushed commits were cleaned. | Partly fixed | Removing them from the pushed history needs a rewrite and a force-push of `main` and its tags. The owner decides. | `git log --format=%B` |
| F-08 | Medium | The photo-check limits come from 16 photos. The head-turn limit (0.045) is close to the straightest-looking good photo (0.032). | Open | Calibrate with at least 50 good photos and 10 or more per fault (`tools/calibrate_photos.py`). | 13 Dec 2026 calibration run |
| F-09 | Medium | The image is 2.79 GB and built for amd64 only. | Open | Check the server's CPU type. Trim build-only packages and unused model files. | `docker images` |
| F-12 | High | **The deadline is not a hard limit.** A whole-page MRZ search that starts in time runs to its end, so an answer can come 3 s (deadline 20 s) to 9 s (deadline 5 s) late. | Fixed (14 Dec 2026, step 7) | Make the slow searches stop at the deadline (check the time between detection boxes and between recogniser batches) and answer with what was read, or a retake. Then the 2.5 s start point in step 2 can keep most of its extra reads within 5 s. | Step 2 table: 24 over 5 s, slowest 13.8 s |
| F-13 | High | **The release image had no PaddleOCR models.** The release build fetched only the face models, so every image up to 2.2.2 read with the Tesseract + RapidOCR pair ("engine: ensemble" in its build record), although the README lists PaddleOCR. Every figure in this review was measured with PaddleOCR. | Fixed (2.2.4; the 2.2.3 package was built with the models copied in by hand) | The build fetches the PaddleOCR models and stops unless each matches the SHA-256 now kept in `models/manifest.json`; an image without PaddleOCR loads the pair at start-up. | `release/BUILD_INFO.txt` (2.2.2: engine ensemble; 2.2.3: paddle-ocr) |
| F-10 | Low | Training on collected images is off by default (`TRAINING_STORE_DIR` unset). Images are kept only with the applicant's consent, corrections need a signed approval, and a new model must pass the accuracy gate. | Compliant | Document in the user manual that enabling it is MOFA's decision. | `app/training_store.py`, `tools/accuracy_gate.py` |
| F-11 | Low | Upload limits are in place: 4 files, 10 MB each, 40 million pixels, aspect ratio 20, 2 PDF pages, a JSON body limit, and per-key queue limits. | Compliant | Covered by the existing hardening tests. | `app/config.py`, `tests/test_hardening.py` |

## Plan for the rest of the review

1. ~~Fix F-04 with a test.~~ Done.
2. Measure F-01 and F-03 in a real 1 core / 2 GB container on the server's CPU type.
3. Take the speed steps in F-01 one at a time. Each step is kept only if the 111 scenarios still pass and the real-passport
   acceptance rate does not drop.
4. Freeze the golden set and the CI gate (F-06).
5. Close the business decisions: F-02 (arrival rate), F-05 (scope) and F-07 (history rewrite).
