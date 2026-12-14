# User manual

How to set up, run and use the document reader. For the design see `ARCHITECTURE.md`; for hardware see
`SERVER_SIZING.md`.

Status: supervised pilot. A person should confirm results until the real-specimen accuracy test is done.

## 1. What it reads

| Document | Choose in "Document type" | Notes |
|---|---|---|
| Passport | Passport | All countries, MRZ at the bottom |
| Visa sticker (Schengen, UK, US) | Visa sticker | MRZ on the sticker |
| ID card, residence permit, US green card | ID card / green card | Cards with an MRZ, usually on the back |
| Saudi Iqama, GCC ID cards | Iqama / GCC ID (no MRZ) | Always sent to review |

Not supported: US driving licences and state IDs, old non-standard EU cards, PDFs.

## 2. Set up

### Option A. Docker (recommended)

Build on a machine with internet access, then move the image to the offline server.

```bash
git clone https://github.com/eslam-sa3d/visa-ocr && cd visa-ocr

# Small image: Tesseract + RapidOCR. No model download needed.
docker build --build-arg BASE_IMAGE=python@sha256:<digest> --build-arg VARIANT=lite -t visa-ocr:lite .

# Full image: adds PaddleOCR (needed for self-training). Fetch the models first.
python tools/fetch_models.py
docker build --build-arg BASE_IMAGE=python@sha256:<digest> -t visa-ocr:full .   # release images: tools/build_release.sh

# Move to the offline server
docker save visa-ocr:lite | gzip > visa-ocr-lite.tar.gz      # copy the file across, then:
docker load < visa-ocr-lite.tar.gz
```

### Option B. Without Docker

Needs Python 3.12 and Tesseract with the English and Arabic language packs.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-lite.txt     # or requirements.txt for PaddleOCR
```

For a server with no internet, see `OFFLINE_INSTALL.md` (wheelhouse) and `RUNBOOK_CONNECTED_MACHINE.md` (models).

## 3. Run

### One container (demo or small pilot)

```bash
docker run -d --name visa-ocr -p 443:8443 \
  -e API_KEYS="$(openssl rand -hex 32)" \
  -e OCR_ENGINE=ensemble \
  -e OCR_DEADLINE_SECONDS=1.7 \
  -v /secure/tls:/data/tls:ro \
  visa-ocr:lite
```

- **TLS.** Put `server.crt` and `server.key` in one folder and mount the folder, as above. Do not mount single files:
  if the path is missing, Docker creates a folder with that name and the service stops with a clear error.
  With no certificate, a self-signed one is generated (browsers warn; test only).
- **API key.** The container refuses to start without `API_KEYS`. For a local test only, use `-e ALLOW_ANONYMOUS=1`.
- **Check it.** `curl -k https://localhost/readyz` should answer `{"status":"ready"}`. Without a key that is all it says (and `503` with no reason when not ready; the reasons go to the service log). A key that may list models (role `admin` or `full`, sent as `X-API-Key`) also gets `authEnabled`, `readers`, `faceModels`, `warnings` and, on a `503`, the reasons.

On a Mac, double-click `run_local.command`: it starts the service on port 8080 and opens the test page.

Without Docker: `OCR_ENGINE=ensemble .venv/bin/python -m uvicorn app.main:app --port 8080`, then open
`http://127.0.0.1:8080/ui`. The service does not reload code by itself: restart it after an update.

### Production (several machines)

```bash
# API nodes
docker run -d -p 443:8443 -e API_KEYS=... -e DATABASE_URL=postgresql://user:pass@db/visaocr?sslmode=verify-full&sslrootcert=/etc/visa-ocr/db-ca.crt \
  -e WORKER_THREADS=0 -e MAX_PENDING_JOBS=4000 -e RATE_LIMIT_PER_MIN=0 -e TRUST_PROXY=1 \
  -v /secure/tls:/data/tls:ro visa-ocr:lite

# Worker nodes: one container per worker process, 2 cores each
docker run -d --cpus 2 -e DATABASE_URL=postgresql://user:pass@db/visaocr?sslmode=verify-full&sslrootcert=/etc/visa-ocr/db-ca.crt \
  -e OCR_ENGINE=ensemble -e OCR_DEADLINE_SECONDS=1.7 visa-ocr:lite python -m app.worker
```

Worker counts and server sizes are in `SERVER_SIZING.md`.

## 4. Use the web page

Open `https://<server>/ui`.

1. Drop the photo or scan (JPEG, PNG or PDF, up to 10 MB, up to 4 images; a PDF of up to 2 pages).
2. Choose the document type. "Not sure" works for documents with an MRZ.
3. Optional: enter the declared nationality and the applicant's details. The reader compares them with the document.
4. If the server asks for a key, paste it under "API key".
5. Click **Read document**.

What you see:

| On screen | Meaning |
|---|---|
| Green banner | Every check passed and no field needs a person |
| Amber banner, "Why review is needed" | A person must compare the listed fields with the document |
| "Could not read the document" | The line under the banner gives the real reason and what to do |
| Check digits list | Each ✓ is a field the document's own check digit confirms |
| "OCR digits were corrected" | A look-alike character (O/0, I/1) was fixed and the check digit confirms the fix |

Tips for a good photo: flat, sharp, well lit, no glare, the whole page in frame with the lines of `<<<` fully visible.

## 5. Use the API

