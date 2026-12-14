"""TrueZone integration guide (PDF)."""
import sys

from common import build

DIA = sys.argv[2] if len(sys.argv) > 2 else "dia"
BUILD = sys.argv[3] if len(sys.argv) > 3 else "dev"
DATE = "14 December 2026"


def fill(b):
    b.cover("Integration Guide",
            "How a portal backend sends travel documents and photos to TrueZone, reads the results and acts on them",
            [["Document", "TrueZone Integration Guide"], ["Version", "2.2.4"], ["Product version", "TrueZone 2.2.4"],
             ["Owner", "TrueZone"],
             ["Audience", "Portal backend developers, integration testers, solution architects"],
             ["Companion documents", "TrueZone API Reference; TrueZone Architecture Document 1.0; docs/openapi.json; docs/TrueZone-API.html"]])

    # 1 ----------------------------------------------------------------------------------------------------------
    b.h1("Purpose and scope")
    b.p("TrueZone reads travel documents (passports, visas, residence permits and national ID cards) from photos or scans "
        "and returns the fields, the result of every check, and whether a person must review the reading. It also checks "
        "applicant photos and, when enabled, compares the face on a document with a photo. It runs entirely inside the "
        "programme's network: it makes no outbound call at run time and needs no internet connection.")
    b.p("TrueZone is the product name. The code repository, container image, OpenShift objects and host names keep the "
        "technical name <font face='Courier'>visa-ocr</font>, so both names appear in this guide.")
    b.p("This guide tells a portal backend team everything needed to integrate: the calling pattern, authentication, every "
        "endpoint with examples, the result model, the rules for accepting, reviewing or asking for a retake, the error "
        "codes and what to do about each, limits and retries, security obligations, and the integration test plan.")
    b.h2("What is in and out of scope")
    b.table([["In scope", "Out of scope"],
             ["Server-to-server calls from the portal backend over HTTPS (optionally mutual TLS)",
              "Calls from browsers or mobile apps directly. Applicants never call TrueZone"],
             ["Machine readable zones of ICAO Doc 9303 formats TD1, TD2, TD3, MRV-A, MRV-B",
              "Reading the contactless chip (Doc 9303 Parts 9 to 12): a photo carries no chip"],
             ["Gulf residence and ID cards without an MRZ (always reviewed by default)",
              "US driving licences, state IDs and old non-standard EU cards"],
             ["Photo checks for the applicant photo; optional face comparison",
              "Liveness detection and document authenticity (holograms, UV, security print)"]], [1, 1])
    b.h2("Terms")
    b.table([["Term", "Meaning"],
             ["MRZ", "Machine readable zone: the two or three lines of OCR-B text at the bottom of a passport page, visa or card"],
             ["Answer", "What an upload returns in the same call: correlationId, status, result, error. Kept 60 minutes for Idempotency-Key retries"],
             ["Review", "A person checks the reading before the portal uses it. Signalled by <b>needsReview: true</b>"],
             ["Retake", "The photo cannot be read reliably; the applicant should take it again. Signalled by a <b>retake</b> block"],
             ["Check digit", "A digit in the MRZ computed from a field (Doc 9303 Part 3, weights 7-3-1). A passing check digit "
                             "proves that field was read correctly"],
             ["Unprotected field", "A field no check digit covers: names, nationality, sex, issuing state, document type"]],
            [1, 3.2])

    # 2 ----------------------------------------------------------------------------------------------------------
    b.h1("Integration pattern")
    b.p("<b>One call, one answer.</b> The portal uploads and the same call answers with the result (HTTP 200): the upload "
        "waits for its own reading: the passport, visa and residence-card endpoints answer within 5 seconds "
        "(most passports in about 2), the other endpoints within 20 seconds. There is no job id and nothing to "
        "call afterwards. A reading that takes longer answers 504 <font face='Courier'>timed_out</font>; the portal sends "
        "the document again. All other calls (MRZ text, image and photo checks, face comparison) answer at once too.")
    b.image(f"{DIA}/context.png", "Figure 1. Context: the portal backend is the only client; nothing leaves the network.",
            max_h=60 * 2.835)
    b.image(f"{DIA}/sequence.png", "Figure 2. Upload answered with the result, the rare reading that times out, and the outcomes the portal acts on.", max_h=105 * 2.835)
    b.h2("The flow step by step")
    b.bullets([
        "<b>1. Upload.</b> <font face='Courier'>POST /v1/documents/extract</font> (or the passport or card route) with 1 to 4 "
        "images or PDFs and, ideally, the applicant's declared data (<font face='Courier'>expected_*</font>). Send an "
        "<font face='Courier'>Idempotency-Key</font> so a retried upload does not read the document a second time.",
        "<b>2. Read the answer.</b> HTTP 200 holds four keys: <font face='Courier'>correlationId</font>, "
        "<font face='Courier'>status</font> (<font face='Courier'>done</font> with <font face='Courier'>result</font>, or "
        "<font face='Courier'>failed</font> with <font face='Courier'>error</font>), <font face='Courier'>result</font> and "
        "<font face='Courier'>error</font>. Keep your <font face='Courier'>X-Correlation-ID</font> with the application.",
        "<b>3. Only if the answer is 504</b> <font face='Courier'>timed_out</font>: send the same upload again with the same "
        "<font face='Courier'>Idempotency-Key</font>. After a second 504, offer manual entry and review.",
        "<b>4. Decide</b> with the table in section 8: accept, send to review, or ask for a retake.",
        "<b>5. Store</b> what the portal needs in its own case record. TrueZone deletes the answer and the images after 60 "
        "minutes and is not a record system."])

    # 3 ----------------------------------------------------------------------------------------------------------
    b.h1("Environments and transport")
    b.table([["Environment", "Base URL (example)", "Purpose", "Data"],
             ["Development", "https://visa-ocr.dev.internal:8443", "Build and unit test the client", "Generated documents only"],
             ["Integration test", "https://visa-ocr.sit.internal", "End-to-end tests with the portal", "Generated documents and "
              "official specimens"],
             ["Pilot / production", "https://visa-ocr.apps.&lt;cluster&gt;", "Supervised pilot, then live", "Real applications"]],
            [1.1, 1.7, 1.5, 1.4])
    b.p("The host names above are examples; the platform team gives the real ones. All environments run the same image.")
    b.h2("TLS and mutual TLS")
    b.bullets([
        "HTTPS only, TLS 1.2 or newer. The container serves TLS itself on port 8443; on OpenShift the Route uses "
        "re-encryption or passthrough.",
        "Mutual TLS is available: when the service is started with <font face='Courier'>TLS_CLIENT_CA</font>, only clients "
        "presenting a certificate signed by that CA connect. The decision for production is recorded in the go-live "
        "record; build the client so it can present a certificate.",
        "A network policy admits only the portal backend (and the gateway, if used) to the API pods.",
        "Validate the server certificate against the programme's internal CA. Never disable certificate checks."])

    # 4 ----------------------------------------------------------------------------------------------------------
    b.h1("Authentication and roles")
    b.p("Every call except <font face='Courier'>/healthz</font> needs an API key, sent as "
        "<font face='Courier'>X-API-Key: &lt;key&gt;</font> or <font face='Courier'>Authorization: Bearer &lt;key&gt;</font>. "
        "The service stores only the SHA-256 of each key. Keys have a role and may have an expiry date; an expired key gets "
        "401 <font face='Courier'>key_expired</font>.")
    b.table([["Role", "May", "Typical holder"],
             ["uploader", "upload (the answer holds the result), parse MRZ text", "Portal backend (applicant flow)"],
             ["reviewer", "parse MRZ text", "Review screen backend, if it checks MRZ text"],
             ["admin", "list models", "Operations"],
             ["full", "everything an uploader does, plus models", "Development and single-key set-ups only"]],
            [0.8, 2.2, 1.6])
    b.bullets([
        "An Idempotency-Key belongs to the key that sent it: another key with the same value gets its own reading.",
        "Keys are at least 32 random bytes (<font face='Courier'>openssl rand -hex 32</font>), kept in the portal's secret "
        "store, never in code or logs. Rotate by adding the new key, switching, then removing the old one.",
        "Wrong keys are throttled per client address (10 a minute by default)."])

    # 5 ----------------------------------------------------------------------------------------------------------
    b.h1("Request and response headers")
    b.table([["Header", "Direction", "Use"],
             ["X-API-Key / Authorization", "request", "The API key (section 4)"],
             ["X-Correlation-ID", "both", "Your request or case id, up to 64 letters, digits and - _ . characters. Echoed in "
              "the response and in the answer, and written to the audit log. Generated when missing"],
             ["Idempotency-Key", "request", "1 to 128 characters (letters, digits, . _ : -). The same key and the same key "
              "owner within 60 minutes gets the first answer instead of a second reading"],
             ["Accept-Language", "request", "<font face='Courier'>ar</font> or <font face='Courier'>en</font>: the language of "
              "messages on the photo check (or use the <font face='Courier'>lang</font> form field)"],
             ["Retry-After", "response", "Seconds to wait, on 429 and 503"],
             ["Cache-Control: no-store", "response", "Results carry personal data; never cache them in a proxy"]],
            [1.4, 0.7, 3.4])

    # 6 ----------------------------------------------------------------------------------------------------------
    b.h1("Endpoint reference")
    b.p("The machine-readable contract is <font face='Courier'>docs/openapi.json</font> (OpenAPI 3.1), regenerated and "
        "checked on every commit. Use it to generate a client or a mock server. The table lists every endpoint.")
    b.table([["Method and path", "Role", "Answer", "What it does"],
             ["POST /v1/documents/extract", "uploader", "200 result", "Read any supported document; optional doc_type_hint"],
             ["POST /v1/passports/extract", "uploader", "200 result", "Same, the document must be a passport (TD3)"],
             ["POST /v1/cards/extract", "uploader", "200 result", "Same, for ID and residence cards"],
             ["POST /v1/visas/extract", "uploader", "200 result", "Same, UK, US and Schengen visa stickers only (not_a_visa)"],
             ["POST /v1/residence-cards/extract", "uploader", "200 result",
              "Same, UK, US and Schengen-area residence cards only (not_a_western_card)"],
             ["POST /v1/gcc-cards/extract", "uploader", "200 result", "Same, Gulf ID and residence cards only (not_a_gcc_card)"],
             ["POST /v1/mrz/parse", "uploader", "200 result", "Parse and check MRZ text you already have (no image)"],
             ["POST /v1/documents/check", "uploader", "200", "Fast image quality check before a full upload"],
             ["POST /v1/photos/check", "uploader", "200", "Check an applicant photo (size, face, pose, light, glasses...)"],
             ["POST /v1/faces/compare", "uploader", "200", "Compare the document face with a photo (off unless enabled)"],
             ["GET /v1/models", "admin", "200", "Models in use, with checksums and versions"],
             ["GET /healthz", "none", "200", "The process is alive"],
             ["GET /readyz", "none", "200 / 503", "Ready to take work: models verified, store reachable, settings sane"],
             ["GET /metrics", "metrics token", "200", "Prometheus metrics (no personal data)"]],
            [1.9, 0.75, 0.7, 2.6])

    b.h2("POST /v1/documents/extract")
    b.p("Multipart form. Images are JPEG, PNG or WebP (checked by content, not by name; any other type answers 415 bad_type "
        "with an English and an Arabic message); PDFs up to 2 pages, each page counting as "
        "one image. Send the data page; for cards send front and back as two files.")
    b.table([["Field", "Type", "Notes"],
             ["files", "file, 1 to 4", "Required. Each up to 10 MB and 40 megapixels"],
             ["doc_type_hint", "text", "Optional: passport, visa, id_card, residence_permit, iqama ... (documents route only)"],
             ["expected_nationality", "text, 3", "Declared nationality, ISO 3166-1 alpha-3"],
             ["expected_surname, expected_given_names", "text, 100", "Declared names in Latin letters, as on the form"],
             ["expected_document_number", "text, 30", "Declared document number"],
             ["expected_birth_date, expected_expiry_date", "YYYY-MM-DD", "Declared dates"],
             ["expected_sex", "text, 1", "Declared sex: M, F or X"],
             ["expected_name_arabic", "text, 200", "Declared name in Arabic, as on the form (Arab states' documents)"]], [1.8, 0.9, 3])
    b.p("The <font face='Courier'>expected_*</font> values matter: names, nationality and sex have no check digit, so a "
        "reading is accepted without review only when two independent readers agree, or the applicant's declared data "
        "confirms it. Sending the form data lowers the review rate; it never makes a wrong reading pass a check digit.")
    b.code("""
curl -sS https://visa-ocr.sit.internal/v1/documents/extract \\
  -H "X-API-Key: $VISA_OCR_KEY" \\
  -H "X-Correlation-ID: APP-2026-000123" \\
  -H "Idempotency-Key: APP-2026-000123-passport-1" \\
  -F "files=@data-page.jpg;type=image/jpeg" \\
  -F "doc_type_hint=passport" \\
  -F "expected_surname=ERIKSSON" -F "expected_given_names=ANNA MARIA" \\
  -F "expected_nationality=UTO" -F "expected_birth_date=1974-08-12"

HTTP/1.1 200 OK
{"correlationId": "APP-2026-000123", "status": "done",
 "result": { ...see section 7... }, "error": null}
""")
    b.p("The answer has exactly these four keys. When the reading does not finish within the deadline of the upload's arrival "
        "(5 s on the passport, visa and residence-card endpoints, <font face='Courier'>MRZ_ONLY_DEADLINE_SECONDS</font>; "
        "20 s on the others, <font face='Courier'>RESPONSE_DEADLINE_SECONDS</font>; waiting in the queue included) the call answers instead:")
    b.code("""
HTTP/1.1 504 Gateway Timeout
{"detail": {"code": "timed_out", "message": "The reading took too long. Send the document again."}}
""")
    b.p("Send the same upload again with the same <font face='Courier'>Idempotency-Key</font>: if the first reading "
        "finished meanwhile, its answer comes back at once. The passport and card routes take the same fields (without "
        "<font face='Courier'>doc_type_hint</font>) and answer the same way.")
    b.h2("POST /v1/mrz/parse")
    b.p("JSON body with the MRZ lines and the same optional expected values. Synchronous. Useful when the portal already has "
        "the MRZ text (from a chip reader at a counter, for example) and wants the same checks and ICAO 9303 conformance.")
    b.code("""
POST /v1/mrz/parse
{"lines": ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
           "L898902C36UTO7408122F1204159ZE184226B<<<<<10"],
 "expected_surname": "ERIKSSON"}
""")
    b.h2("POST /v1/photos/check")
    b.p("Form fields <font face='Courier'>file</font> and optional <font face='Courier'>lang</font> (en or ar). Returns "
        "whether the photo is usable and, if not, the reasons with a message in the applicant's language. The default is "
        "the passport standard: a portrait photo (not square), one face, a plain white background, the face sharp, "
        "straight and facing the camera, eyes open, a neutral expression with the mouth closed, no dark glasses, no cap "
        "or hat over the forehead, and the face not covered; a religious head covering is allowed when the whole face "
        "shows. Each of these refuses the photo (<font face='Courier'>issues</font>, with a retake message). Glasses, "
        "uneven light and glare are advice (<font face='Courier'>doubts</font>). <font face='Courier'>PHOTO_STANDARD=lenient</font> "
        "turns pose, expression and covering back into advice; <font face='Courier'>PHOTO_REFUSE</font> sets the refusing "
        "codes exactly.")
    b.h2("POST /v1/faces/compare")
    b.p("Form fields <font face='Courier'>document</font> (the data page) and <font face='Courier'>photo</font>. Returns a "
        "similarity score and a decision of match, no match, or review, from thresholds set on the programme's own "
        "labelled pairs. Off by default (404 <font face='Courier'>face_compare_disabled</font>) until the data protection "
        "decision is made.")

    # 7 ----------------------------------------------------------------------------------------------------------
    b.h1("Result model")
    b.p("An answer with status done carries <font face='Courier'>result</font>. The fields the portal needs are below; the OpenAPI file "
        "has every property.")
    b.code("""
{
  "correlationId": "APP-2026-000123", "status": "done", "error": null,
  "result": {
    "document": {
      "format": "TD3", "kind": "passport", "typeCode": "P",
      "issuingState": "UTO", "surname": "ERIKSSON", "givenNames": "ANNA MARIA",
      "surnameParts": ["ERIKSSON"], "givenNameParts": ["ANNA", "MARIA"],
      "documentNumber": "L898902C3", "nationality": "UTO", "birthDate": "1974-08-12",
      "sex": "F", "expiryDate": "2031-04-15", "optionalData": "ZE184226B",
      "issueDate": "2021-04-16", "issueDateSource": "printed page",
      "checks": {"document_number": true, "birth_date": true, "expiry_date": true,
                 "optional_data": true, "composite": true},
      "correctedFields": [], "repairedFields": [], "valid": true
    },
    "fieldStatus": {"names": "confirmed by form", "nationality": "both readers agree",
                    "sex": "both readers agree", "issuingState": "both readers agree",
                    "documentType": "fixed by the document format"},
    "mrz": {"format": "TD3", "lines": ["P<UTOERIKSSON<<ANNA<MARIA<<<...", "L898902C36UTO7408122F..."],
            "icao9303": {"edition": "Doc 9303, eighth edition (2021)", "conforms": true, "issues": []}},
    "printed": {"fields": {"issueDate": "2021-04-16", "placeOfBirth": "AMMAN", "placeOfBirthArabic": "...",
                           "motherName": "...", "motherNameArabic": "...", "nameArabic": "..."}, "status": "read"},
    "flags": [],
    "needsReview": false
  },
  "error": null
}
""")
    b.table([["Property", "Meaning and how to use it"],
             ["document.*", "The fields as read and parsed. Dates are ISO (YYYY-MM-DD); names are upper-case Latin with single "
              "spaces. Use these values, not the raw lines"],
             ["document.checks", "Every check digit of the format and whether it passed. Visas (MRV-A, MRV-B) have no composite"],
             ["document.valid", "true when every check digit passed"],
             ["document.issueDate", "In every answer. A passport or visa has none in its MRZ: the date printed on the page "
              "(issueDateSource: printed page); a card has it among its fields; empty when it was not read"],
             ["correctedFields / repairedFields", "Fields where a look-alike character (O and 0, I and 1) was repaired, only "
              "where a check digit confirms the repair"],
             ["fieldStatus", "For each field without a check digit, what confirmed it: <i>confirmed by form</i>, <i>both readers "
              "agree</i>, <i>confirmed by printed page</i>, <i>fixed by the document format</i>, <i>ocr confident</i>, <i>matches the nationality the form confirms</i>, or "
              "<i>unverified</i>. An unverified field always sends the result to review"],
             ["mrz.icao9303", "Whether the zone as read conforms to ICAO Doc 9303, and each issue with its rule and Part. A "
              "non-conforming zone goes to review with the flag icao9303_nonconformant"],
             ["printed", "Fields read from the printed page outside the MRZ (issue date, place of issue, authority, place of "
              "birth, mother's name, address, profession, national number, military status, Arabic name, visa type, entries). A value printed in English and "
              "Arabic comes as two fields: placeOfBirth (Latin) and placeOfBirthArabic. For a passport of an Arab state the "
              "page is read in Arabic too, which adds a few seconds. A document of another state whose MRZ two readers read "
              "identically is answered from the MRZ alone, without printed (status not_read), for speed "
              "(MRZ_ONLY_NON_ARAB). Shown to the reviewer; never used to accept a reading"],
             ["document.issuingStateNameAr, nationalityNameAr", "The country in Arabic, from the MRZ code (for example "
              "JOR gives the Arabic name of Jordan). Safe to show: it comes from the checked MRZ, not from the printed page"],
             ["document.issuingStateIso, nationalityIso", "The ISO 3166-1 alpha-3 code beside the code as printed. The "
              "printed code follows ICAO Doc 9303, which differs for a few holders: a German passport prints D (ISO DEU) and "
              "the British nationality classes GBD, GBN, GBO, GBP and GBS give GBR. Empty where no ISO country exists (UNO, "
              "XXA to XXC, RKS, EUE) or nothing was read"],
             ["flags", "Each reason the result needs attention: code, severity (error, warning, info) and an English message"],
             ["needsReview", "<b>The decision.</b> true: a person must check before the portal relies on the values"],
             ["retake", "Present when the photo should be taken again: reasons, message, and messages.en / messages.ar for the "
              "applicant"]], [1.3, 4])
    b.h2("Failed readings")
    b.code("""
{"correlationId": "APP-2026-000123", "status": "failed", "result": null,
 "error": {"code": "mrz_not_found",
           "message": "No MRZ could be found. Take the photo again ...",
           "retake": {"recommended": true, "reasons": ["blurry"],
                      "messages": {"en": "...", "ar": "..."}}}}
""")
    b.table([["error.code", "Meaning", "Portal action"],
             ["mrz_not_found", "No machine readable zone or card fields could be read", "Ask for a retake with retake.messages"],
             ["image_unclear", "Too blurred, dark, bright or cut off to read", "Ask for a retake with retake.messages"],
             ["card_not_found", "No card fields could be read", "Ask for a retake with retake.messages"],
             ["not_a_passport / not_a_card", "The passport or card route received another kind of document", "Use the documents route or ask for the right document"],
             ["multiple_documents", "More than one document in one photo", "Ask for one document per photo"],
             ["timed_out", "The read did not finish in time", "Retry the upload once; then manual entry"],
             ["reader_stopped", "The reader stopped on this image twice", "Ask for a smaller or clearer photo"],
             ["service_restarted", "The worker stopped while reading (a deploy, a node loss)", "Retry the upload once"],
             ["engine_unavailable", "A reader could not start", "Retry later; alert operations"],
             ["internal_error", "An unexpected fault (logged without personal data)", "Retry once; then manual entry and a ticket "
              "with the correlation id"]], [1.2, 2.2, 2])

    # 8 ----------------------------------------------------------------------------------------------------------
    b.h1("Portal decision logic")
    b.p("The service has already applied every rule. The portal follows three outcomes and never overrides "
        "<font face='Courier'>needsReview</font>.")
    b.table([["Condition", "Portal action", "Applicant sees"],
             ["status done, needsReview false", "Use the values. Keep the correlationId and the flags in the case record",
              "Fields pre-filled, read-only or editable per the portal's design"],
             ["status done, needsReview true, no retake", "Route to the review queue with the image, the values, the flags and "
              "printed fields. The reviewer confirms or corrects", "Submission continues; the case waits for review"],
             ["status done with retake, or status failed with error.retake", "Ask the applicant to take the photo again, showing "
              "retake.messages in their language. After 2 failed retakes, offer manual entry and review",
              "The retake message, in Arabic or English"],
             ["status failed, other codes", "Retry once (same Idempotency-Key is not reused for a new upload); then manual entry "
              "and review", "A neutral message; no technical detail"],
             ["HTTP 4xx on upload", "See section 9; most need a different file from the applicant", "The matching message"],
             ["HTTP 504 timed_out", "Send the same upload again with the same Idempotency-Key; after a second 504, manual "
              "entry and review", "A short wait indicator"],
             ["HTTP 429 or 503", "Back off and retry (section 10). Do not surface to the applicant unless it persists",
              "A short wait indicator"]], [1.6, 2.6, 1.6])
    b.h2("Rules the portal must keep")
    b.bullets([
        "Never treat a result with <font face='Courier'>needsReview: true</font> as accepted, even if every value looks right. "
        "The reason may be a field no check digit protects.",
        "Never compare the values with the form yourself to clear a review. Send the form data as "
        "<font face='Courier'>expected_*</font> and let the service decide.",
        "Show every flag to the reviewer. The flags say what to look at.",
        "An expired document (flag <font face='Courier'>document_expired</font>) is read correctly but goes to review: the "
        "business rule about expired documents belongs to the portal.",
        "TrueZone keeps nothing for training: images and answers are deleted 60 minutes after the upload."])
    b.h2("Flags the reviewer will see most")
    b.table([["Flag", "Severity", "Meaning"],
             ["mrz_checksum_failed", "error", "A check digit failed: a character was misread or the document is not genuine"],
             ["unprotected_fields_unverified", "error", "A name, nationality, sex or issuing state was not confirmed"],
             ["icao9303_nonconformant", "error", "The zone as read breaks a Doc 9303 rule (shown with its Part)"],
             ["document_expired", "error", "The expiry date has passed"],
             ["expiry_century_check", "warning", "Expiry more than 20 years ahead: the century may be wrong"],
             ["name_differs_from_visual_zone", "warning", "The printed name and the MRZ name differ"],
             ["printed_fields_unverified / printed_field_missing", "info / warning", "A printed field could not be read or "
              "confirmed"],
             ["retake_recommended", "warning", "The photo is poor; a retake would help even though it was read"],
             ["acceptance_rule_failed", "error", "The final acceptance table sent the result to review, naming the rule (all flags: Appendix A)"]],
            [1.9, 0.8, 3])

    # 9 ----------------------------------------------------------------------------------------------------------
    b.h1("Errors")
    b.p("Errors are JSON: <font face='Courier'>{\"detail\": {\"code\": \"...\", \"message\": \"...\"}}</font> with the "
        "correlation id in the header. Act on the <b>code</b>, never on the message text, which may change.")
    b.table([["HTTP", "code", "Portal action"],
             ["401", "unauthorized, key_expired", "Configuration fault: alert operations. Do not retry"],
             ["403", "forbidden", "The key's role does not allow the call: configuration fault"],
             ["404", "not_found", "Wrong path: configuration fault"],
             ["404", "face_compare_disabled", "Feature off: skip face comparison"],
             ["413", "too_large, image_too_many_pixels", "Ask for a smaller file (the portal should resize before upload)"],
             ["415", "bad_type, type_mismatch", "Not a JPEG, PNG or PDF, or the content does not match its type: ask for another file"],
             ["422", "image_unclear, image_too_small, image_bad_aspect, invalid_image", "Ask for a retake, with the message"],
             ["422", "bad_file_count, bad_idempotency_key", "Client fault: fix the request"],
             ["422", "mrz_unsupported", "The MRZ text is not a supported format"],
             ["422", "malware_detected", "Refuse the file; follow the security incident process"],
             ["429", "rate_limited, key_busy", "Wait Retry-After seconds, then retry"],
             ["503", "busy, not_ready", "Wait Retry-After seconds, then retry with backoff. busy also answers an upload that waited in the queue until no reading could end within 20 s"],
             ["503", "scan_unavailable, manifest_refused, photo_check_unavailable, face_compare_unavailable",
              "Service-side fault: retry later and alert operations if it lasts more than 5 minutes"],
             ["504", "timed_out", "The reading did not finish within the deadline (5 s or 20 s): send the same upload again (same Idempotency-Key)"]],
            [0.5, 2.3, 2.6])

    # 10 ---------------------------------------------------------------------------------------------------------
    b.h1("Limits, timeouts and retries")
    b.table([["Limit", "Value", "Setting"],
             ["Files per upload", "1 to 4 (a PDF page counts as one)", "MAX_FILES"],
             ["Size per file", "10 MB", "MAX_UPLOAD_BYTES"],
             ["Pixels per image", "40 megapixels; reduced to 2000 px on the long side for reading", "WORK_MAX_SIDE"],
             ["PDF pages", "2", "MAX_PDF_PAGES"],
             ["Answer kept (for Idempotency-Key retries)", "60 minutes after the upload", "JOB_TTL_MINUTES"],
             ["Upload answer, passport, visa and residence-card endpoints", "within 5 s of arrival (most passports about 2 s); the MRZ side only; a photo not read in that time is answered with retake advice", "MRZ_ONLY_DEADLINE_SECONDS"],
             ["Upload answer, other endpoints", "within 20 s of arrival; longer answers 504 timed_out", "RESPONSE_DEADLINE_SECONDS"],
             ["Rate", "60 calls a minute per key by default; 600 in the production settings", "RATE_LIMIT_PER_MIN"],
             ["Queue", "32 waiting uploads per reader, then 503 busy", "MAX_PENDING_JOBS"],
             ["Route / proxy time-out", "120 s on the OpenShift Route; keep any proxy above 90 s", "haproxy.router.openshift.io/timeout"]],
            [1.3, 2.6, 1.3])
    b.h2("Client timeouts and retry policy")
    b.bullets([
        "Connect timeout 5 s; read timeout 30 s for uploads (the service answers within 5 s or 20 s) and 30 s for other calls.",
        "Retry only 429, 503, 504, connection errors and the reading errors <font face='Courier'>timed_out</font> and "
        "<font face='Courier'>service_restarted</font>. Never retry 4xx validation errors unchanged.",
        "Backoff: honour <font face='Courier'>Retry-After</font>; otherwise 1, 2, 4, 8 s with up to 20% jitter, at most 4 tries.",
        "Use the same <font face='Courier'>Idempotency-Key</font> when retrying the same upload, so a lost response does not "
        "read the document twice. Use a new key for a new photo.",
        "Use a circuit breaker: after 10 consecutive 5xx or connection errors, stop calling for 30 s and route applicants to "
        "manual entry."])
    b.h2("Expected response times")
    b.p("Every upload is answered within its deadline (5 s on the passport, visa and residence-card endpoints, 20 s on "
        "the others), or turned back at once with 503 busy when it could not be read in time. "
        "Measured with the release image on an x86-64 Linux server with generated documents (8 Dec 2026): at 2 CPU / 4 GB, "
        "median 4.3 s for one document at a time and 5.2 s with two at once; at 4 CPU / 8 GB with four at once, median "
        "8.2 s and slowest 16.0 s. Real phone photos are slower: median 8.7 s and 90 in 100 within 16.1 s on 230 real "
        "passports with 2.2.2. From 2.2.3, with PaddleOCR in the image, on the passport endpoint (one core, 14 Dec 2026, 225 real passports): median "
        "1.8 s, 95 in 100 within 3.1 s, slowest 4.5 s, none over 5 s; peak memory 0.92 GB. The figures for the production servers come from the load test there and are recorded in the go-live "
        "record; set the client timeout above 20 s (see the retry policy above).")

    # 11 ---------------------------------------------------------------------------------------------------------
    b.h1("Security and privacy obligations")
    b.table([["Obligation", "Why"],
             ["Call only from the portal backend, over the internal network, with TLS (and mTLS if enabled)",
              "Results carry personal data; the API is not built for direct exposure"],
             ["Keep API keys in the secret store; one key per calling system; set an expiry", "Least privilege and rotation"],
             ["Do not log images, field values or full results in the portal's logs; log the correlationId",
              "Logs are read by more people than case records"],
             ["Do not cache results in proxies or shared caches", "Personal data; the service sets no-store"],
             ["Copy what the case needs into the case record from the answer", "TrueZone deletes answers after 60 minutes; it is not a record system"],
             ["Resize photos to at most 2000 px on the long side before upload where possible",
              "Faster uploads; the service reduces them anyway"],
             ["Send uploads through the malware scan path the platform provides (the service also scans when configured)",
              "Defence in depth"]], [3, 2.2])

    # 12 ---------------------------------------------------------------------------------------------------------
    b.h1("Testing the integration")
    b.h2("Tools the service provides")
    b.table([["Tool", "Use"],
             ["docs/openapi.json", "Generate a client; run a mock server (for example Prism) before the service is available"],
             ["docs/API_EXAMPLES.md", "Example requests and responses for every outcome, generated from the running service"],
             ["tools/make_samples.py", "Generated documents with known values (fictional holders) for every format"],
             ["tools/load_test.py", "Load test: average and 95th percentile per call type, with a mix of uploads, photo checks and face "
              "comparisons. Runs as a Job in the cluster (deploy/openshift/load-test.yaml)"],
             ["POST /v1/mrz/parse with the ICAO specimens", "Deterministic tests of parsing, check digits and ICAO conformance "
              "without images"]], [1.4, 4])
    b.h2("Integration test cases")
    b.table([["#", "Case", "Expected"],
             ["1", "Generated TD3 passport, clear, with matching expected_* values", "done, needsReview false"],
             ["2", "Same document, expected_surname different", "done, needsReview true, flag about the name"],
             ["3", "A document number character altered in the MRZ (mrz/parse)", "valid false, mrz_checksum_failed"],
             ["4", "Doc 9303 specimen MRZs for TD1, TD2, TD3, MRV-A, MRV-B (mrz/parse)", "Every check passes; icao9303.conforms true"],
             ["5", "An expired specimen", "needsReview true, document_expired"],
             ["6", "Blurred or cut-off photo", "422 image_unclear or failed with retake; messages.ar present"],
             ["7", "A 15 MB file; a .txt renamed .jpg", "413 too_large; 415 type_mismatch"],
             ["8", "Same upload twice with the same Idempotency-Key", "The same answer both times"],
             ["9", "Upload answer", "200 with exactly correlationId, status, result, error; no jobId"],
             ["10", "Expired key; key with the reviewer role uploading", "401 key_expired; 403 forbidden"],
             ["11", "Burst above the rate limit", "429 with Retry-After; client backs off and succeeds"],
             ["12", "Worker pod deleted during a read", "Answer from another worker, or failed service_restarted (or 504) and retried"],
             ["13", "Gulf ID card front and back", "done, needsReview true (cards without an MRZ are always reviewed)"],
             ["14", "Applicant photo with dark glasses, lang=ar", "Photo check reason with an Arabic message"],
             ["15", "A reading held longer than EXTRACT_WAIT_SECONDS (test setting 5 s)", "504 timed_out; a retry with the same "
              "Idempotency-Key answers once the reading finishes"]], [0.3, 3, 2.2])
    b.p("Use generated documents and official specimens only. Real applicants' documents are never used in development or "
        "integration test environments.")

    # 13 ---------------------------------------------------------------------------------------------------------
    b.h1("Appendix A: flags")
    b.table([["Flag", "Severity", "Meaning"],
             ["mrz_checksum_failed", "error", "A check digit failed"],
             ["icao9303_nonconformant", "error", "The zone as read breaks ICAO Doc 9303"],
             ["document_expired", "error", "Expiry date has passed"],
             ["acceptance_rule_failed", "error", "A final acceptance rule failed (named in the message)"],
             ["unprotected_fields_unverified", "error", "A field without a check digit was not confirmed"],
             ["mrz_field_repaired", "error", "A failing field was repaired by swapping look-alike characters; confirm it"],
             ["image_low_resolution", "warning", "The image is small, so letters may be misread"],
             ["document_number_ambiguous_characters", "warning", "Look-alike characters in the number that no check could settle"],
             ["expiry_century_check", "warning", "Expiry more than 20 years ahead"],
             ["name_differs_from_visual_zone", "warning", "Printed name and MRZ name differ"],
             ["applicant_name_mismatch, nationality_mismatch, applicant_document_number_mismatch", "warning", "A declared value (expected_*) differs from the document"],
             ["mrz_field_repaired, ocr_digits_corrected", "info", "A look-alike character was repaired where a check digit confirms it"],
             ["type_code_invalid, issuing_state_invalid, nationality_invalid, sex_invalid", "error", "A field holds a value the standard does not allow"],
             ["low_confidence_fields", "warning", "The readers were unsure of some characters"],
             ["cross_document_mismatch", "error", "Two documents in one upload disagree"],
             ["issue_date_implausible", "warning", "The printed issue date does not fit the other dates"],
             ["printed_field_missing", "warning", "A printed field the settings require was not found"],
             ["printed_fields_unverified", "info", "Printed fields are shown for review and not used to accept"],
             ["retake_recommended", "warning", "The photo is poor; ask for a better one"],
             ["visual_zone_only, gcc_layout_unverified", "warning", "Card read from its printed text; always reviewed by default"],
             ["id_number_checksum_failed, id_number_repaired, id_number_unlabelled", "error / warning", "National ID number checks on Gulf cards"]], [1.9, 0.7, 3])
    b.p("Codes are stable within API version 1. New flags may be added; a client must treat an unknown flag as needing "
        "review if its severity is error, and show it to the reviewer otherwise.")


if __name__ == "__main__":
    build(sys.argv[1], "TrueZone Integration Guide", "Integration Guide", "1.0", DATE, BUILD, fill)
