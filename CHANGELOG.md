# Changelog

TrueZone (technical name visa-ocr). Versions follow docs/VERSIONING.md: MAJOR.MINOR.PATCH. Each released version has a git
tag `v<version>` on the commit it was built from, and an image `visa-ocr:<version>-<commit>`. The API path version (`/v1`)
changes only with a breaking API change.

## 2.2.4 (14 December 2026)

- The release build fetches the PaddleOCR models and stops unless each matches the SHA-256 kept in `models/manifest.json`. Images up to 2.2.2 were built without them and read with the Tesseract + RapidOCR pair only.
- Without PaddleOCR (the lite image), start-up loads the Tesseract + RapidOCR pair, so the first upload does not wait for it.

## 2.2.3 (14 December 2026)

- Less memory: start-up loads PaddleOCR only (`WARM_UP_PAIR=1` for the old start-up), ONNX Runtime keeps no arena and PaddlePaddle returns memory to the system. Peak on the passport endpoint 1.93 GB to 0.92 GB.

- The MRZ strip read and the early page read stop when the answer is due, so a slow or loaded server answers on time (a retake, or the strip reading for review) instead of late.

- A faint photo is refused only when its print is also soft; faint but sharp photos are read (golden set: 10 more documents read).

- A frozen golden set (`golden/`, 90 generated documents) and an accuracy gate in CI (`tools/golden_gate.py`): character error rate, per-field accuracy, exact match and false accepts, compared with a recorded baseline.

- The passport, visa and residence-card endpoints answer within 5 s (`MRZ_ONLY_DEADLINE_SECONDS`, default 5): what is not read
  by then is answered `mrz_not_found` with the retake advice, or goes to a person. Other endpoints keep
  `RESPONSE_DEADLINE_SECONDS`. On 225 real passports, one core: slowest answer 23.2 s to 4.5 s; 13% more asked to retake.
- The passport, visa and residence-card endpoints read the MRZ side only (`MRZ_ONLY_ENDPOINTS`, default on): no printed
  page fields, no Arabic page reading, no card front. A card front sent to the residence-card endpoint is asked for its MRZ
  side. On 225 real passports, on one thread: median 6.5 s to 2.2 s, documents over 5 s 177 to 58; accepted without a person
  when the form is sent 96% to 95%. `/v1/documents/extract` and `/v1/gcc-cards/extract` (the Saudi Iqama has no MRZ) are
  unchanged.
- `/readyz` answers not ready when a Tesseract language pack it reads with (`TESSERACT_TEXT_LANGS`, default `ara+eng`) is
  missing. Before, a missing Arabic pack was skipped silently and every Saudi Iqama failed as `mrz_not_found`.
- The personal photo check accepts good studio photos it refused: a square photo (portrait or square; landscape is still
  refused), a slight smile (now only a suggestion to retake, not a refusal), dark brown eyes without glasses (taken for
  dark glasses: `PHOTO_DARK_LENS` 0.45 to 0.35), a dark beard round closed lips (taken for an open mouth:
  `PHOTO_MOUTH_OPEN` 0.3 to 0.45), long dark hair beside the face (taken for an uneven background:
  `PHOTO_BACKGROUND_SPREAD` 38 to 50) and a shemagh or ghutra on the top of the forehead (the forehead now counts as
  uncovered when the band just above the eyebrows is skin, `lowerForeheadSkin`; a cap's brim covers that band too and is
  still refused).
- A head turned slightly to the side is now refused: `PHOTO_TURN` 0.10 to 0.045 and `PHOTO_HEAD_OFFSET` 0.12 to 0.09
  in the passport standard, set from 11 turned-head photos (10 now refused for the turn, 4 before) and 5 good photos
  (all still accepted).
- GCC national dress passes the photo check: a ghutra, shemagh (with or without agal), kumma or hijab is accepted when
  the face shows from just above the eyebrows; the retake message names it in English and Arabic. A face too small to
  measure (a full-body photo) is refused as too small only, not also as wearing a cap.

## 2.2.2 (11 December 2026)

- A passport scanned on an A4 page, or a PDF with the passport in one corner, is cut down to the document before it is
  checked and read. Before, the blank paper made it look washed out (`image_unclear`, too_bright) or left the MRZ too small
  to read (`mrz_not_found`).
- A small page's second, enlarged reading reads only the MRZ strip (about 1.5 s), and only when at least
  `ENLARGED_READ_SECONDS` (default 8) are left. Reading the whole enlarged page took up to 15 s on a worn photo and pushed
  answers close to the 20 s deadline (`timed_out`). The whole enlarged page is still read when the document number is
  unsure after the strip (1/L or 6/G, low confidence, not on the form) and at least `FULL_ENLARGED_READ_SECONDS` (default
  14) are left, so those passports keep being accepted without a person (225 test passports: 94%, as in 2.2.1).