```bash
# Upload. The call waits for the reading and answers with the result: no job id, nothing to call afterwards.
curl -k -H "X-API-Key: $KEY" -F files=@passport.jpg -F doc_type_hint=passport \
  -F expected_nationality=EGY https://server/v1/documents/extract
# 200 {"correlationId":"...","status":"done","result":{...},"error":null}
# 504 {"detail":{"code":"timed_out",...}} when the reading took longer than EXTRACT_WAIT_SECONDS (5 s): send it again
```

Main parts of the answer:

| Field | Meaning |
|---|---|
| `status` | `done` or `failed` |
| `result.document` | The fields: `documentNumber`, `surname`, `givenNames`, `nationality`, `birthDate`, `expiryDate`, `sex`, `issuingState`, `checks` |
| `result.document.issuingStateIso`, `nationalityIso` | The ISO 3166-1 alpha-3 code beside the code as printed. `issuingState` and `nationality` follow ICAO Doc 9303, which differs for a few holders: a German passport prints `D` (ISO `DEU`), and `GBD`, `GBN`, `GBO`, `GBP` and `GBS` give `GBR`. Empty where no ISO country exists (`UNO`, `XXA` to `XXC`, `RKS`, `EUE`). Store or compare the ISO field when your system keys on ISO codes |
| `result.mrz` | The MRZ exactly as read: `format` (TD1, TD2, TD3, MRVA, MRVB) and `lines` (2 or 3 strings). Absent for cards without an MRZ |
| `result.needsReview` | `true` when a person must check it |
| `result.flags` | Each problem found: `code`, `severity` (`error` forces review), `message` |
| `result.fieldStatus` | How each unprotected field was verified |
| `result.engine` | Which reader produced the result |
| `error.code`, `error.message` | Why a reading failed |

Form fields for upload: `files` (1 to 4), `doc_type_hint` (`passport`, `visa`, `id_card`, `iqama`, `gcc_id`),
`expected_nationality`, `expected_surname`, `expected_given_names`, `expected_document_number`,
`expected_birth_date`, `expected_expiry_date` (dates as `YYYY-MM-DD`), `expected_sex` (`M`, `F` or `X`: confirms
the MRZ's sex, which no check digit covers; a different one raises `applicant_sex_mismatch`), `expected_name_arabic` (the full name in Arabic
as typed on the form: the same words as the printed Arabic name confirm it (`printed.confirmedBy.nameArabic`); one or
two misread letters per word keep the form's spelling (`printed.corrected.nameArabic: applicantForm`); a different
name raises `applicant_arabic_name_mismatch`, an error when the printed name also matches the MRZ). The upload screen
itself is specified in `CAPTURE_SPEC.md`.

Other endpoints: `POST /v1/mrz/parse` (check MRZ text you already have),
`GET /v1/models`, `GET /healthz`, `GET /readyz`. Full request and response samples are in `API_EXAMPLES.md`.

To test an installation end to end: `read -rs VISA_OCR_API_KEY; export VISA_OCR_API_KEY; python tools/system_test.py --url https://server` (functional and
security checks) and `python tools/perf_test.py --url https://server --phase latency` (the key from `VISA_OCR_API_KEY`, or `--key-file`; never on the command line). Results of the last
run are in `TEST_REPORT.md`.

Results are deleted after 60 minutes (`JOB_TTL_MINUTES`). Store what you need in the portal.

### The four upload endpoints

| Endpoint | For | Answer |
|---|---|---|
| `POST /v1/documents/extract` | Every kind of document: passports, visas, ID cards, Gulf cards, residence-card fronts | A job; the result when it is read |
| `POST /v1/passports/extract` | Passports only, MRZ only. Anything else is turned back (`not_a_passport`, `mrz_not_found`) | A job, same result shape |
| `POST /v1/cards/extract` | Cards with no MRZ only: the printed front of a Gulf ID or of a European, UK or US residence card. No MRZ is searched for. Anything else is turned back (`not_a_card`, `card_not_found`). Always for a person to confirm | A job, same result shape |
| `POST /v1/visas/extract` | UK, US and Schengen visa stickers only. Anything else is turned back (`not_a_visa`) | A job, same result shape |
| `POST /v1/residence-cards/extract` | UK, US and Schengen-area residence cards only, front or MRZ back. Anything else is turned back (`not_a_western_card`) | A job, same result shape |
| `POST /v1/gcc-cards/extract` | Gulf ID and residence cards only. Anything else is turned back (`not_a_gcc_card`) | A job, same result shape |
| `POST /v1/photos/check` | The applicant's personal photo: one face, large enough, centred, sharp, well lit, light plain background | At once, `acceptable` true or false with the reasons |

Examples of each are in `docs/API_EXAMPLES.md`.

## 6. Main settings

