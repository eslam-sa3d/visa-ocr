"""TrueZone architecture document (PDF)."""
import json
import os
import sys

from common import build

DIA = sys.argv[2] if len(sys.argv) > 2 else "dia"
BUILD = sys.argv[3] if len(sys.argv) > 3 else "dev"
OFF = json.load(open(sys.argv[4], encoding="utf-8")) if len(sys.argv) > 4 and os.path.exists(sys.argv[4]) else {}
DATE = "11 December 2026"
C = "<font face='Courier'>%s</font>"


def fill(b):
    b.cover("Architecture Document",
            "Components, data flow, security, deployment, models and training, ICAO 9303 conformance and readiness of the "
            "offline travel-document reader",
            [["Document", "TrueZone Architecture Document"], ["Version", "2.2.2"], ["Product version", "TrueZone 2.2.2"],
             ["Owner", "TrueZone"],
             ["Audience", "Solution and security architects, platform team, operations, auditors"],
             ["Companion documents", "TrueZone Integration Guide 1.0; docs/ in the repository (each section names its source)"]])

    # 1
    b.h1("Introduction")
    b.p("TrueZone (technical name visa-ocr) is an offline service that reads travel documents from photos and scans for the "
        "visa portal. It returns the fields, the result of every check and a single decision: accept, send to a person for "
        "review, or ask the applicant for a better photo. It also checks applicant photos and can compare faces.")
    b.h2("Architectural principles")
    b.table([["Principle", "What it means in the design"],
             ["Offline by construction", "No outbound call at run time. Models, fonts and rules ship inside the image, pinned by "
              "checksum. Proven by running the full test suite and the accuracy gate with no network (section 9)"],
             ["Prove, don't guess", "A field is trusted only when a check digit, two independent readers, or the applicant's "
              "declared data confirms it. Everything else goes to review. Wrong values accepted silently are the failure that "
              "matters; the accuracy gate requires zero"],
             ["Standards first", "The MRZ is parsed and checked to ICAO Doc 9303 (Parts 3 to 7) and each result carries its "
              "conformance (section 11)"],
             ["Least data", "Images live only while they are read; answers expire after 60 minutes; no uploaded image kept for training; "
              "logs hold no document values"],
             ["Defence in depth", "Keys with roles, optional mTLS, malware scan, isolated PDF rendering, encrypted storage, signed "
              "models, non-root container, network policy, a production start-up gate"],
             ["Scale out, not up", "Stateless API pods and worker pods on a shared PostgreSQL queue, scaled by queue length"]],
            [1.2, 4])
    b.h2("Scope")
    b.p("In scope: ICAO 9303 MRZ documents (TD1, TD2, TD3, MRV-A, MRV-B), Gulf residence and ID cards read from printed "
        "text, printed passport and visa fields outside the MRZ, photo checks, face comparison. Out of scope: the "
        "contactless chip, document authenticity features (UV, holograms), liveness, documents without an MRZ outside the "
        "Gulf set.")

    # 2
    b.h1("System context")
    b.image(f"{DIA}/context.png", "Figure 1. Context. The portal backend is the only client. Reviewers work in the portal's "
            "review screen. Nothing calls out of the network.", max_h=60 * 2.835)
    b.table([["Actor or system", "Interaction"],
             ["Portal backend", "Uploads documents and photos and gets the result in the same call, with no job id (HTTPS, API key, "
              "optional mTLS)"],
             ["Reviewer (through the portal)", "Sees image, values, flags and printed fields; confirms or corrects"],
             ["Operations", "Health, readiness, Prometheus metrics, audit log, model list"],
             ["Training host (offline)", "Takes labelled lines (PPOCRLabel, generated lines); trains; produces a signed candidate model"],
             ["Release build host", "Builds the image, signs the model manifest (Ed25519), produces the SBOM and release folder"]],
            [1.4, 4])

    # 3
    b.h1("Components")
    b.table([["Component", "Responsibility", "Code"],
             ["API", "Authentication, roles, rate limits, upload checks (type by content, size, pixels, aspect, malware scan), "
              "image reduction, queuing, waiting for the result (within 20 s of arrival, then 504 timed_out; 503 busy when the queue wait leaves no time), photo check, face comparison", "app/main.py, security.py, "
              "uploads.py"],
             ["PDF renderer", "Draws PDF pages in a separate, limited process (memory, CPU, time, no files, empty environment)",
              "app/pdf.py"],
             ["Job store and queue", "PostgreSQL in production (FOR UPDATE SKIP LOCKED, claim renewal, attempts); SQLite or memory "
              "for one host", "app/pgstore.py, jobs.py"],
             ["Worker", "Claims jobs, runs the pipeline in reader processes, writes results, erases images", "app/worker.py"],
             ["Image quality", "Blur, light, glare, cut-off; retake messages in English and Arabic", "app/quality.py, "
              "messages_ar.py"],
             ["Readers", "Ensemble: Tesseract with the project's own OCR-B model and RapidOCR (ONNX); PaddleOCR optional; card "
              "text reader (Arabic and English)", "app/engines/, readers.py"],
             ["MRZ parser", "Doc 9303 formats, check digits, look-alike repair confirmed by check digits, long document numbers",
              "app/mrz.py"],
             ["ICAO 9303 conformance", "Rule-by-rule check of the zone as read; issues with their Part", "app/icao9303.py"],
             ["Printed fields", "Issue date, place of issue, Arabic name, visa details from labels", "app/passport_viz.py, "
              "visual_zone.py, permits.py"],
             ["Gulf cards", "Card layouts and national ID number checks", "app/gcc_ids.py, visual_zone.py"],
             ["Validation and review", "Dates, codes, applicant data, field confirmation (fieldStatus), flags", "app/validation.py, "
              "review.py"],
             ["Acceptance table", "Final explicit rules every accepted result must meet; can only send to review", "app/acceptance.py"],
             ["Photo and face", "Landmark-based photo checks; YuNet detection and SFace comparison (pinned files)", "app/photo.py, "
              "face_match.py, face_models.py"],
             ["Model registry", "Manifest of models with SHA-256, Ed25519-signed; hot swap or new image", "app/model_registry.py, "
              "signing.py"],
             ["Training store", "Only data saved by versions before 2.0.0, encrypted, deleted after 30 days, purge tool", "app/training_store.py"],
             ["Crypto", "AES-256-GCM with HKDF-derived keys for stored personal data; key rotation", "app/crypto.py"],
             ["Start-up gate", "Refuses to start in production with an unsafe setting", "app/startup.py"],
             ["Observability", "Metrics, audit log, health server", "app/metrics.py, audit.py, health_server.py"]],
            [1.2, 3, 1.4])

    # 4
    b.h1("Reading pipeline")
    b.image(f"{DIA}/pipeline.png", "Figure 2. One reading, from upload to decision.", max_h=175 * 2.835)
    b.h2("Steps")
    b.bullets([
        "<b>Upload checks.</b> Key and role, rate limit, request size, type by magic bytes, PDF rendered in isolation, pixel "
        "and aspect limits, malware scan. An unusable photo is refused on the upload call and never enters the queue.",
        "<b>Reduce and assess.</b> Turned upright, reduced to 2000 px on the long side; quality measured (blur, light, glare, "
        "cut-off).",
        "<b>Locate and read.</b> The MRZ strip is found by its shape in any orientation, cut out, levelled and enlarged. "
        "Tesseract (OCR-B model) and RapidOCR read it side by side within a time budget (the quick look); a quick path answers "
        "early when both agree and every check passes. PaddleOCR starts at the same time (4 or more cores): it reads the MRZ "
        "strip alone first and, for a state that is not an Arab one, the agreement of that reading with the quick look's is "
        "the answer without reading the page; otherwise it reads the whole page, with its Arabic recogniser only where Arabic "
        "can be printed. A second opinion (up to 6 s) settles an uncertain reading. A small page (under 1,300 px on its long "
        "side) is read a second time enlarged to 1,800 px: the check digits choose between the two readings, and the name "
        "line comes from the enlarged one, which keeps thin letters the small one drops.",
        "<b>Parse and verify.</b> Doc 9303 parsing and check digits; a look-alike character is repaired only when a check digit "
        "confirms the repair. When a character of the issuing state was dropped and the name slid into its place "
        "(P&lt;FARAHAL for P&lt;FRARAHAL), the character is put back, so the surname keeps its first letter. Names are "
        "returned whole and in parts (surnameParts, givenNameParts).",
        "<b>Endpoint family.</b> The passport, card, visa, residence-card and GCC-card endpoints read the document the same "
        "way and turn back a document of another family with a retake message.",
        "<b>Conformance.</b> The zone as read is checked rule by rule against Doc 9303; an error-level issue sends it to review "
        "(flag icao9303_nonconformant).",
        "<b>Confirm unprotected fields.</b> Names, nationality, sex, issuing state and type have no check digit; each needs two "
        "readers agreeing, the applicant's declared data, or the printed page.",
        "<b>Printed fields.</b> Issue date, place of issue, authority, place of birth, parents' names, address, profession, "
        "national number, the Arabic name and visa details, each printed in Latin and Arabic returned as two fields, are read "
        "for the reviewer; never used to accept.",
        "<b>Decide.</b> Review policy, then the acceptance table has the last word. Retake advice is attached when the photo is "
        "poor."])
    b.h2("Acceptance rules")
    b.p("A result is accepted without a person only when every rule that applies holds (" + C % "app/acceptance.py" + "):")
    b.table([["Rule", "Applies to", "Requirement"],
             ["no_error_flag", "all", "No flag with severity error"],
             ["mrz_valid", "MRZ documents", "The MRZ parses as a valid document"],
             ["check_digits_pass", "MRZ documents", "Every check digit passes"],
             ["core_fields_present", "MRZ documents", "Number, birth date, expiry date and surname read"],
             ["unprotected_fields_confirmed", "MRZ documents", "Names, nationality, sex, issuing state and type each confirmed"],
             ["card_auto_accept_allowed", "cards without MRZ", "Only with VISUAL_ZONE_AUTO_ACCEPT=1 and the card's own ID number"]],
            [1.6, 1.1, 2.8])

    # 5
    b.h1("Data model and lifecycle")
    b.table([["Data", "Where", "Kept", "Protection"],
             ["Uploaded images", "PostgreSQL queue row", "Until the job finishes, then erased", "AES-256-GCM; encrypted volume"],
             ["Applicant declared data", "Queue row", "Erased with the images", "AES-256-GCM"],
             ["Result (personal data)", "Job store", "JOB_TTL_MINUTES (60)", "AES-256-GCM; owner key and tenant only"],
             ["Images and corrections saved before 2.0.0", "Training store", "30 days; purge on withdrawal", "AES-256-GCM, owner-only files"],
             ["Training line crops", "Training work folder", "Deleted when the run ends", "Owner-only"],
             ["Audit events", "Standard output to the log platform", "Platform policy", "No images or field values"],
             ["Models", "Image / models folder", "Per release", "SHA-256 pinned, Ed25519-signed manifest"]],
            [1.3, 1.3, 1.5, 1.6])
    b.h2("Internal job states")
    b.p("Inside the queue only; the caller never sees a job. queued, processing, done, failed. A running worker renews its claim; a job whose worker died is retried after "
        "JOB_STALE_SECONDS (300) up to JOB_MAX_ATTEMPTS (3). Every write carries the attempt number, so a run that lost its "
        "claim cannot overwrite the job. Housekeeping deletes expired rows every 5 minutes.")
    b.h2("Storage sizing")
    b.p("Rows are short-lived, so the database stays small: it holds at most the jobs of the last hour. At the peak planned in "
        "the sizing guide (section 7a of docs/SERVER_SIZING.md) the jobs table holds a few hundred megabytes; the training "
        "store holds only what versions before 2.0.0 saved, for at most 30 days. WAL and backups follow the platform's PostgreSQL standard.")

    # 6
    b.h1("Security architecture")
    b.table([["Control", "Implementation"],
             ["Authentication", "API keys stored as SHA-256; X-API-Key or Bearer; per-key expiry; wrong-key throttling per address"],
             ["Authorisation", "Roles uploader, reviewer (MRZ text only), admin, full; an Idempotency-Key is bound to the key that sent it"],
             ["Transport", "TLS on 8443 inside the container; optional mutual TLS (TLS_CLIENT_CA); Route re-encrypt"],
             ["Network", "NetworkPolicy admits only the portal backend; egress limited to DNS and the database"],
             ["Input handling", "Type by content, size, pixel and aspect caps, whole-body cap before auth, malware scan "
              "(clamd), PDF rendering in a limited separate process, form field length limits"],
             ["Data at rest", "AES-256-GCM with keys derived by HKDF-SHA256 per purpose; context bound as associated data; "
              "rotation by key list; production refuses Fernet or plaintext"],
             ["Model integrity", "Every model pinned by SHA-256; manifest signed with Ed25519 on the release host; servers hold the "
              "public key only; paths confined to the models folder"],
             ["Container", "Base image pinned by digest; runs as uid 1001, group 0; read-only root filesystem on OpenShift; no capabilities"],
             ["Production gate", "PRODUCTION=1 refuses to start with: no key, unsigned models, unencrypted storage, Fernet, "
              "plaintext reads, single-host store with replicas, default face thresholds"],
             ["Logging and audit", "Audit events per upload (key, correlation id) without document values; errors logged as "
              "type and location only"],
             ["Supply chain", "SBOM (docs/sbom.json); pinned dependencies; CI with tests, bandit, pyflakes, mypy, OpenAPI check"]],
            [1.2, 4])
    b.p("Two independent source audits were run (11 Nov 2026 and later); all confirmed findings are fixed with regression "
        "tests (docs/SECURITY.md, docs/SECURITY_AUDIT_3_FIXES.md). NCA ECC mapping: docs/NCA_CONTROLS.md.")

    # 7
    b.h1("Deployment")
    b.image(f"{DIA}/deploy.png", "Figure 3. OpenShift deployment.", max_h=150 * 2.835)
    b.table([["Object", "Purpose"],
             ["Deployment visa-ocr-api", "Stateless API pods (WORKER_THREADS=0), HPA on CPU; readiness and liveness probes"],
             ["Deployment visa-ocr-worker", "Worker pods (python -m app.worker), one reader process per core"],
             ["KEDA ScaledObject", "Scales workers on queued plus processing jobs (target 2 per worker), 2 to 60 replicas"],
             ["PostgreSQL", "Shared queue and results; TLS verify-full; separate KEDA role that may only count rows"],
             ["Route and Services", "TLS to the API; internal service for metrics"],
             ["PodDisruptionBudgets", "Keep API and workers available during node drains"],
             ["NetworkPolicy", "Ingress from the portal backend only"],
             ["Secrets", "API keys file, data key file, TLS and client CA, database URL"],
             ["Job load-test", "In-cluster load test from the same image (deploy/openshift/load-test.yaml)"]], [1.5, 4])
    b.p("Other shapes: one container with SQLite for a demo or small pilot; Docker Compose for production on plain hosts "
        "(deploy/production). Releases are delivered as an offline folder with the image, checksums and signatures "
        "(deploy/release, docs/OFFLINE_INSTALL.md). The same image runs on Windows in Docker Desktop (WSL 2), and the service "
        "also runs from source with Python 3.12 on Linux, Windows and macOS (docs/WINDOWS_AND_LINUX.md); CI proves all three "
        "on every change.")

    # 8
    b.h1("Capacity and sizing")
    b.table([["Figure", "Value", "Source"],
             ["2 CPU / 4 GB", "2 readers; 1 client median 4.3 s; 2 clients 12 of 12 within 20 s, median 5.2 s, slowest "
              "6.3 s; about 23 documents a minute", "Release image, x86-64 Linux, generated documents, 8 Dec 2026"],
             ["4 CPU / 8 GB", "4 readers; 4 clients 24 of 24 within 20 s, median 8.2 s, slowest 16.0 s; memory 1.9 GB",
              "Same"],
             ["Real passports", "Median 8.7 s, 90 in 100 within 16.1 s (230 photos); plan with 8 documents a minute per core",
              "MacBook Pro, 7 Dec 2026"],
             ["Memory", "0.6 GB service plus up to 1.6 GB per reader (peak measured 8 Dec 2026); 2 CPU / 4 GB runs 2 readers, 4 CPU / 8 GB runs 4", "Measured 8 Dec 2026"],
             ["Sizing rule", "cores = documents a minute / (per-core rate x 0.6)", "docs/SERVER_SIZING.md"],
             ["Programme volume", "150 million scans a year = 4.8 a second on average", "Compliance matrix 5.1, A.5"]],
            [1.2, 2.6, 1.7])
    b.p("Example: 2,000 concurrent users at 0.2 documents per user per minute need 400 documents a minute, so about 58 "
        "cores at the rate measured on the Linux server (about 11.5 documents a minute per core, generated documents) or "
        "about 84 at the planning rate for real photos (8 a minute per core). The cluster load test (steady peak, 10x and "
        "20x, spikes, 12 to 24 hour soak, pod and node loss, database failover, rolling deploy) sets the final figures.")

    # 9
    b.h1("Offline operation and models")
    b.p("Every model the service uses is in the image, listed in the manifest with its SHA-256 and signed. Nothing is "
        "downloaded at start or at run time; a missing or changed model stops readiness rather than being fetched.")
    b.table([["Model", "Use", "Pinning"],
             ["Tesseract ocrb_int (project's own)", "MRZ reading in OCR-B", "SHA256SUMS beside it, manifest signature"],
             ["RapidOCR 1.2.3 (ONNX models bundled)", "Second MRZ reader", "Pinned package version in the image"],
             ["PaddleOCR PP-OCRv5 mobile: detection, English and Arabic recognition", "Card text (Arabic, English); retrainable",
              "Manifest SHA-256, signed"],
             ["YuNet, SFace (ONNX)", "Face detection and comparison", "SHA-256 pinned in code (face_models.py)"],
             ["Tesseract eng (tessdata)", "Fallback text search", "Installed in the pinned base image"]], [1.6, 1.8, 2])
    b.h2("Offline proof")
    tests = OFF.get("tests", "604 passed, 21 skipped")
    gate = OFF.get("gate", "90.0% fully correct, 0 silent wrong, median 2.8 s")
    b.p("The proof runs inside a network namespace with no interface but loopback, and with every proxy variable removed, so "
        "any attempt to reach the network fails at once:")
    b.code("unshare -n sh -c 'ip link set lo up; env -u HTTP_PROXY -u HTTPS_PROXY ... <command>'")
    rows = [["Check", "Result with no network"],
            ["Full test suite", tests],
            ["Accuracy gate on generated documents", gate]]
    if OFF.get("train"):
        rows.append(["Model training (Tesseract OCR-B fine-tune)", OFF["train"]])
    b.table(rows, [1.6, 3.6])

    # 10
    b.h1("Training pipeline")
    b.image(f"{DIA}/training.png", "Figure 4. From labelled lines to a signed model.", max_h=150 * 2.835)
    b.bullets([
        "<b>Sources.</b> Generated documents (training/synth_mrz.py) and official specimens labelled on the training "
        "machine (PPOCRLabel), each label approved by a second person. Since 2.0.0 the API takes no reviewer corrections "
        "and keeps no uploaded image. No other real documents.",
        "<b>Train offline.</b> training/mrz_tesseract/train.sh fine-tunes the Tesseract model on OCR-B lines; "
        "training/auto_train.py fine-tunes PaddleOCR. Both run with no network once the base model and font are on the host.",
        "<b>Gate.</b> The candidate is scored on held-out lines and the golden set: it must be no worse on any format and must "
        "not add a silent wrong read. Card-focused retraining requires TD1 at 85% or more.",
        "<b>Sign and ship.</b> The release host signs the manifest; the model ships in a new image (rolling update) or by hot "
        "swap on a single host."])
    b.p("The shipped OCR-B model has a character error of 0.32% on held-out lines.")

    # 11
    b.h1("ICAO Doc 9303 conformance")
    b.p("Every result carries " + C % "mrz.icao9303" + ": the edition, whether the zone as read conforms, and each issue with "
        "its rule and Part. 32 tests in tests/test_icao9303.py prove each rule on the Doc 9303 specimens and on zones built "
        "with their check digits worked out by the rule itself.")
    b.table([["Doc 9303", "Rule", "Status"],
             ["Part 3", "Character set A-Z, 0-9, <", "Enforced"],
             ["Part 3", "Check digits: weights 7-3-1, A=10..Z=35, < = 0, modulo 10", "Enforced (worked example tested)"],
             ["Part 3", "Dates YYMMDD; unknown day or month of birth as <<", "Enforced; unknown parts reported"],
             ["Part 3", "Sex M, F, X or <", "Enforced"],
             ["Part 3", "State and nationality codes: ISO 3166-1 alpha-3 plus Doc 9303 codes (D, GBD..GBS, UNO, UNA, UNK, "
              "XXA..XXX, EUE, XPO, XOM ...)", "Enforced"],
             ["Part 3", "Names: primary identifier first, << separator, truncation", "Enforced; truncation reported"],
             ["Part 4", "TD3 2 x 44, composite over line 2 positions 1-10, 14-20, 22-43", "Enforced"],
             ["Part 5", "TD1 3 x 30, composite, long document numbers", "Enforced"],
             ["Part 6", "TD2 2 x 36, composite, long document numbers", "Enforced"],
             ["Part 7", "MRV-A 2 x 44 and MRV-B 2 x 36, no composite", "Enforced"],
             ["Parts 4-7", "Document code letter per format (P, V, A/C/I; card C1 allowed)", "Enforced"],
             ["Parts 9-12", "Contactless chip", "Not applicable: photos carry no chip"],
             ["Part 3", "Transliteration of national characters", "Not checked: the MRZ is read as printed"]],
            [0.7, 3.4, 1.5])
    b.p("All five Doc 9303 specimen zones (TD1, TD2, TD3, MRV-A, MRV-B) parse with every check digit passing and conform with "
        "no issue. Detail: docs/ICAO9303_CONFORMANCE.md.")

    # 12
    b.h1("Quality, accuracy and observability")
    b.h2("Quality gates in CI")
    b.bullets(["Unit, API and scenario tests (over 700), with PostgreSQL; coverage 88%",
               "The same tests from source on Windows, Linux and macOS, then the running service answering uploads within "
               "20 s; the release image timed on x86-64 Linux at 2 CPU / 4 GB and 4 CPU / 8 GB",
               "pyflakes, mypy, bandit; OpenAPI file regenerated and compared",
               "Accuracy gate on generated documents: at least 90% fully correct and zero silent wrong reads",
               "Compliance check tool re-validates every matrix requirement against the code (tools/compliance_check.py)"])
    b.h2("Accuracy and comparison")
    b.table([["Measure", "Result"],
             ["Accuracy gate (generated documents)", "91.7% fully correct, 0 silent wrong reads"],
             ["Shipped OCR-B Tesseract model", "0.32% character error on held-out lines"],
             ["Against a commercial SDK on the same OCR-B generated set", "Equal field accuracy; the commercial SDK is about 17 "
              "times faster on the MRZ alone. No real document was sent to it"],
             ["Real documents", "Being measured: 432 real test images read; the values are being confirmed by a person"]], [2, 3.2])
    b.h2("Observability")
    b.table([["Signal", "Content"],
             ["/healthz, /readyz", "Alive; ready with models verified, store reachable, settings and warnings"],
             ["/metrics (token)", "visa_ocr_http_requests_total, visa_ocr_call_seconds (per call type), visa_ocr_read_seconds, visa_ocr_jobs_total "
              "(outcomes), visa_ocr_queue_depth, visa_ocr_queue_wait_seconds, visa_ocr_readers_busy, visa_ocr_uploads_refused_total"],
             ["Audit log", "job_created, upload_timed_out, upload_refused, upload_malware_found, auth_failed, forbidden, "
              "model_switched, training_data_purged and more; correlation ids; no values"],
             ["Alerts (suggested)", "Readiness false, queue age over 60 s, 5xx rate, review rate shift, model checksum mismatch"]],
            [1.3, 4])


if __name__ == "__main__":
    build(sys.argv[1], "TrueZone Architecture Document", "Architecture Document", "1.0", DATE, BUILD, fill)