## 2.2.1 (10 December 2026)

ISO country codes beside the printed ones.


- Every reading returns `document.issuingStateIso` and `document.nationalityIso`: the ISO 3166-1 alpha-3 code beside the
  code as printed, which follows ICAO Doc 9303 (a German passport prints `D`, ISO `DEU`; `GBD`, `GBN`, `GBO`, `GBP` and
  `GBS` give `GBR`). Empty where no ISO country exists (`UNO`, `XXA`, `RKS`, `EUE`).

## 2.2.0 (10 December 2026)

New endpoints, and names read more reliably from small or worn photos.

- New endpoints, each for one family of documents, with the same form fields and result shape as
  `POST /v1/documents/extract`: `POST /v1/visas/extract` (UK, US and Schengen visa stickers), `POST /v1/residence-cards/extract`
  (UK, US and Schengen-area residence cards) and `POST /v1/gcc-cards/extract` (Gulf ID and residence cards). A document of
  another family fails with `not_a_visa`, `not_a_western_card` or `not_a_gcc_card` and a retake message in English and Arabic.
- Every reading returns `surnameParts` and `givenNameParts`: each name separately, in printed order. `surname` stays as the
  passport gives it.
- A small page (under 1,300 px) is read a second time enlarged; the check digits choose the reading and the name line comes
  from the enlarged one (HERZZ read as HERZI).
- A character of the issuing state dropped by the reader is put back instead of overwriting the surname's first letter
  (P<FARAHAL is RAHAL, P<D<MUSTERMANN is MUSTERMANN).
- Printed values keep the English part of a two-language value and drop dates ("22 TPA/MAY 23" is no longer an authority).
- `page_cut_off` is a warning (`PAGE_CUT_OFF_BLOCKS=true` restores the old rule); more than two fillers inside an MRZ name is
  a warning when every check digit passes (`icao9303_name_fillers`).
- `tools/load_test.py` sends a folder of pages in turn and gives a pass or fail against a median and p95 target.
- On the 225 test passports: 94% accepted without a person when the form is sent (191 of 202), median 6.1 s on a laptop.

## 2.1.3 (8 December 2026)

The personal-photo check holds photos to the passport standard by default (PHOTO_STANDARD=passport).

- Refused now, each with its retake message in Arabic and English: a square or landscape photo (portrait only, width over
  height at most 0.85); a background that is not plain white (read along the top of the photo and beside the head above
  the eyes, so it is measured even when the face fills the frame); a blurred face, measured between the eyes and the
  mouth so that sharp hair, ears or clothes cannot hide it; a head turned (nose off the middle of the eyes by more than
  0.10 of their distance, or off the middle of the face box by more than 0.12); head raised, lowered or tilted; eyes
  closed or not visible; a smile (now also teeth showing); dark glasses; a covered face; and a cap, hat or hair over the
  forehead (new code head_covered: under 60% of the forehead is skin). A religious head covering is allowed when the whole
  face shows. Glasses, uneven light and glare stay advice.
- A face the frontal finder misses (turned, or under a cap) is found by the landmark model, so the photo gets the real
  reason instead of "too bright".
- Measured on six photos supplied on 8 Dec 2026 (none passport-standard): before, 4 were accepted; now all 6 are refused,
  each for its real faults. A drawn frontal face on white is still accepted.
- PHOTO_STANDARD=lenient restores the earlier behaviour; PHOTO_REFUSE still sets the refusing codes exactly ("none" for
  none). tools/calibrate_photos.py measures the new limits too (head_covered, blurred, background_not_light).