| Setting | Default | Purpose |
|---|---|---|
| `API_KEYS` | none | Comma-separated keys. Sent as `X-API-Key` |
| `OCR_ENGINE` | `auto` | `ensemble` (Tesseract + RapidOCR), `paddle-ocr`, or `auto` |
| `OCR_DEADLINE_SECONDS` | 0 | Hard limit per read. 1.7 keeps a read within about 2 seconds |
| `WORK_MAX_SIDE` | 2000 | Photos are reduced to this many pixels on the long side |
| `DATABASE_URL` | none | PostgreSQL queue for several machines |
| `JOB_DB_PATH` | none | SQLite file for one machine (Docker sets `/data/jobs.db`) |
| `MAX_PENDING_JOBS` | 32 | Uploads are refused with "busy" beyond this |
| `RATE_LIMIT_PER_MIN` | 60 | Per client. 0 turns it off |
| `MAX_UPLOAD_BYTES` | 10 MB | Per file (image or PDF) |
| `REVIEW_EVERYTHING` | off (on in `deploy/production/visa-ocr.env`) | `1`: every finished result has `needsReview: true` with the flag `review_everything`, for the supervised pilot. Remove for full go-live after sign-off |
| `MAX_PDF_PAGES` | 2 | Pages a PDF may have; each page counts as one image toward `MAX_FILES` |
| `PDF_DPI` | 300 | Resolution a PDF page with text is drawn at. A scanned page (one image filling the page) is drawn at the scan's own resolution, pixel for pixel |
| `PDF_MAX_SIDE` | 4000 | Longest side of a drawn page, in pixels |
| `PDF_RENDER_SECONDS` | 15 | CPU seconds one PDF may take to draw, in its own process |
| `PDF_RENDER_SLOTS` | 2 | PDFs drawn at once in one process; a pool of their own, apart from the image decodes |
| `PDF_RENDER_PER_CALLER` | 1 | PDFs one caller (key and client address) may have drawing at once; more get 429 `pdf_busy` |
| `DECODE_WAIT_SECONDS` | 30 | How long an upload waits for a decode or PDF slot before 503 `busy` |
| `MAX_LOSSLESS_PIXELS` | 16 000 000 | Pixel cap for PNG and WebP, which can only be decoded whole (JPEG keeps `MAX_IMAGE_PIXELS`) |
| `MAX_JSON_BODY_BYTES` | 16 KB | Body cap for every `/v1` route that is not an upload (`/v1/mrz/parse` among them) |
| `TRUSTED_PROXIES` | (unset) | With `TRUST_PROXY=1`: the proxies (IPs or CIDRs) whose `X-Forwarded-For` is believed. Unset: any peer |
| `PDF_RENDER_MEMORY_MB` | 768 | Memory the PDF drawing process may use |
| `JOB_TTL_MINUTES` | 60 | How long results are kept |
| `READER_PROCESSES` | one per core, 1.6 GB each (0.6 GB kept for the service) | Documents read at the same time. Unset: the service reads the container's own core and memory limits at start-up and starts that many readers (each a separate process with its own copy of the models). `/readyz` shows the number to a key that may list models (role `admin` or `full`). Set a number to force it |
| `READER_MEMORY_GB` | 1.6 | Memory counted for each reader when the number is worked out (measured peak 1.58 GB). 2 CPU / 4 GB gives 2 readers, 4 CPU / 8 GB gives 4 |
| `JOB_THREADS` | the number of readers | Jobs handled at the same time in one container (no PostgreSQL queue) |
| `WARM_UP` | 1 | Load the readers at start-up, so the first upload does not wait for them. 0 = load on the first upload |
| `PADDLE_ONE_LANGUAGE` | 1 | Read each text box in English first and in the other languages only where English scored under `PADDLE_ONE_LANGUAGE_SCORE` (0.95). 0 = every box in every language |
| `OCR_SECOND_CARD_SECONDS` | 3 | Time for the second reading of a card with a missing field (its first pass always runs). 0 = no limit |
| `PAGE_CUT_OFF_RATIO` | 3 | A passport photo with less page above the MRZ than this many times the MRZ's own height is flagged `page_cut_off` (a warning) and the applicant is asked for a better photo. 0 = no check |
| `PAGE_CUT_OFF_BLOCKS` | false | true: a cut-off page also sends the reading to a person, as before |
| `UPLOAD_CLARITY_CHECK` | 1 | Refuse a plainly unusable photo on the upload call itself (HTTP 422). 0 = a job that fails |
| `OCR_TEXT_SECONDS` | 20 | Time limit for reading a card without an MRZ when `OCR_DEADLINE_SECONDS` is 0 |
| `WORKER_POLL_SECONDS` | 0.2 | How often an idle worker checks the PostgreSQL queue |
| `API_DOCS` | off | Set to 1 to serve `/docs` and `/openapi.json` (they need no key; keep off in production) |
| `TESSERACT_LANG`, `TESSERACT_DATA_DIR` | auto | Tesseract model for the MRZ. An OCR-B model is used automatically when `models/tessdata/ocrb_int.traineddata` (or `ocrb.traineddata`) exists; it reads MRZ print much better than the stock English model |
| `OPTIONAL_DATA_REVIEW` | off | Set to 1 to force review when the two readers differ only inside a passport's optional data (personal number) |
| `BAD_KEY_LIMIT_PER_MIN` | 10 | Wrong-key attempts per client. Applies even when `RATE_LIMIT_PER_MIN` is 0 |
| `QUICK_LOOK_PARALLEL` | on with 4+ cores per reader | PaddleOCR reads at the same time as the quick look instead of after it. |
| `MRZ_ONLY_NON_ARAB` | 1 | A document of a state that is not an Arab one is answered from the MRZ alone when two readers agree on it in full; its page is not read and no printed fields are returned for it. `0`: always read the page. |
| `ARABIC_ONLY_WHEN_NEEDED` | 1 | The Arabic recogniser is not run once the MRZ shows a state that is not an Arab one. |
| `PRINTED_FIELDS_SCOPE` | `all` | Which documents get the fields printed outside the MRZ. `all` (default since 7 Dec 2026): every document, as requirement 1.1 lists (issue date, place of issue); the issue date is also returned as `document.issueDate` (empty when not read; `issueDateSource: printed page` for a passport or visa). `arab`: only passports and visas of Arab states get their printed details; every other document is answered from its MRZ alone (`printed.scope: mrz_only`), 1 to 3 s faster. A field made mandatory with `PRINTED_FIELDS_REQUIRED` is always looked for |
| `ARABIC_PRINTED_FIELDS` | 1 | Passports of Arab states: read the page in Arabic too when the readers gave no Arabic text, so `printed.fields` carries the Arabic values (`placeOfBirthArabic`, `motherNameArabic`, ...). `0` turns it off |
| `ARABIC_SECOND_READER` | 1 | Arab-state documents: an Arabic value that the known-value lists or the MRZ name do not support is read again with Tesseract's Arabic model, and the better-supported reading is kept. Known places, professions and military status are put right when one or two letters were misread, and the Arabic name is compared with the MRZ name (`arabic_name_differs_from_mrz` when fewer than half its words match). What was changed is named in `printed.corrected` (field and way, never a value). `0` turns the second reading off |
| `ARABIC_SECOND_READER_SECONDS` | 2 | Time allowed for that second reading per document |
| `ARABIC_ENLARGED_READING` | 1 | Arab-state documents: an Arabic value the lists or the MRZ do not support, or a value the state's layout says is printed but was not read, is read again on its own spot, enlarged 2.5 times, with the main reader's Arabic model, before the second reader. `0` turns it off |
| `ARABIC_LEXICON_DECODING` | 1 | In that enlarged reading, a place, profession or military status from the known lists that the Arabic reader's own letter probabilities make nearly as likely as what it read is taken (`printed.corrected: enlarged+lexicon`). Needs the probabilities, which `tools/check_paddle_hooks.py` shows; without them nothing changes. `0` turns it off |
| `PADDLE_ENGINE` | `paddle` | `onnxruntime` runs PaddleOCR's models with ONNX Runtime: convert them first with `tools/make_onnx_models.py` (each copy is registered with its own checksum) and measure with `tools/speed_check.py --only current,onnx`. When a copy is missing, PaddlePaddle is used |
| `PASSPORT_LAYOUTS` | 1 | Take a value from where the state prints it (`config/passport_layouts.json`: places in mm measured from the MRZ, learned by `tools/learn_layouts.py`) before looking for its label. A state not in the file is read by its labels. `0` turns it off |
| `PASSPORT_LAYOUTS_FILE` | `config/passport_layouts.json` | Another layouts file |
| `TRAINING_STORE_DIR` | none | The training store. Since 2.0.0 the API adds nothing to it; it is kept for purging data saved by earlier versions |
| `TRAINING_RETENTION_DAYS` | 30 | How long training data is kept |
| `MODELS_DIR` | `./models` | PaddleOCR models and `manifest.json` |
| `TLS_CERT`, `TLS_KEY` | `/data/tls/server.crt`, `.key` | Certificate paths in Docker |

