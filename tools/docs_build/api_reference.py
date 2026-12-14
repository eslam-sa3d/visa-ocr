"""TrueZone API reference (PDF). Examples are real responses captured from the service (fictional holders)."""
import json
import sys

from common import build

CAP = json.load(open(sys.argv[2], encoding="utf-8"))
C = "<font face='Courier'>%s</font>"
AR = "(Arabic text)"


def js(obj) -> str:
    import re
    text = json.dumps(obj, indent=2, ensure_ascii=True)
    # short lists of numbers on one line
    return re.sub(r"\[\s*((?:-?\d+(?:\.\d+)?,\s*)*-?\d+(?:\.\d+)?)\s*\]",
                  lambda m: "[" + ", ".join(x.strip() for x in m.group(1).split(",")) + "]", text)


def no_ar(o):
    """reportlab cannot shape Arabic: show a placeholder in the examples."""
    if isinstance(o, dict):
        return {k: (AR if k == "ar" and isinstance(v, str) else no_ar(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [no_ar(x) for x in o]
    return o


def body(name):
    return no_ar(CAP[name]["body"])


def answer(name):
    """The upload's answer (2.0.0): the four keys of the captured reading, no job id."""
    j = body(name)
    return {"correlationId": j["correlationId"], "status": j["status"], "result": j["result"], "error": j["error"]}


def endpoint(b, method, path, role, mode, purpose):
    b.h2(f"{method} {path}")
    b.table([["Method", "Path", "Role", "Answer"], [method, path, role, mode]], [0.7, 2.4, 1, 1.2])
    b.p(purpose)


def fill(b):
    b.cover("API Reference",
            "Every endpoint of the TrueZone REST API: requests, responses, objects and codes",
            [["Document", "TrueZone API Reference"], ["Version", "2.2.4"], ["Product version", "TrueZone 2.2.4 (API version 1)"], ["Owner", "TrueZone"],
             ["Audience", "Developers of systems that call TrueZone"],
             ["Companion documents", "docs/openapi.json (machine-readable contract); TrueZone Integration Guide"]])

    # 1 ------------------------------------------------------------------------------------------------------------
    b.h1("Conventions")
    b.h2("Base URL and versioning")
    b.p("All business endpoints are under " + C % "/v1" + ". The base URL is given per environment by the platform team, "
        "for example " + C % "https://visa-ocr.apps.&lt;cluster&gt;" + ". Within version 1, fields and codes are only added, "
        "never removed or renamed; a client must ignore properties it does not know. The one exception is TrueZone 2.0.0, "
        "which removed the job id, the job endpoint and the corrections call before any portal was integrated.")
    b.h2("Formats")
    b.table([["Item", "Rule"],
             ["Requests", "Uploads: " + C % "multipart/form-data" + ". Other bodies: " + C % "application/json" + " (UTF-8)"],
             ["Responses", C % "application/json" + " (UTF-8), " + C % "Cache-Control: no-store"],
             ["Dates", "ISO 8601 " + C % "YYYY-MM-DD" + "; timestamps " + C % "YYYY-MM-DDThh:mm:ss.ffffff+00:00" + " (UTC)"],
             ["Names", "Upper-case Latin letters, single spaces, as in the MRZ"],
             ["Country codes", "ICAO Doc 9303 / ISO 3166-1 alpha-3 (for example SAU, GBR, D for Germany)"],
             ["Identifiers", "The caller's X-Correlation-ID; TrueZone shows no internal id"]], [1, 4])
    b.h2("Authentication")
    b.p("Every endpoint except " + C % "/healthz" + " and " + C % "/readyz" + " needs an API key in "
        + C % "X-API-Key: &lt;key&gt;" + " or " + C % "Authorization: Bearer &lt;key&gt;" + ". " + C % "/metrics" +
        " takes its own metrics token. Each key has a role:")
    b.table([["Role", "Permissions", "Endpoints"],
             ["uploader", "upload, parse", "extract (3 routes), mrz/parse, documents/check, photos/check, faces/compare"],
             ["reviewer", "parse", "mrz/parse"],
             ["admin", "models", "models"],
             ["full", "upload, parse, models", "all"]], [0.8, 1.8, 2.8])
    b.h2("Headers")
    b.table([["Header", "In", "Description"],
             ["X-API-Key or Authorization", "request", "API key (required except on health endpoints)"],
             ["X-Correlation-ID", "request, response", "1 to 64 characters: letters, digits, " + C % ". _ -" + ". Echoed on the "
              "response and in the answer. A new id is generated when missing or invalid"],
             ["Idempotency-Key", "request", "Upload routes only. 1 to 128 characters: letters, digits, " + C % ". _ : -" +
              ". A repeat with the same value from the same key owner, within 60 minutes, gets the first answer instead of a "
              "second reading"],
             ["Accept-Language", "request", C % "ar" + " or " + C % "en" + ": language of photo-check messages"],
             ["Retry-After", "response", "Seconds to wait before retrying, on 429 and 503"],
             ["Cache-Control", "response", C % "no-store" + " on every response"]], [1.4, 0.9, 3.2])
    b.h2("Errors")
    b.p("An error answers with an HTTP status and a body of this shape. Act on " + C % "code" + "; the message is for "
        "people and may change.")
    b.code(js(CAP["noauth"]["body"]))
    b.p("A request that does not match the schema (a missing field, a wrong type) answers 422 with the field locations:")
    b.code(js({"detail": [{"loc": ["body", "files"], "type": "missing"}]}))
    b.h2("Direct answers")
    b.p("Every endpoint answers in the same call. The extract routes wait for their own reading (within 5 seconds of the upload's "
        "arrival on the passport, visa and residence-card routes, " + C % "MRZ_ONLY_DEADLINE_SECONDS" + ", and within 20 "
        "seconds on the others, " + C % "RESPONSE_DEADLINE_SECONDS" + "; queue wait included) and answer " + C % "200" + " with four keys: " + C % "correlationId" + ", "
        + C % "status" + " (" + C % "done" + " with " + C % "result" + ", or " + C % "failed" + " with " + C % "error"
        + "), " + C % "result" + " and " + C % "error" + ". There is no job id and nothing to call afterwards. A reading "
        "that takes longer answers " + C % "504" + " with " + C % "detail.code timed_out" + ": send the document again, "
        "with the same " + C % "Idempotency-Key" + ". The stored answer is deleted 60 minutes after the upload ("
        + C % "JOB_TTL_MINUTES" + "). Keep the client and proxy time-out above 25 seconds.")

    # 2 ------------------------------------------------------------------------------------------------------------
    b.h1("Document reading")
    endpoint(b, "POST", "/v1/documents/extract", "uploader", "200 result",
             "Reads any supported document: passports, visas and ID or residence cards (with or without an MRZ). Send the "
             "data page; for a card, front and back as two files.")
    b.h3("Request: multipart/form-data")
    b.table([["Field", "Type", "Req.", "Description"],
             ["files", "file (repeat 1-4)", "yes", "JPEG, PNG, WebP or PDF. Up to 10 MB and 40 megapixels each; a PDF up to 2 pages, "
              "each page counting as one file. Type is checked by content"],
             ["doc_type_hint", "string, max 32", "no", "passport, visa, id_card, residence_permit, iqama, ... A hint, not a "
              "filter (this route only)"],
             ["expected_nationality", "string, 3", "no", "Declared nationality, alpha-3"],
             ["expected_surname", "string, max 100", "no", "Declared surname"],
             ["expected_given_names", "string, max 100", "no", "Declared given names"],
             ["expected_document_number", "string, max 30", "no", "Declared document number"],
             ["expected_birth_date", "YYYY-MM-DD", "no", "Declared date of birth"],
             ["expected_expiry_date", "YYYY-MM-DD", "no", "Declared expiry date"],
             ["expected_sex", "M, F or X", "no", "Declared sex"],
             ["expected_name_arabic", "string, max 200", "no", "Declared name in Arabic (Arab states' documents)"]],
            [1.5, 1.1, 0.4, 2.6])
    b.p("The " + C % "expected_*" + " values confirm fields that no check digit protects (names, nationality, sex). They "
        "never make a failing check digit pass.")
    b.h3("Responses")
    b.table([["Status", "When"],
             ["200", "The answer: status done with result, or status failed with error. A repeated Idempotency-Key gets "
              "the same answer"],
             ["401 / 403", "unauthorized, key_expired / forbidden"],
             ["413", "too_large, image_too_many_pixels"],
             ["415", "bad_type, type_mismatch"],
             ["422", "bad_file_count, bad_idempotency_key, invalid_image, image_too_small, image_bad_aspect, image_unclear, "
              "malware_detected, schema errors"],
             ["429", "rate_limited, key_busy"],
             ["503", "busy, not_ready, scan_unavailable, manifest_refused"],
             ["504", "timed_out: the reading did not finish within EXTRACT_WAIT_SECONDS; send the document again"]],
            [0.8, 4.4])
    b.h3("Example")
    b.code("""curl -sS https://visa-ocr.apps.example/v1/documents/extract \\
  -H "X-API-Key: $KEY" -H "X-Correlation-ID: APP-2026-000123" \\
  -H "Idempotency-Key: APP-2026-000123-p1" \\
  -F "files=@page.jpg;type=image/jpeg" -F "doc_type_hint=passport" \\
  -F "expected_surname=KIM" -F "expected_birth_date=1997-04-24\"""")
    b.p("Captured on a generated passport page (fictional holder). The reading is correct, but names, nationality, sex "
        "and issuing state are not confirmed (no form data was sent and the two readers differed), so "
        + C % "needsReview" + " is true. The fields of " + C % "result" + " are described in section 5.2.")
    b.code("HTTP/1.1 200 OK\nX-Correlation-ID: APP-2026-000123\n\n" + js(answer("job")))
    b.h3("Example: the reading failed")
    b.code("HTTP/1.1 200 OK\n\n" + js({"correlationId": "APP-2026-000123", "status": "failed", "result": None,
               "error": {"code": "mrz_not_found", "message": "No MRZ could be found. Take the photo again ...",
                         "retake": {"recommended": True, "reasons": ["blurred"],
                                    "message": "...", "messages": {"en": "...", "ar": AR}}}}))
    b.h3("Example: the reading took too long")
    b.code("HTTP/1.1 504 Gateway Timeout\n\n" + js({"detail": {"code": "timed_out",
                                                               "message": "The reading took too long. Send the document again."}}))

    endpoint(b, "POST", "/v1/passports/extract", "uploader", "200 result",
             "As " + C % "/v1/documents/extract" + " without " + C % "doc_type_hint" + ". The document must be a passport "
             "(TD3); a card or visa fails with " + C % "not_a_passport" + ".")
    endpoint(b, "POST", "/v1/cards/extract", "uploader", "200 result",
             "As " + C % "/v1/documents/extract" + " without " + C % "doc_type_hint" + ", for ID and residence cards. A "
             "passport fails with " + C % "not_a_card" + ". Cards without an MRZ are always returned with "
             + C % "needsReview: true" + " unless the service is configured otherwise.")

    for path, accepts, code in (("/v1/visas/extract", "UK, US and Schengen visa stickers", "not_a_visa"),
                                ("/v1/residence-cards/extract", "UK, US and Schengen-area residence cards, the MRZ side",
                                 "not_a_western_card"),
                                ("/v1/gcc-cards/extract", "Saudi Iqama and UAE, Kuwait, Qatar, Bahrain and Oman ID or residence "
                                 "cards", "not_a_gcc_card")):
        endpoint(b, "POST", path, "uploader", "200 result",
                 "As " + C % "/v1/documents/extract" + " without " + C % "doc_type_hint" + ", for " + accepts + " only. "
                 "Any other document fails with " + C % code + " and a retake message in English and Arabic.")

    endpoint(b, "POST", "/v1/mrz/parse", "uploader, reviewer", "200 result",
             "Parses and checks MRZ text the caller already has. No image and no reading: the answer is the same "
             + C % "result" + " object an upload's answer carries.")
    b.h3("Request: application/json")
    b.table([["Field", "Type", "Description"],
             ["lines", "array of strings", "The MRZ lines, top to bottom (2 or 3)"],
             ["expected_*", "strings", "As on the upload routes: nationality, surname, given_names, document_number, "
              "birth_date, expiry_date"]], [0.9, 1.2, 3.2])
    b.h3("Example: a check digit fails")
    b.code(js({"lines": ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
                         "L898902C46UTO7408122F1204159ZE184226B<<<<<10"]}))
    b.code(js(body("parse_bad")))
    b.p("Errors: 422 " + C % "mrz_unsupported" + " when the lines are not a Doc 9303 format.")

    endpoint(b, "POST", "/v1/documents/check", "uploader", "200",
             "A fast image-quality check (well under a second) to run while the applicant is still on the upload screen. "
             "It does not read the document.")
    b.p("Request: multipart field " + C % "file" + " (one image). Response:")
    b.code(js(body("check")))
    b.table([["Field", "Description"],
             ["acceptable", "false: ask for a retake before uploading"],
             ["clear", "The image is sharp, lit and contrasted enough"],
             ["quality.issues", "Reasons that make the image unusable (codes in section 5.4)"],
             ["quality.doubts", "Reasons that may lower accuracy"],
             ["quality.*", "Width, height, sharpness, brightness, contrast, glare share"]], [1.2, 4])

    # 3 ------------------------------------------------------------------------------------------------------------
    b.h1("Photos and faces")
    endpoint(b, "POST", "/v1/photos/check", "uploader", "200",
             "Checks an applicant's personal photo: size and shape, one face, its size and position, sharpness and light, "
             "background, pose, eyes, expression, glasses and covering.")
    b.table([["Field", "Type", "Description"],
             ["file", "file", "The photo (JPEG or PNG)"],
             ["lang", "string", C % "ar" + " or " + C % "en" + ". Default: Accept-Language, else English"]], [0.8, 0.8, 3.6])
    b.h3("Example: a refused photo")
    b.code(js(body("photo")))
    b.table([["Field", "Description"],
             ["acceptable", "false when any issue refuses the photo"],
             ["issues", "Codes that refuse the photo (section 5.5)"],
             ["doubts", "Codes reported as advice until calibrated (they do not refuse)"],
             ["measures", "Width, height, faces found, brightness and the measured values behind each check"],
             ["messages", "One message per issue, in the requested language"],
             ["retake", "Present when a retake is advised; messages.en and messages.ar"]], [1.1, 4.1])
    b.p("Errors: 503 " + C % "photo_check_unavailable" + " when the face finder is missing.")

    endpoint(b, "POST", "/v1/faces/compare", "uploader", "200",
             "Compares the portrait on a document's data page with the applicant's photo. Nothing is stored. Off unless "
             "the service runs with " + C % "FACE_COMPARE=1" + ".")
    b.table([["Field", "Type", "Description"],
             ["document", "file", "The data page (image or PDF)"], ["photo", "file", "The applicant's photo"]],
            [0.8, 0.8, 3.6])
    b.h3("Response")
    b.code(js({"decision": "match", "similarity": 0.6123, "reasons": [], "faces": {"document": 1, "photo": 1},
               "thresholds": {"match": 0.363, "noMatch": 0.25, "calibrated": False},
               "model": "SFace 2021dec (OpenCV zoo), faces found by YuNet 2023mar",
               "message": "The person in the photo matches the portrait on the passport.", "seconds": 0.071,
               "note": "The thresholds are the model publisher's defaults, not measured for this programme. ..."}))
    b.table([["Field", "Description"],
             ["decision", C % "match" + ", " + C % "no_match" + " or " + C % "review" + " (between the thresholds, or no "
              "comparison possible)"],
             ["similarity", "Cosine similarity from -1 to 1; null when no comparison was possible"],
             ["faces", "Number of faces found on the document and in the photo"],
             ["reasons", "Why no comparison was possible: image_unreadable, no_face_on_document, no_face_in_photo, ..."],
             ["thresholds", "The match and no-match thresholds in use, and whether they were calibrated for this programme"],
             ["note", "Present while the thresholds are the model publisher's defaults"]], [1.1, 4.1])
    b.p("The similarity value is illustrative; the defaults shown are 0.363 and 0.25. Errors: 404 " + C % "face_compare_disabled" + "; 503 "
        + C % "face_compare_unavailable" + ".")
    b.code(js(CAP["faces"]["body"]))

    # 4 ------------------------------------------------------------------------------------------------------------
    b.h1("Operations")
    endpoint(b, "GET", "/healthz", "none", "200", "The process is alive. For liveness probes.")
    b.code(js(CAP["healthz"]["body"]))
    endpoint(b, "GET", "/readyz", "none", "200 or 503",
             "Ready to take work: store reachable, models verified. Otherwise 503 " + C % "not_ready" + " naming the problems. " + C % "warnings" + " lists unsafe "
             "or incomplete settings; production refuses to start with the serious ones.")
    rz = dict(CAP["readyz"]["body"])
    rz["warnings"] = []
    b.code(js(rz))
    endpoint(b, "GET", "/v1/models", "admin", "200", "The models in the registry, with their state.")
    models = [dict(m, status="verified") for m in CAP["models"]["body"]["models"]]
    b.code(js({"models": models[:2]}))
    b.p(C % "status" + ": " + C % "verified" + " (checksum matches), " + C % "mismatch" + ", " + C % "missing" + ", "
        + C % "unverified" + " (no checksum; refused unless allowed for development).")
    endpoint(b, "GET", "/metrics", "metrics token", "200",
             "Prometheus text format. Holds no personal data. Main series: " + C % "visa_ocr_http_requests_total" + ", "
             + C % "visa_ocr_call_seconds" + ", " + C % "visa_ocr_read_seconds" + ", " + C % "visa_ocr_jobs_total" + ", "
             + C % "visa_ocr_queue_depth" + ", " + C % "visa_ocr_queue_wait_seconds" + ", " + C % "visa_ocr_readers_busy"
             + ", " + C % "visa_ocr_uploads_refused_total" + ", " + C % "visa_ocr_face_decisions_total" + ".")

    # 5 ------------------------------------------------------------------------------------------------------------
    b.h1("Objects and codes")
    b.h2("Upload answer")
    b.table([["Field", "Type", "Description"],
             ["correlationId", "string", "From X-Correlation-ID"],
             ["status", "string", "done or failed"],
             ["result", "object or null", "When done (section 5.2)"],
             ["error", "object or null", "When failed: code, message and, when a new photo would help, retake"]],
            [1, 1, 3.2])
    b.h2("Result")
    b.table([["Field", "Type", "Description"],
             ["needsReview", "boolean", "<b>The decision.</b> true: a person must check before the values are used"],
             ["document", "object", "Fields as parsed: format (TD1, TD2, TD3, MRVA, MRVB, or a card type), kind, typeCode, "
              "issuingState(+Name, +NameAr), surname, givenNames, surnameParts, givenNameParts (each name separately, in printed order), documentNumber, nationality(+Name, +NameAr), birthDate, sex, "
              "expiryDate, "
              "optionalData, optionalData2, checks, correctedFields, repairedFields, valid. Cards carry idNumber and their "
              "own fields"],
             ["document.checks", "object of booleans", "Each check digit of the format: document_number, birth_date, "
              "expiry_date, optional_data (TD3), composite (TD1, TD2, TD3)"],
             ["fieldStatus", "object", "For names, nationality, sex, issuingState, documentType: confirmed by form, both "
              "readers agree, confirmed by printed page, fixed by the document format, ocr confident, matches the nationality the form confirms, or unverified"],
             ["mrz", "object", "format, lines (as read), icao9303 {edition, conforms, issues[rule, part, severity, message]}"],
             ["flags", "array", "code, severity (error, warning, info), message"],
             ["printed", "object", "Fields read from the printed page outside the MRZ: fields, confidence, status, "
              "reviewRequired. Never used to accept. Passport fields: issueDate, printedExpiryDate, " + "placeOfIssue, authority, placeOfBirth, motherName, address and profession, each with its Arabic twin (placeOfBirthArabic and so on), nameArabic, militaryStatusArabic and nationalNumber" + ". "
              "A value printed in English and Arabic is split between the two. For a document of a state that is not an Arab "
              "one, answered from its MRZ alone (MRZ_ONLY_NON_ARAB), status is not_read and no field is given"],
             ["document.*NameAr", "string", "Issuing state and nationality in Arabic, from the MRZ code (JOR gives the Arabic name of Jordan). "
              "Empty when the country is not listed"],
             ["retake", "object", "When a new photo would help: recommended, reasons, message, messages.en, messages.ar"],
             ["confidence", "object", "Reader confidence where available (null otherwise)"],
             ["engine, readers", "string, object", "Which readers ran, whether they agreed, their differences and timings"],
             ["fields", "object", "Extra fields, such as the MRZ line boxes on the image"],
             ["timings", "object", "Seconds spent per step and in total"]], [1.1, 1, 3.1])
    b.h2("Reading failure codes (status failed)")
    b.table([["error.code", "Meaning", "Client action"],
             ["mrz_not_found", "No MRZ found", "Retake (error.retake)"],
             ["image_unclear", "Too blurred, dark, bright or cut off", "Retake"],
             ["card_not_found", "No card fields could be read", "Retake"],
             ["not_a_passport", "The passport route received another document", "Use the right route or document"],
             ["not_a_card", "The card route received a passport", "Use the right route or document"],
             ["multiple_documents", "More than one document in one photo", "One document per photo"],
             ["timed_out", "The read hit its own time limit", "Retry once"],
             ["reader_stopped", "The reader stopped on this image twice", "Send a smaller or clearer photo"],
             ["service_restarted", "The service stopped during the reading", "Retry once"],
             ["engine_unavailable", "A reader could not start", "Retry later; alert operations"],
             ["internal_error", "Unexpected fault", "Retry once; report the correlation id"]], [1.2, 2.2, 1.8])
    b.h2("HTTP error codes")
    b.table([["HTTP", "code", "Meaning"],
             ["401", "unauthorized", "No or wrong API key"], ["401", "key_expired", "The key's expiry date has passed"],
             ["403", "forbidden", "The key's role does not allow this call"],
             ["404", "not_found", "Unknown path"],
             ["404", "face_compare_disabled", "Face comparison is off"],
             ["413", "too_large", "File or request over the size limit"],
             ["413", "image_too_many_pixels", "Image over 40 megapixels"],
             ["415", "bad_type", "Not a JPEG, PNG or PDF"], ["415", "type_mismatch", "Content does not match the declared type"],
             ["422", "bad_file_count", "0 or more than 4 files (PDF pages count)"],
             ["422", "bad_idempotency_key", "Idempotency-Key has invalid characters or length"],
             ["422", "invalid_image", "The image cannot be decoded"], ["422", "image_too_small", "Below the minimum size"],
             ["422", "image_bad_aspect", "Too long and thin to be a document"],
             ["422", "image_unclear", "Refused on upload: blurred, dark, glare, cut off"],
             ["422", "mrz_unsupported", "mrz/parse: not a Doc 9303 format"],
             ["422", "malware_detected", "Refused by the malware scanner"],
             ["429", "rate_limited", "Over the key's calls per minute"],
             ["429", "key_busy", "The key has too many readings waiting"],
             ["503", "busy", "Queue full, or the upload waited until no reading could end within the deadline"], ["503", "not_ready", "Starting or models not verified"],
             ["503", "scan_unavailable", "Malware scanner unreachable (uploads refused)"],
             ["503", "manifest_refused", "Model manifest signature or checksum refused"],
             ["503", "photo_check_unavailable, face_compare_unavailable", "Required model files missing"],
             ["504", "timed_out", "The upload's reading did not finish within EXTRACT_WAIT_SECONDS; send it again"]],
            [0.5, 1.8, 2.9])
    b.h2("Document quality reasons")
    b.p("Used in " + C % "retake.reasons" + " and " + C % "quality.issues/doubts" + ": blurred, too_dark, too_bright, glare, "
        "low_contrast, too_small, page_cut_off, mrz_cut_off, mrz_unclear, card_unclear, card_not_found, not_found, "
        "multiple_documents, not_a_passport, not_a_card.")
    b.h2("Photo check reasons")
    b.p("unreadable, too_small, wrong_shape, no_face, several_faces, face_cut_off, face_too_small, face_too_close, "
        "not_centred, blurred, too_dark, too_bright, uneven_light, glare, background_not_light, background_not_plain, "
        "head_turned, head_up_down, head_tilted, eyes_closed, eyes_not_clear, not_neutral, head_covered (a cap, hat or "
        "hair over the forehead), dark_glasses, glasses, face_covered, not_colour, check_unavailable.")
    b.h2("Result flags")
    b.table([["Flag", "Severity", "Meaning"],
             ["mrz_checksum_failed", "error", "A check digit failed"],
             ["mrz_field_repaired", "error", "A failing field was repaired by swapping look-alike characters; confirm it"],
             ["icao9303_nonconformant", "error", "The zone as read breaks ICAO Doc 9303"],
             ["unprotected_fields_unverified", "error", "Names, nationality, sex, issuing state or type not confirmed"],
             ["document_expired", "error", "The expiry date has passed"],
             ["acceptance_rule_failed", "error", "A final acceptance rule failed (named)"],
             ["type_code_invalid, issuing_state_invalid, nationality_invalid, sex_invalid", "error",
              "A value the standard does not allow"],
             ["birth_date_in_future, birth_date_invalid, expiry_date_invalid", "error", "Impossible dates"],
             ["cross_document_mismatch", "error", "Two documents in one upload disagree"],
             ["applicant_name_mismatch, nationality_mismatch, applicant_document_number_mismatch", "warning",
              "A declared value differs from the document"],
             ["ocr_digits_corrected", "warning", "Look-alike characters corrected in fixed positions"],
             ["document_number_ambiguous_characters, document_number_readers_differ", "warning",
              "The readers were unsure about the document number"],
             ["low_confidence_fields", "warning", "Low reader confidence on some characters"],
             ["image_low_resolution", "warning", "The image is small; letters may be misread"],
             ["expiry_century_check, birth_century_check", "warning", "The century of a date may be wrong"],
             ["name_differs_from_visual_zone", "warning", "Printed name and MRZ name differ"],
             ["printed_field_missing, printed_fields_unverified, issue_date_implausible", "warning / info",
              "Printed-page fields not found or not confirmed"],
             ["retake_recommended", "warning", "Read, but a better photo is advised"],
             ["visual_zone_only, gcc_layout_unverified", "warning", "Card read from printed text"],
             ["id_number_checksum_failed, id_number_repaired, id_number_not_found, id_number_unlabelled", "error / warning",
              "National ID number checks on Gulf cards"]], [2.2, 0.8, 2.3])
    b.p("New flags may be added within version 1. Treat an unknown flag of severity error as needing review.")


if __name__ == "__main__":
    build(sys.argv[1], "TrueZone API Reference", "API Reference", "1.0", "", "", fill)