- Fixed: on Windows, two reviewer corrections saved within about 15 ms got the same file name (Windows' clock is coarse)
  and the second overwrote the first. Each correction is now created exclusively and takes the next free name.
- tools/check_photos.py: each photo's verdict and measures in a folder, by number. tools/calibrate_photos.py stops when
  photos in good/ fail the current standard (they would loosen the limits), and says which faults they have.

## 2.1.2 (8 December 2026)

Runs on Windows and Linux, from source and as the image, proven on every change by CI.

- CI: new jobs run the service from source on Windows, Linux and macOS (whole test suite, then the running service
  answering uploads within 20 s), and time the release image on a real x86-64 Linux machine at 2 CPU / 4 GB and
  4 CPU / 8 GB. The test job, red since 7 Dec on four lint and type findings, passes again.
- Windows: the reader count uses the machine's memory (read through Windows); PDF pages are drawn in a process held to
  its memory and CPU limits by a Windows job object (PDFs were refused before); the model manifest takes a Windows file
  lock; the Tesseract model folder reaches Tesseract (its quotes did not), so the OCR-B model reads MRZs; key files,
  model folders and the training lock are checked in a way that works there; a clamd socket path is refused cleanly
  (use host:port).
- macOS: PDF pages are drawn there too (macOS refuses the address-space limit; the data limit is used).
- Every text file is read and written as UTF-8, and every script writes UTF-8, so Arabic does not stop anything on
  Windows' code page; two tests keep it so.
- docs/WINDOWS_AND_LINUX.md: running the image and the source on both systems, with the measured results.

## 2.1.1 (8 December 2026)

The service uses every core of the specified servers (2-4 CPU, 4-8 GB) and sets no lower limit of its own.

- Reader count: each reader is now counted at 1.6 GB (its measured peak, 1.58 GB over 16 documents including 12 MP
  photos) plus 0.6 GB for the service, instead of 2 GB each. 2 CPU / 4 GB now starts 2 readers (was 1); 4 CPU / 8 GB
  starts 4 (was 3). `READER_MEMORY_GB` still overrides.
- Busy answer: an upload is refused as busy only when the time left is below the 90th-percentile recent read, not the
  median, so slow documents queued behind others are not started when they cannot finish within the 20 s deadline.
- Fixed: after a spell of slow readings (for example under a test load beyond the server's cores) the service could
  answer every later upload busy at once and never recover, because refused uploads added no new readings. An upload
  that has not waited in the queue is now always read; the time a reading needs is capped at three quarters of the
  reading budget; readings older than 10 minutes are forgotten.
- ID cards with an MRZ answer in half the time: a look-alike misread in optional data that only the composite check
  digit covers (TD2, and both TD1 fields), such as 0 for O, is set right when every field check digit passes and exactly
  one change makes the composite pass. The upload is then answered from that reading instead of searching the whole page
  again; the repair is flagged (mrz_field_repaired) for a person to confirm. Generated Egyptian TD2 cards on one core:
  13 to 19 s before, 6 to 10 s now. Accuracy gate on generated documents: 91.7% fully correct (was 90.0%), 0 silent
  wrong.

## 2.1.0 (8 December 2026, build a4e167b, tagged v2.1.0)

Arabic details read far better, and faster answers. No change to the API's shape: fields are only added.

Measured on 230 real passports on the build Mac (96 of them Tunisian): median 9.4 s to 8.7 s, 3 in 4 within 14.6 s to
11.2 s, slowest 10% within 19.4 s to 16.1 s; the same 213 MRZs with every check digit passing (68 accepted against 69).
Arabic name found on 78 Tunisian passports (58 before), place of birth in Arabic on 41 (5 before), authority on 9 (2).

### Added
- Every upload is answered within 5 seconds of its arrival (`RESPONSE_DEADLINE_SECONDS`; `EXTRACT_WAIT_SECONDS` now
  defaults to it, was 85). The MRZ strip is read first (`STRIP_FIRST`, about 0.1 s): with every check digit passing and
  the zone conforming to ICAO 9303, a document of a state that is not an Arab one is answered from it alone, and an Arab
  state's page is read once with the Arabic model only (`ARABIC_PAGE_LANGS`). The slower searches run only while time
  is left; a document with no MRZ found in time gets the retake advice. Run 7 (MacBook, 230 real passports) had a median
  of 7.7 s for other states and 8.8 s for Arab ones, 30 of 223 within 5 s. `tools/speed_check.py` and
  `tools/capacity_test.py` now count the answers within 5 s and the slowest.
- The MRZ strip is found on real photos: the text finder runs on a small copy of the page, the page's slant is measured
  from its own text boxes, the pieces of each printed line are joined, and the lowest long rows are cut out straight,
  stretched sideways (a run of `<` read at printed width loses fillers) and read whole; pages upside down or on their
  side are tried too. The strip finder by shape is now the backup. Before, it found a strip in 6 of 30 real photos.
  On 37 generated passports (tilted, blurred, noisy, glare, upside down, sideways, small in a 4032×3024 photo), 2
  cores: the strip answered 28 (median 1.5 s, all within 5 s), and the median for all was 1.7 s (was 4.0 s). The 7
  misses were all a nationality letter O read as the digit 0: the zone then breaks ICAO 9303 and the whole page is read.
  `speed_check --steps` counts where the row reader stopped (`noText`, `noLongRows`, `notMrz`, `mrzUnread`).
- An Arab state's passport answered from its strip has its page read from the data page only (`ARABIC_PAGE_CROP`, on):
  the page is placed from the MRZ, cut out straight and upright, and read at most 1400 px across the MRZ; the boxes are
  given back in the photo's coordinates. Run 9 (MacBook, 30 real passports) showed the page read at 4.7 s of a 6.0 s
  median for these. On 28 generated pages with Arabic lines (flat, upside down, sideways, small in a 4032×3024 photo),
  2 cores: 84 of 84 Arabic lines read exactly (the whole photo: 63, none upside down), mean 1.9 s (was 6.7 s; 3.3 s
  instead of 20 s for the large photos).
- The strip's row reader also looks at the highest long rows (an upside-down MRZ is at the top) and takes rows from half
  the widest; when PaddleOCR's reading of the rows fails a check digit, Tesseract's OCR-B model reads the same straight
  rows (about 0.2 s).
- The MRZ strip's ICAO 9303 check is made on the zone as the pipeline judges it: with look-alikes in letter-only fields
  set right (a nationality read `UT0` is `UTO`). The pipeline flags the correction and has the form or the page confirm
  the field, as on the full read; before, such a strip went to the whole-page read (8 to 16 s on run 10). A strip that
  still breaks Doc 9303 is answered at once, flagged `icao9303_nonconformant` for a person, when less than
  `PAGE_READ_SECONDS` (default 6) is left before the deadline; otherwise the page is read. `speed_check --steps` counts
  the rule that failed (`icao.<rule>`, no value from the document).
- Every passport upload is answered within the deadline. When the MRZ strip does not settle it and less than
  `PAGE_READ_SECONDS` is left, the answer is given at once with what the strip has: a reading with a failing check digit
  goes to a person, and no MRZ found is answered as not found with the retake advice. Before, such a photo was read
  whole (10 to 17 s on run 11) and the API answered 504. On the documents endpoint (which takes cards too) a page with
  no MRZ in the strip has its printed text read once by PaddleOCR, so a card front is still read; only the passport
  endpoint answers not found at once. With `RESPONSE_DEADLINE_SECONDS` above about 8, the whole page is still read.
  Run 11 (MacBook, 30 real passports): median 3.7 s, 23 of 30 within 5 s; the 6 photos the strip could not read now
  answer in time (4 of them were read right by the whole-page read).
- A card front on the documents endpoint answers within 5 s: the strip found by its shape is skipped when the answer is
  due soon (2 to 3 s, seldom finding what the rows missed), Tesseract reads the rows again only when they look like an MRZ,
  and the page's text is found on a copy at most `PAGE_MAX_SIDE` (default 1600) pixels long, its boxes put back to the
  upload's size. Build Mac test page: EU residence permits read right but in 7.3 and 7.8 s (504). 2 CPUs, generated card
  front in a 4032x3024 photo: 6.3 s to 4.6 s (3.6 to 4.0 s at 1280), every field the same as at full size.
- The second card reader (Tesseract, for fields PaddleOCR missed on a card) runs only when
  `SECOND_CARD_READER_MIN_SECONDS` (default 3) is left before the answer is due, and only for what is left; its first
  reading of the page had no limit. Build Mac test page: Saudi residence cards 6.0 and 6.4 s, of which 2.9 and 3.2 s was
  this reader; UK residence permits 1.6 to 1.8 s.
- `RESPONSE_DEADLINE_SECONDS` now defaults to 20 (decided 7 Dec 2026): most uploads still answer in about 3 s from the
  MRZ strip; the 20 s leave room to read hard photos in full (the slowest real passport took 17 s), an Arab state's page
  and a card's second reader every time. Set 5 for the fastest answers, with more left for a person.
- Every answer carries `document.issueDate` (empty when not read). A passport or visa has none in its MRZ: the date
  printed on its page is returned there (`issueDateSource: printed page`; its confidence stays in `printed`). To read it
  for every state, `PRINTED_FIELDS_SCOPE` now defaults to `all` (requirement 1.1); `arab` answers other states from the
  MRZ alone, 1 to 3 s faster.
- Gulf card fronts: dates printed together on one line are read (a Saudi residence card prints expiry and birth date
  side by side, often read as one run without the "/"): each takes the label just before it; with no readable label a
  date is placed by when it is (years ago: birth; near today or later: expiry) and flagged `card_date_by_position` for a
  person. A front with a single plausible date (a Bahrain identity card) takes it as the expiry. Nationalities printed
  as adjectives (BAHRAINI, INDIAN, هندي, باكستانية) get their country code; a line that is only such a word is taken
  when no Nationality label is read. `tools/card_gaps.py` on 71 real Gulf cards (build Mac) before the change: birth and
  expiry date empty on all 18 Saudi residence cards and all 10 Bahrain cards, nationality code empty on 32 cards.
- A broken image file no longer switches the reader to its slower path for every later upload: the pages are decoded
  before the shared text detection runs, so the broken file fails alone (invalid_image). Found by the go-live check: after
  one corrupt JPEG, the next card fronts took up to 9.3 s instead of 6.6 s until the service restarted.
- `tools/go_live_check.py`: every folder of real test documents read the way the API reads them, summed up per folder
  (read, turned back and why, sent to a person, empty key fields, MRZ check digits, seconds); counts and field names only.
- A page whose MRZ rows held nothing MRZ-like (a card front) has its text read once at reduced size whatever the time
  left; the whole-page MRZ searches run only where something MRZ-like was seen. With the 20 s deadline every card front
  had taken the slow path: go-live check 8 Dec, EU residence permits 6 to 16 s, Gulf cards 4 to 15 s; a generated card
  photo 12.1 s to 5.3 s.
- Dates read with letters for digits (2O28/O4/I2, a Bahrain identity card's date line) are set right inside a token shaped
  like a date that has at least five real digits. Go-live check: Bahrain card dates empty on 10 of 10.
- `tools/doc_shapes.py`: for documents not read, slow, or with an empty key field, the steps, why the MRZ strip missed,
  and the shapes of every text line the readers saw (labels and MRZ fillers kept, no values).
- Handover documents updated for 2.1.0: answers within 20 s of arrival (queue wait included; most passports in about
  3 s), `expected_sex` and `expected_name_arabic`, WebP uploads and `bad_type`, `document.issueDate`, 503 `busy` when the
  queue wait leaves no time, client time-out 25 s (was 100 s). Their generator scripts are now in `tools/docs_build/`.
- The quick page reading of a page with no MRZ is kept only when its text names a card (identity, resident, permit,
  civil, هوية, إقامة, بطاقة ...); otherwise the whole-page MRZ searches run while there is time. The release proof for
  2.1.0 (image under emulation on the build Mac) read a clean generated passport as "not found": the MRZ rows came back
  with nothing MRZ-like and the shortcut gave up on the page. The per-upload flag is reset at each upload.
- Readiness waits for the readers' warm-up at most `WARM_UP_MAX_SECONDS` (default 180), then reports ready with a
  warning: a stalled warm-up never keeps a pod out of work. The production proof checks readiness once a second for up
  to 240 s (its loop never slept on a 503, so it gave up within seconds once readiness waited for the readers) and
  prints the last /readyz answer when it fails; the offline proof waits up to 240 s.
- Both release proofs run the image with `RESPONSE_DEADLINE_SECONDS=85`: under emulation on the build Mac the same
  generated passport was read in 18.8 s on one run and answered "not found" at the 20 s limit on the next. The proofs
  show that the image works offline and in production; speed is measured on server hardware.
- The enlarged Arabic re-reading starts a spot only when the time one spot takes (timed on the first) is still left
  before the answer is due; it checked for 0.6 s, and one re-read of a large photo takes over a second. Run 12
  (MacBook, 30 real passports, daae71d): median 2.9 s, max 5.3 s, 29 of 30 within 5 s; the one over was an Arab
  state's passport whose last re-read ended after the deadline.
- An Arab state's page is read after its strip only when `ARABIC_PAGE_SECONDS` (default 2.5) is still left; otherwise
  the MRZ answers and the Arabic details go to a person. The first enlarged re-read is reckoned at 1.5 s until timed.
  Run 13 (MacBook, `current` and `2-cores`): median 2.8 s and 2.7 s, 29 of 30 within 5 s, one Arab passport at 5.2 s.
  `speed_check --steps` prints the steps of every document over 5 s (names and seconds only).
- The 5-second answer counts from the upload's arrival, queue wait included: the reading gets what is left of its budget
  (`due_at`, carried to the reader processes). An upload that waited until less than `MIN_READ_SECONDS` (default 1.5) is
  left is not read and is answered 503 busy (Retry-After 2), so no reader is spent on an answer that is already late.
  Before, a queued upload got the full budget and kept its reader after its 504: on the release image with 2 CPUs and
  one reader (MacBook, Rosetta), 2 clients at once gave 11 timeouts in 12.
- The service is ready only when every reader has loaded its models (each reader process reads a blank page as it
  starts); before, the first upload to each reader waited for the models and could miss its 5 seconds.
- An upload is skipped (503 busy) when less time is left than a reading takes on this server: the median of its last 20
  readings, at least `MIN_READ_SECONDS`. With one reader under Rosetta (readings about 4 s), the release image gave 4
  timeouts in 12 at 2 clients with the fixed 1.5 s.
- 2 CPUs, 2 readers, generated passports, from a cold start: 1 and 2 clients at once, 18 of 18 within 5 s, slowest
  4.2 s, about 72 a minute.
- `tools/vendor_benchmark.py`: TrueZone against international services (Azure Document Intelligence, Google Document
  AI, AWS Textract AnalyzeID, Regula, Microblink, and any on-premises SDK through `command:`), field by field, with time
  per document, review share and price per 1,000. `make` draws documents of made-up people with their true values; only
  those can go to a cloud service (checked by SHA-256). Real documents can only be read by services on this machine.
- Face comparison (`POST /v1/faces/compare`, passport portrait against the personal photo) is on by default
  (`FACE_COMPARE=0` turns it off). In production, until the thresholds are measured with `tools/face_benchmark.py`,
  every comparison is answered `review` with `decisionHeld: true` and the score: a person decides. Production no
  longer refuses to start for unmeasured thresholds; it still does when the face models are missing. The test page
  has a Compare faces section.
- Three gates on every upload, in order. (1) File type by content: JPEG, PNG, WebP (new) or PDF; anything else is
  refused at once with HTTP 415 `bad_type` and the message in English and Arabic (`detail.messages`; every upload
  refusal now carries both). (2) Clarity, measured from the pixels before any reading: an unclear photo is answered
  with 422 `image_unclear` and the retake advice in both languages, well within 2 seconds. (3) Documents of Arab
  states get their Arabic details with the MRZ; every other document is answered from its MRZ alone
  (`PRINTED_FIELDS_SCOPE`, default `arab`; `all` reads the printed fields of every state, as before).
  The test page sends any file, so the type gate's answer is what is shown.
- `expected_sex` on the upload calls and `/v1/mrz/parse`: the form confirms the MRZ's sex, which no check digit covers
  (on 230 real passports, 47 went to review only for it); a different one raises `applicant_sex_mismatch`.
- A misread issuing-state or nationality code (no country code at all, at most two letters off the other one, FAM for
  FRA) is set to the other and listed in `correctedFields`; it is then confirmed only by the printed page or the form,
  never by the readers' agreement on what they read. On 230 real passports about 28 went to review for this.
- `mrz_name_letters_removed` becomes a warning when the form or the printed page has the name as cleaned.
- `tools/read_folder.py`: a production view in the summary (accepted once the form is sent, expired counted apart,
  what is left for a person and why), and `--with-form labels.json` to read with the confirmed values as the form.
- `PADDLE_ENGINE=onnxruntime` with `tools/make_onnx_models.py`: PaddleOCR's models run by ONNX Runtime, each converted
  copy registered and checksummed; PaddlePaddle stays the default. `tools/speed_check.py --only current,onnx` measures it.
- Arabic values steered by known words (`ARABIC_LEXICON_DECODING`, `app/ctc.py`): the reader's own letter probabilities
  pick a known place, profession or military status when it hesitated between look-alike letters.
  `tools/check_paddle_hooks.py` shows whether this PaddleOCR version gives the probabilities.
- `expected_name_arabic` on the upload calls: the Arabic name typed on the form is compared with the one printed on the
  page; it confirms it, puts right one or two misread letters per word, or raises `applicant_arabic_name_mismatch`.
  The test page has the field.
- `tools/accuracy_real.py` reports each issuing state on its own (`byState`, `--summary`), each rate with its 95%
  interval and the number of confirmed documents still needed to show 99%.
- `docs/CAPTURE_SPEC.md`: what the portal's upload screen should check before sending (size, sharpness, light,
  reflection, steadiness, automatic capture, the MRZ read on the device), with the same limits TrueZone applies.
- Data-page layouts measured from the MRZ (`app/page_frame.py`): the MRZ gives a photo's scale, slant and position, so
  each value is taken from the spot where its state prints it (`config/passport_layouts.json`, positions in mm only),
  not from whatever line sits near a label. `tools/learn_layouts.py` learns the spots from read passports, keeping a
  field only where its checked values agree on the place. A spot whose value was not read, or was read but not
  supported by the lists or the MRZ, is read again on its own, enlarged (`ARABIC_ENLARGED_READING`).
- Arabic correction (`app/arabic_fix.py`), offline: known places (Egyptian governorates, Arab cities and countries),
  professions and military status are put right when one or two letters were misread (dots read wrongly count half);
  the Arabic name is compared with the MRZ name by its sounds (MOHAMED and محمد), put right where the usual spelling is
  close, chosen by it when several lines look like names, and flagged `arabic_name_differs_from_mrz` when fewer than
  half its words match. `printed.corrected` names each field changed and how (never a value).
- Second Arabic reader (`ARABIC_SECOND_READER`, on): a value the lists and the MRZ do not support is read again with
  Tesseract's Arabic model, within `ARABIC_SECOND_READER_SECONDS` (2), and the better-supported reading is kept.
- Arabic model training from confirmed documents: `tools/arabic_training_lines.py` cuts the confirmed Arabic lines into
  training crops on the documents' machine; `training/synth_lines.py --passport-words` makes lines from the words of Arab
  passports; `training/auto_train.py --ppocrlabel-dir` trains on both (docs/MODEL_TRAINING.md).
- `tools/read_folder.py` and `tools/accuracy_real.py` cover the Arabic fields: the review page has them (typed right to
  left), the summary counts per issuing state which Arabic fields were found, and the accuracy report scores them with
  Arabic letter forms unified (`arabicFields`).
- Arabic reading made stricter after a real Egyptian passport: the Arabic name is the Arabic line next to the printed
  Latin name (never a state's name on a stamp); a label or a misread label ("العيلاد" for "الميلاد") is never taken as a
  value; Arabic values are taken one line at a time and kept exactly as printed; dates and numbers joined to a place
  ("08/02/1992 GIZA") are left out; two dates printed on one row go to the issue and expiry labels in their printed order.
  Labels of the passports of every Arab state (English or French beside Arabic), tested on the layouts of 12 states; new
  printed fields `fatherName` / `fatherNameArabic`, `surnameArabic`, `militaryStatusArabic` (Egypt) and `nationalNumber`
  (national, civil or personal number); "Issuing Office" is the issuing authority.
- The Arabic reading of a box printed in two scripts ("TUNIS/تونس") or in Arabic is kept beside the Latin reading of
  the same box (marked `alsoRead`) instead of being dropped for a higher score. Found on Tunisian passports, where most
  Arabic values were lost this way.
- PaddleOCR's one-language reading (each box read in English, other languages only where English scored low) also reads in
  Arabic a box English read only in part: text ending in "/" or far narrower than its box.
- Faster answers: PaddleOCR starts reading at the same time as the quick look instead of after it
  (`QUICK_LOOK_PARALLEL`, on by default with 4 or more cores), which saves the quick look's 1 to 3 seconds on
  every photo it cannot answer. A passport of an Arab state answered by the quick look takes its Arabic text from that
  PaddleOCR reading instead of reading the page a third time (about 6 seconds saved).
- Faster answers for documents of states that are not Arab ones (`MRZ_ONLY_NON_ARAB`, on by default): PaddleOCR reads
  the MRZ strip alone first (about a second); when the quick look's readers read exactly the same lines, with every check
  digit passing, that agreement of two readers is the answer and the page is not read, so no printed fields are returned
  for such a document. Anything less, and every Arab state, has its whole page read as before. And once PaddleOCR has read
  an MRZ of a state that is not an Arab one, its Arabic recogniser is not run on that page (`ARABIC_ONLY_WHEN_NEEDED`).
- Faster defaults, measured with `tools/speed_check.py` on real passports: `OCR_HANDOVER_SECONDS` 6 (was 12) and
  `PRINTED_FIELDS_SECONDS` 4 (was 8), with no reading lost. A working size of 1600 px was tried and rejected: on the 28
  passports where it mattered it read 18 MRZs instead of 22 and accepted 6 instead of 11; `WORK_MAX_SIDE` stays 2000. `QUICK_LOOK_PARALLEL` is on whenever the machine has 4 or more cores (it was
  judged per reader, which left it off where one reader runs per core).
- `tools/speed_check.py`: seconds per document under several settings on the same sample, with the reading results
  beside them, to pick the fastest setting that reads as well.
- Test page (`/ui`) in the TrueZone look; its result has three parts: from the MRZ, Arabic information, and printed on the page (English).
- A printed name with the same words in another order (given names first, as on many Arab passports) confirms the MRZ
  name instead of raising `name_differs_from_visual_zone`. A word with letters missing is still flagged.

## 2.0.0 (6 Dec 2026, build 91b283c)

Breaking change to the upload answer, made before any portal was integrated. The API path stays `/v1` by decision
(docs/VERSIONING.md, "Exception for 2.0.0").

### Changed (breaking)
- Uploads are synchronous. `POST /v1/documents/extract`, `/v1/passports/extract` and `/v1/cards/extract` answer 200 with
  exactly `correlationId`, `status` (`done` or `failed`), `result` and `error`. No `jobId`, no `createdAt`, no `reused`
  and nothing to call afterwards.
- A reading that does not finish within `EXTRACT_WAIT_SECONDS` (default 85 s, 5 to 110) answers 504 with
  `detail.code` `timed_out`. The `?wait=` parameter of the upload is removed.
- An `Idempotency-Key` retry answers with the stored answer of the first reading.

### Removed
- `GET /v1/jobs/{id}` (and its `?wait=`), `JOB_READ_WAIT_SECONDS`, `LONG_POLL_MAX_SECONDS`.
- `POST /v1/jobs/{id}/corrections`, the `consent_training` upload field, the corrections panel on the test page and
  `CORRECTIONS_PER_MIN`. The service no longer keeps uploaded images for training; `TRAINING_STORE_DIR` holds only what
  an earlier version saved, until `TRAINING_RETENTION_DAYS`. The `reviewer` key role keeps only MRZ text parsing.

### Added
- Arabic details of passports from Arab states. `result.printed.fields` now also holds `placeOfBirth`, `motherName`,
  `address` and `profession`, and every passport field printed in English and Arabic comes as two fields: the Latin value
  and the Arabic one (`placeOfBirth` and `placeOfBirthArabic`, `authority` and `authorityArabic`, `placeOfIssue` and
  `placeOfIssueArabic`). For a passport whose issuing state or nationality is one of the 22 Arab League states, the page
  is read again in Arabic and English when the readers gave no Arabic text (`ARABIC_PRINTED_FIELDS`, on by default;
  within `PRINTED_FIELDS_SECONDS`, 8 s). Printed values are never used to accept a document.
- `document.issuingStateNameAr` and `document.nationalityNameAr`: the country in Arabic, from the MRZ code (cards:
  `nationalityNameAr`).
- `tools/diagnose_image.py`: why one image failed, offline, without printing personal values (`--arabic`: how the
  Arabic on the page was read, as shapes).

### Other changes
- OpenShift Route timeout raised to 120 s (above the 85 s wait).
- Test tools, the system test and both release proofs expect the direct answer; the production proof compares the
  answers of an `Idempotency-Key` retry.
- `samples/api` and `docs/API_EXAMPLES.md` show the direct answer.

### Upgrade notes
- Read the result from the upload's own answer. Treat 504 `timed_out` as "send the document again" (with the same
  `Idempotency-Key`). Remove any call to `/v1/jobs/...` and the `consent_training` field.
- Keep the proxy or Route timeout above 90 seconds.

## 1.1.0 (not released: its release build stopped at the production proof; superseded by 2.0.0)


### Changed
- Uploads answer with the result in the same call. `POST /v1/documents/extract`, `/v1/passports/extract` and
  `/v1/cards/extract` wait for their own reading (up to `EXTRACT_WAIT_SECONDS`, 45 s, or `?wait=`) and answer 200 with the
  finished job and its result. Only a reading that takes longer answers 202 `processing`. `?wait=0` keeps the 1.0 behaviour.
- `GET /v1/jobs/{id}` without `?wait=` waits up to `JOB_READ_WAIT_SECONDS` (30 s) for a running job.
- OpenShift Route timeout raised from 60 s to 90 s.
- Test tools (`load_test`, `capacity_test`, `perf_test`, `run_scenarios`, `system_test`) and the test page accept both answers.
- The release proofs (`offline_smoke.sh`, `production_smoke.sh`) accept the direct answer, and the production proof now
  requires it ("direct answer: True"). DEPLOYMENT.txt describes it.

### Added
- `tools/make_handover.sh`: builds the release and the handover package in one step.
- `tools/make_test_pack.py`: fictional example documents and request bodies for the Test Guide.
- Documents: Test Guide, Passport Test Data, API Reference, Swagger page (offline), passport examples and Postman collection.
- Version policy (docs/VERSIONING.md) and this changelog.

### Fixed
- `read_folder.py --review-page` reads the folder first when there is no sheet yet; `--make-labels` says when nothing is
  confirmed. `calibrate_photos.py` stops clearly when there are no photos. The sample generator uses Mac fonts when DejaVu
  is missing.

### Upgrade notes
- Clients that expect 202 from the upload: accept 200 too (the body is the job, as from `GET /v1/jobs/{id}`), or send
  `?wait=0`, or set `EXTRACT_WAIT_SECONDS=0`.

## 1.0.0 (3 December 2026, build d6744b7, tag v1.0.0)

First release handed over. Offline and production proofs passed.
- Reading of ICAO Doc 9303 MRZ documents (TD1, TD2, TD3, MRV-A, MRV-B) and Gulf residence cards; check digits; ICAO 9303
  conformance on every result (`mrz.icao9303`); printed fields outside the MRZ; acceptance rules and review flags.
- Photo checks; face comparison (off by default); Arabic and English messages (approved 2 Dec 2026).
- Asynchronous jobs (upload answers 202, result read with `GET /v1/jobs/{id}?wait=`).
- Offline operation and offline training proven; signed models; encrypted storage; OpenShift manifests.
- Earlier proven builds of 1.0.0: 2bd3b93 (2 Dec 2026), a5bb10d (18 Nov 2026).