## 7. Self-training

Set up once on the training server (GPU): `sudo sh deploy/install_autotrain.sh`, then edit
`/etc/visa-ocr/autotrain.env`. Every Sunday at 02:00 it retrains if at least 500 new labelled lines exist, and keeps
the new model only if it scores better on real validation lines. Details and the approval step are in
`MODEL_TRAINING.md`. Workers pick up a new model without a restart. This needs the full image.

Line crops and label files made for a training run are deleted when the run ends. Run folders older than `--keep-days`
(30) are removed. To withdraw one applicant's consent:
`python tools/purge_training.py --store-dir <store> --job-id <id> --work-dir <training work folder>`.

## 8. Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| Container exits: `no API key is configured` | `API_KEYS` not set | Set it, or `ALLOW_ANONYMOUS=1` for a local test |
| Container exits: `... is a directory, not a file` | A mounted certificate path does not exist on the host | Mount the folder that holds `server.crt` and `server.key` |
| `415 type_mismatch` or `bad_type` | The file is not a real JPEG, PNG or PDF | Convert it (HEIC is not accepted) |
| `415 bad_pdf`, `pdf_encrypted`, `pdf_too_complex`; `422 pdf_too_many_pages` | The PDF cannot be opened, has a password, is too heavy to draw, or has more than `MAX_PDF_PAGES` pages | Send a plain scan without a password, one page per side, or a photo |
| `413 too_large` | Image over 10 MB | Reduce it or raise `MAX_UPLOAD_BYTES` |
| `503 busy` | Too many jobs waiting | With PostgreSQL: add workers or raise `MAX_PENDING_JOBS`. One container: give it more cores and memory (it starts more readers), or raise `MAX_PENDING_JOBS` (default: 32 for each reader) |
| Service does not start: `contains no usable key` | `API_KEYS` holds only commas or spaces | Set a real key. A blank value no longer turns authentication off |
| `504 timed_out` on an upload | The reading took longer than `EXTRACT_WAIT_SECONDS` (5 s from arrival by default) | Send the document again with the same `Idempotency-Key`; if it keeps happening, add readers or workers |
| `429 rate_limited` | More than `RATE_LIMIT_PER_MIN` requests from one client | Raise the limit or set it to 0 behind the portal |
| `mrz_not_found` | No MRZ visible, or blurred, cut off or sideways | Retake the photo; for cards without an MRZ choose "Iqama / GCC ID" |
| `image_unclear` | The photo is blurred, too dark, washed out, too small or blank | Show `error.retake.message` to the applicant and ask for another photo. Thresholds: `QUALITY_<NAME>` (see `app/config.py`); `IMAGE_QUALITY_CHECK=0` turns the check off. A plainly unusable photo is refused on the upload call itself with HTTP 422 and the same code and `retake` block (in `detail`); `UPLOAD_CLARITY_CHECK=0` goes back to a job that fails |
| `multiple_documents` | The photo shows more than one document with machine-readable lines (two passports, or a passport open at a visa) | Show `error.retake.message` to the applicant and ask for a photo of one document |
| Flag `page_cut_off`, result carries `retake` | A passport's MRZ was read, but most of the page above it is outside the photo | Show `result.retake.message` to the applicant. The flag is a warning: the MRZ reading can still be accepted. `PAGE_CUT_OFF_BLOCKS=true` sends it to a person; `PAGE_CUT_OFF_RATIO=0` turns the check off |
| Flag `icao9303_name_fillers` (warning) | More than two fillers inside the MRZ name, with every check digit passing; some issuers print names so | Nothing; the reviewer can compare the name with the page. Other ICAO 9303 breaks (such as an unknown state code) still give `icao9303_nonconformant` and go to a person |
| Result carries `retake` | An MRZ check digit fails, or a card's ID number could not be read | Show `result.retake.message` to the applicant; the reading is still there for the reviewer |
| `/readyz` answers `not_ready ... is missing` (the reason is in the answer for a key that may list models; for anyone else it is in the service log) | `OCR_ENGINE=paddle-ocr` without model files | Fetch the models, or use `ensemble` |
| `/readyz` answers `not_ready ... Tesseract language data missing: ara` | The Arabic (or English) Tesseract pack is not installed in the container, so Arabic text and the Saudi Iqama cannot be read | Install `tesseract-ocr-ara` (it is in the image), or point `TESSDATA_PREFIX` at a folder that holds `ara.traineddata` |
| `/readyz` shows a `warnings` list (to a key that may list models) | `auto` is running on the fallback readers | Fine for the lite image; fetch models for PaddleOCR |
| Reads take several seconds | No hard limit set, or too few cores | Set `OCR_DEADLINE_SECONDS=1.7`; give each worker 2 cores |
| Many documents go to review | Names have no check digit and the two readers disagreed | Send the applicant's form data (`expected_*`) so it can confirm them |
| Changes not visible after an update | The service does not reload code | Restart the container or process |
| zsh: errors when pasting commands | Comments (`#`) or `<placeholders>` in the pasted text | Paste one command at a time, without the comment lines |

## Settings and behaviour added after the engineering and ML review

| Setting | Default | What it does |
| --- | --- | --- |
| `JOB_MAX_SECONDS` | 600 | A job still queued or running after this long is marked failed (`timed_out`) and frees its place. |
| `RAPIDOCR_SESSIONS` | up to 2 | RapidOCR readers that can work at the same time. Each uses memory; more than the number of free cores does not help. |
| `ALLOW_UNVERIFIED_MODELS` | off | Development only: load a model that has no checksum in the manifest. |
| `MANIFEST_HMAC_KEY_FILE` | unset | File holding the secret that signs and verifies `models/manifest.json`. |
| `DATA_KEY_FILE` | unset | File holding the key the service encrypts stored personal data with (docs/SECURITY.md). |
| `PADDLE_SHARED_DETECTION` | on | PaddleOCR engine: the text boxes are found once and each language model reads them, instead of once per language. Measured with the real models on 7 documents: the same text, in half the time. Any error falls back to one pipeline per language and is logged; set to 0 to always use that. |
| `DATA_AT_REST_ENCRYPTED` | off | Set to 1 once the job database and training store are on encrypted volumes; removes the `/readyz` warning. |

- `OCR_CONCURRENCY` no longer has an effect: PaddleOCR reads one document at a time per process. The service starts one reader process for each core by itself (`READER_PROCESSES`).
- If one of the two readers fails on a document, the other one's reading is used and the result lists the failed reader under `readers.failed`; it goes to review like any single reading.
- When the two readers differ only in the optional data (for example 6 or G) and the printed page shows the value as one of them read it, that value is used and nothing is left unconfirmed.
- A Hijri expiry date is converted approximately. More than 3 days past is `document_expired`; more than 3 days ahead is noted (`expiry_hijri_converted`) with the converted date in `expiryDateGregorianApprox`; anything closer still needs a person (`expiry_hijri_not_checked`).
- `python tools/suggest_deadline.py` measures this server and suggests a value for `OCR_DEADLINE_SECONDS`. The limit now runs from the start of the read, including any wait for a free reader.
- `python tools/read_folder.py /secure/testdata --out /secure/testdata-results` reads every image in a folder and writes counts per sub-folder plus `sheet.csv`, what was read from each image. A person corrects the sheet and writes `yes` in the `confirmed` column; `--make-labels` then turns the confirmed rows into the `labels.json` used by the next tool.
- `python tools/read_folder.py /secure/testdata --out /secure/testdata-results --review-page` writes `review.html` into the output folder: each image beside what was read, values editable, one click to confirm, and a **Save sheet** button that downloads the confirmed `sheet.csv`. It opens from disk and sends nothing anywhere. Put the saved file in the output folder, then run `--make-labels`.
- `python tools/accuracy_real.py /secure/testdata --labels /secure/testdata-results/labels.json` scores the readings against the confirmed answers; add `--with-form` to send the correct name, nationality and number as the application form, as the portal does, which shows the share accepted without review in production.
- `python tools/accuracy_real.py /secure/specimens` scores a labelled folder of real documents; `REAL_SAMPLES_DIR=/secure/specimens pytest` makes it a release gate.

## Settings added with the NCA controls check

| Setting | Default | What it does |
| --- | --- | --- |
| `PRODUCTION` | off | Refuses to start with authentication off, the test page or API pages on, models without a checksum allowed, unencrypted storage, or a self-signed certificate. |
| `API_KEYS_FILE` | unset | JSON list of keys with a role (`uploader`, `reviewer`, `admin`) and an optional expiry date. Keys in `API_KEYS` keep the role `full`. |
| `UI_ENABLED` | on (off in production) | The built-in test page at `/ui`. |
| `AUDIT_LOG_FILE` | unset | File that receives the security event log, one JSON line per event, no personal data. Without it events go to stderr. When it cannot be written, `/readyz` answers 503 and the events go to the service log. Rotate it on the host. |
| `UPLOAD_SCAN_COMMAND` | unset | Malware scanner run on every upload; the file path is added to the command. Exit 0 clean, 1 infected, anything else refuses the upload. |
| `UPLOAD_SCAN_SECONDS` | 20 | Time limit for one scan. |
| `DATA_CIPHER` | Fernet | `aes256gcm` encrypts new data with AES-256-GCM. |
| `DATA_ALLOW_PLAINTEXT_READ` | off | With a data key, stored data that is not encrypted is refused. `1` accepts it while data written before the key was set still exists. Refused in production. |
| `DATA_ALLOW_UNBOUND_READ` | off | Stored job values are sealed for their own job, column and owner. `1` also reads values written by 1.0.0 and earlier: set it for one `JOB_TTL_MINUTES` after the upgrade, then remove it. |
| `TRAINING_MIN_FREE_BYTES` | 2 GB | Training writes stop while the store's volume has less free space than this; reading goes on. |
| `MANIFEST_STATE_FILE` | unset | With `MANIFEST_HMAC_KEY`: where the highest manifest serial accepted is kept, so an older signed manifest put back is refused after a restart too. Put it on the data volume. |
| `TLS_CIPHERS` | forward-secret AEAD suites | Cipher list for the built-in HTTPS; TLS 1.0 and 1.1 are never accepted. |

New answers a caller can receive: `403 forbidden` (the key's role does not allow the action), `401 key_expired`,
`422 malware_detected`, `503 scan_unavailable`. See `docs/NCA_CONTROLS.md` for the control each setting serves.

## Settings added with the OpenShift solution verification

| Setting | Default | What it does |
| --- | --- | --- |
| `PORT` | 8443 | HTTPS port inside the container. Above 1024, so no capability is needed; map host port 443 to it (`-p 443:8443`). |
| `SINGLE_HOST` | off | With `PRODUCTION=1`, jobs kept in SQLite or memory are refused unless this says exactly one instance runs. Several instances or OpenShift: `DATABASE_URL`. |
| `DATABASE_URL_FILE` | unset | File holding the PostgreSQL address (a mounted secret), so the password is not in the environment. Production requires `sslmode=verify-full` in it. |
| `MAX_PENDING_PER_KEY` | half the queue with several uploading keys | Uploads one key may have waiting or being read; beyond it `429 key_busy`. `0`: no limit of its own. A key's `max_pending` in `API_KEYS_FILE` overrides it. |
| `tenant` in `API_KEYS_FILE` | `default` | The tenant a key's uploads belong to. |
| `Idempotency-Key` header | none | On an upload: a retry with the same value from the same key gets the same answer instead of reading the document again (after a `504`, the retry waits for the first reading). Kept for `IDEMPOTENCY_SECONDS` (24 h, at most `JOB_TTL_MINUTES`). |
| `RESPONSE_DEADLINE_SECONDS` | 20 | The most an upload may take, from its arrival to its answer (most answer in about 3 s; the 20 s leave room to read hard photos, cards and Arab pages in full; 5 answers faster but sends more to a person). The reading plans inside it: the MRZ strip first, then, for an Arab state, the page in Arabic; the slower searches (second reader pair, straightened page, second opinion, Arabic re-reads) run only while time is left. What was not read by then is left for a person. A document with no MRZ found in time is answered with the retake advice. |
| `EXTRACT_WAIT_SECONDS` | `RESPONSE_DEADLINE_SECONDS` | How long an upload waits for its reading, counted from its arrival (2 to 110). It answers 200 with the result, or `504 timed_out` when the reading takes longer (for example a long queue at peak: add readers). |
| `STRIP_FIRST` | 1 | Read the MRZ strip alone first. When every check digit passes and the zone conforms to ICAO 9303, a document of a state that is not an Arab one is answered from it without reading the page; names, sex and nationality (no check digit) are confirmed by the form's `expected_*` fields or go to review. `0`: the quick look first, as before. |
| `ARABIC_PAGE_CROP` | 1 | Once the MRZ is read from its strip, an Arab state's page is read from the passport's data page only: placed from the MRZ (an ICAO page is 125 × 88 mm with the MRZ along its foot), straightened, turned upright, at most 1400 px across the MRZ. Text boxes are given in the uploaded photo's coordinates. `0`: the whole photo is read. |
| `PAGE_READ_SECONDS` | 6 | How long the whole-page read takes when the MRZ strip did not settle it. A strip whose check digits all pass but which breaks ICAO 9303 (after look-alikes in letter-only fields are set right) is answered at once, flagged for a person, when less than this is left before the deadline. So is a strip reading with a failing check digit; no MRZ found in the strip is answered as not found, with the retake advice. Raise `RESPONSE_DEADLINE_SECONDS` to have such photos read whole instead (8 to 17 s on the build Mac). |
| `MRZ_ONLY_DEADLINE_SECONDS` | 5 | The answer deadline of the passport, visa and residence-card endpoints (never longer than `RESPONSE_DEADLINE_SECONDS`). |
| `WARM_UP_PAIR` | 0 | 1: load the Tesseract + RapidOCR pair at start-up as well as PaddleOCR. Off: it loads on the first upload that needs it (mainly the documents endpoint), saving about 0.9 GB. |
| `FLAGS_use_system_allocator` | 1 | PaddlePaddle returns memory to the system after each step. 0: it keeps its own pool (more memory held between uploads). |
| `MRZ_ONLY_ENDPOINTS` | 1 | The passport, visa and residence-card endpoints read the MRZ side only: no printed page fields, no Arabic page, no card front. 0: they read the printed page too, as before. |
| `ENLARGED_READ_SECONDS` | 8 | A small page (under 1,300 px) has its MRZ strip read a second time enlarged only when at least this many seconds are left before the deadline; with less, the first reading stands. |
| `FULL_ENLARGED_READ_SECONDS` | 14 | After that, a small page whose document number is still unsure (1/L, 6/G) is read again whole, enlarged, only when at least this many seconds are left. |
| `MIN_READ_SECONDS` | 1.5 | The answer deadline counts from the upload's arrival, queue wait included. An upload that waited until less than this, or less than the median of the server's last 20 readings, is left of its reading budget is not read and is answered 503 busy (Retry-After 2). Applies when `RESPONSE_DEADLINE_SECONDS` is 30 or less. |
| `PAGE_MAX_SIDE` | 1600 | A page with no MRZ in its strip (a card front on the documents endpoint) has its text found on a copy at most this many pixels on its long side. 1280 is faster; 0 reads the upload at full size. |
| `ARABIC_PAGE_LANGS` | `ar` | Languages an Arab state's page is read in once its MRZ is known from the strip. `ar` reads every box (Latin print too) with the Arabic model only; `en,ar` reads in English first, then Arabic, as before (slower). |
| `METRICS_ENABLED`, `METRICS_TOKEN` / `METRICS_TOKEN_FILE` | off | Prometheus metrics at `/metrics` (API) and on the worker's health port. Production requires the token. Labels hold no document data. |
| `WORKER_HEALTH_PORT` | 8081 | Stand-alone worker (`python -m app.worker`): `/healthz`, `/readyz` and `/metrics` for probes. `0` turns it off. |
| `WORKER_LIVENESS_SECONDS` | 120 | The worker's `/healthz` fails when its loop has not turned for this long. |
| `AUDIT_LOG_FILE=-` | | Security events to stdout, for cluster logging. |
| `MANIFEST_PUBLIC_KEY_FILE` | set in release images | Ed25519 public key the model manifest and the Tesseract checksums must be signed with. Production requires a verification key. The release build signs the models and puts this key in the image. |
| `MANIFEST_SIGNING_KEY_FILE` | unset | Private signing key, on the release build host or training host only. |
| `MODEL_HOT_SWAP` | off in production | Readers switch to a newly activated model without a restart. Off in production: a new model is a new image and a rolling update. |
| `APPROVER_KEYS_FILE` | unset | Training host: approvers' public keys. When set, an approval needs `--sign-key` with that approver's private key (`tools/make_signing_key.py`). |
| `UPLOAD_SCAN_SOCKET` | unset | clamd socket (path or host:port): uploads are streamed to the scanner, no file is written. Preferred over `UPLOAD_SCAN_COMMAND`. |
| `UPLOAD_SCAN_DIR` | temp folder | With `UPLOAD_SCAN_COMMAND`: private folder for the file the scanner reads (mode 0640, group-readable only). |
| `RAPIDOCR_THREADS` | the reader's share of the cores | Threads each RapidOCR session may use (ONNX Runtime would otherwise use every core of the node). |
| `PADDLE_MKLDNN` | off | Trial switch for PaddleOCR's oneDNN kernels; see `docs/PERFORMANCE_TRIALS.md` before using it. |
| `DATA_CIPHER` | | With `PRODUCTION=1` it must be `aes256gcm`. Its key is now derived from the key file with HKDF; older data still opens. |

New answers: `429 key_busy` (this key's share of the queue is full), `422 bad_idempotency_key`. A validation error (422)
says where and what is wrong, never repeats the value sent; a key whose role does not allow a route gets 403 before its body
is read. Every HTTPS answer carries `Strict-Transport-Security`. With `PRODUCTION=1`, a setting that cannot be read as a
number or as on/off stops the service with its name (it used to fall back to the default silently).

## Settings added when the remaining checks were closed

| Setting | Default | What it does |
| --- | --- | --- |
| `BODY_READ_SECONDS` | 60 | The whole request body must arrive within this; a slower one is answered `408 body_too_slow`. |
| `LIMIT_CONCURRENCY` | 256 | Connections and requests the container serves at once; more are answered 503 at once. Idle connections close after 5 s. |
| `TLS_CLIENT_CA` | unset | mTLS: only clients with a certificate signed by this CA connect (the gateway or the portal backend). |
| `--key-file PATH` (test tools) | | `system_test.py`, `perf_test.py`, `capacity_test.py` and `load_test.py` take the key from `VISA_OCR_API_KEY` or from a file only you can read; never on the command line. |

New answer: a job fails with `reader_stopped` when its document made a reader process stop twice (each reader is now its
own process, so the other documents being read are not affected). The review page made by `tools/read_folder.py` keeps typed
values for its browser tab only, and removes values an earlier version kept in the browser. Release folders carry
`SHA256SUMS.txt.sig` and `release-signing.pub` (`DEPLOYMENT.txt`, step 1). `training/auto_train.py` refuses to run when the
models folder or its manifest can be written by another account.

## Settings and calls added with the UVP compliance review

| Setting or call | Default | What it does |
|---|---|---|
| `lang` form field or `Accept-Language` on `POST /v1/photos/check` | English | `ar` answers the photo check's messages in Arabic. Every retake block (photo and document) also carries `messages: {en, ar}`. The Arabic texts are in `app/messages_ar.py`; they were approved by a native speaker on 2 Dec 2026. |
| `PHOTO_STANDARD` | `passport` | `passport`: a passport photo, refused unless it is a portrait or square photo on a plain white background with the face sharp, straight and facing the camera, eyes open, no dark glasses, no cap or hat over the forehead and the face not covered (a religious head covering or GCC national dress, such as a ghutra, shemagh, kumma or hijab, is allowed when the whole face shows). A smile only suggests a retake. `lenient`: pose, expression and covering only suggest a retake. |
| `PHOTO_REFUSE` | the passport set | Codes of the photo check that refuse a photo instead of suggesting a retake. Unset: `head_turned`, `head_up_down`, `head_tilted`, `eyes_closed`, `eyes_not_clear`, `dark_glasses`, `face_covered`, `head_covered` (none with `PHOTO_STANDARD=lenient`). Set it to list them exactly (`uneven_light`, `glare` and `glasses` can be added), or `none`. |
| `PHOTO_LIGHT_BALANCE`, `PHOTO_GLARE`, `PHOTO_TURN`, `PHOTO_NOSE_LOW`, `PHOTO_NOSE_HIGH`, `PHOTO_EYE_OPEN`, `PHOTO_DARK_LENS`, `PHOTO_FRAME_EDGES`, `PHOTO_SMILE`, `PHOTO_MOUTH_OPEN`, `PHOTO_COVER_COLOUR` | see `app/config.py` | Limits of the new photo checks. Each check's measure is in the answer's `measures`, so the limits can be set from a calibration run. |
| `PRINTED_FIELDS` | 1 | Reads the fields printed outside the MRZ (`printed` in the result): issue date, place of issue, issuing authority, Arabic name, printed expiry; on visas also valid from, visa type, entries and duration of stay. They never accept a document: `printed.reviewRequired` is true and the flag `printed_fields_unverified` is a warning. |
| `PRINTED_FIELDS_REQUIRED` | empty | Printed fields the programme requires, for example `issueDate,placeOfIssue`. One that is not found adds the error flag `printed_field_missing` (review). When the quick path read only the MRZ, the page is read once more for them, for up to `PRINTED_FIELDS_SECONDS` (4). |
| `POST /v1/faces/compare` (`document`, `photo`) | on | Compares the personal photo with the portrait on the passport page: `similarity` (cosine, -1 to 1), `decision` (`match`, `no_match`, `review`) and `reasons` when no comparison was possible. Nothing is stored. On unless `FACE_COMPARE=0`; an admin key can turn it on or off with no restart through `PUT /v1/settings/face-compare` (`{"enabled": true}` or `false`; `GET` shows the state). In production, until `FACE_MATCH_ACCEPT` and `FACE_MATCH_REJECT` are set from `tools/face_benchmark.py`, every decision is `review` (`decisionHeld: true`, the score still given); see `docs/FACE_MATCH.md`. The test page has a Compare faces section. |
| `FACE_MATCH_ACCEPT`, `FACE_MATCH_REJECT` | 0.363, 0.25 | The two thresholds; production refuses to start with face comparison on until both are set from `tools/face_benchmark.py`. |
| `FACE_MIN_SCORE`, `FACE_DOCUMENT_SIDE`, `FACE_MODELS_DIR` | 0.7, 1600, `MODELS_DIR/face` | Face detector confidence, the page size the portrait is searched at, and where the two face models are. |
| `docs/openapi.json` | | The API description (OpenAPI 3.1), regenerated with `python tools/export_openapi.py`; CI fails when it is out of date, and the release folder carries it as `openapi.json`. |
| `tools/load_test.py --mix ocr=6,passport=2,photo=3,face=1` | | Average, median, 95th percentile and slowest response per call (`--json` writes them). |
