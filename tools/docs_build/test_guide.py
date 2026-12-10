"""TrueZone test guide (PDF)."""
import sys

from common import build

C = "<font face='Courier'>%s</font>"
from common import S as _S
from reportlab.lib.styles import ParagraphStyle
S_SMALL = ParagraphStyle("small_cell", parent=_S["cell"], fontSize=7.6, leading=9.6)


PACK = sys.argv[2] if len(sys.argv) > 2 else "test-pack"
EXAMPLES = [
    ("passport_td3.png", "TD3 passport, SPECIMEN NORA SAMPLE, SAU, number 481937265. Cases F01 to F03, F07 to F10, F15, S01 to S13"),
    ("visa_mrva.png", "MRV-A visa sticker, number 736482915. Case F04"),
    ("visa_mrvb.png", "MRV-B visa sticker, number 529174836. Case F04"),
    ("card_td1.png", "TD1 residence permit, number 837261945. Cases F05, F08"),
    ("card_td2.png", "TD2 identity card, number 612948375. Case F05"),
    ("residence_card_front.png", "Gulf residence card front without MRZ, ID 2612428256. Case F06"),
    ("passport_td3_blurred.jpg", "The passport, blurred: refused on upload. Cases F15, F16"),
    ("photo_no_face.jpg", "A photo without a face. Cases F17, F18"),
]


def fill(b):
    b.cover("Test Guide",
            "How to test TrueZone: test levels, data rules, commands, test cases, pass criteria and reporting",
            [["Document", "TrueZone Test Guide"], ["Version", "2.2.1"], ["Product version", "TrueZone 2.2.1"], ["Owner", "TrueZone"],
             ["Audience", "Test team, portal integration testers, server and platform teams, engineering"],
             ["Companion documents", "TrueZone Integration Guide; TrueZone API Reference; TrueZone Architecture Document; "
              "release/DEPLOYMENT.txt"]])

    # 1 ------------------------------------------------------------------------------------------------------------
    b.h1("Purpose and test levels")
    b.p("This guide says how TrueZone (technical name visa-ocr) is tested, from the automated tests that run on every "
        "change to the measurements on real documents and on the target cluster. Each level names its command, what it "
        "proves, who runs it and when it passes.")
    b.table([["#", "Level", "Proves", "Who", "When"],
             ["1", "Automated tests (CI)", "Parsing, check digits, rules, API behaviour, security fixes", "Engineering, CI",
              "Every change"],
             ["2", "Accuracy on generated documents", "Reading from images does not get worse", "Engineering, CI",
              "Every change"],
             ["3", "ICAO Doc 9303 conformance", "MRZ rules of Parts 3 to 7", "Engineering, CI", "Every change"],
             ["4", "Functional API tests", "Each endpoint and outcome works as documented", "Test team", "Each release"],
             ["5", "Security and negative tests", "Bad input is refused; data is protected", "Test team, security", "Each release"],
             ["6", "Offline and release proofs", "The image runs with no network, in the production set-up", "Engineering",
              "Each release build"],
             ["7", "Deployment verification", "The installed service works on the target servers", "Server team",
              "Each installation"],
             ["8", "Performance and capacity", "Response times and throughput at the agreed load", "Platform team",
              "Before go-live, after sizing changes"],
             ["9", "Accuracy on real documents", "The go-live accuracy bar", "Programme, engineering", "Before go-live, "
              "during the pilot"],
             ["10", "Photo checks and face comparison", "Limits calibrated on the programme's own photos", "Programme, "
              "engineering", "Before switching them to refuse"]], [0.3, 1.6, 2.4, 1.2, 1.1])

    # 2 ------------------------------------------------------------------------------------------------------------
    b.h1("Test data rules")
    b.table([["Data", "Where it may be used", "Source"],
             ["Generated documents (fictional holders, check digits computed)", "Everywhere, including CI and shared reports",
              "tools/make_scenarios.py, tools/e2e_accuracy.py, tools/load_test.py --make-sample"],
             ["Official specimens (ICAO Doc 9303 specimens, issuers' published specimens)", "Everywhere",
              "tests/test_icao9303.py; issuers' publications"],
             ["Consented real documents", "Only on the machine that holds them (the build Mac or the programme's "
              "secure host). Never in Git, CI, development or integration environments, or any cloud service",
              "The programme, with consent recorded"],
             ["Consented personal photos", "As real documents", "The programme"]], [2, 2.6, 1.8])
    b.bullets([
        "Reports carry counts, rates and reason codes only. Never paste images, names, numbers or dates from real documents "
        "into tickets, chats or documents.",
        "Folders of real documents stay outside the project folder (for example " + C % "~/Development/visa-ocr-testdata" +
        ") with owner-only permissions; the tools create their output folders that way.",
        "A value typed as the truth must be read from the document itself, never copied from the service's reading."])

    # 3 ------------------------------------------------------------------------------------------------------------
    b.h1("Set-up")
    b.h2("Development machine")
    b.code("""cd ~/Development/visa-ocr
source .venv/bin/activate          # Python 3.12 with requirements.txt and requirements-dev.txt""")
    b.p("On Windows (PowerShell), in the project folder: .venv\\Scripts\\Activate.ps1. Tesseract with the Arabic and "
        "English models must be on PATH; docs/WINDOWS_AND_LINUX.md has the set-up for both systems. The bash scripts "
        "(build_release.sh, offline_selftest.sh) run on Linux or macOS, or in WSL on Windows.")
    b.p("Docker Desktop is needed only for level 6. PostgreSQL is needed for the database part of level 1 (the tests use "
        "SQLite and memory stores otherwise).")
    b.h2("Tools")
    b.table([["Tool", "Use"],
             [C % "python -m pytest -q", "Automated tests (level 1, 3)"],
             [C % "tools/accuracy_gate.py", "Pass/fail accuracy on generated documents (level 2)"],
             [C % "tools/e2e_accuracy.py, tools/score_e2e.py", "Accuracy per format on a generated hold-out set (level 2)"],
             [C % "tools/make_scenarios.py, tools/run_scenarios.py", "Generated scenario images and their report (level 2); "
              "own images with --real-dir (level 9)"],
             [C % "tools/compliance_check.py", "Re-checks every compliance requirement against the code"],
             [C % "tools/export_openapi.py --check", "The OpenAPI file matches the code"],
             [C % "tools/build_release.sh", "Release image with offline and production proofs (level 6)"],
             [C % "tools/offline_selftest.sh", "Offline proof without Docker, in a network namespace (level 6)"],
             [C % "tools/load_test.py, tools/capacity_test.py", "Load, response times, throughput (level 8); "
              "capacity_test.py --deadline 20 --require-all fails unless every upload is answered within 20 s"],
             [C % "tools/read_folder.py, tools/accuracy_real.py", "Real-document reading, review and scoring (level 9)"],
             [C % "tools/calibrate_photos.py, tools/face_benchmark.py", "Photo-check limits; face comparison error rates "
              "(level 10)"]], [2.3, 3])

    b.h2("Test pack")
    b.p("The functional and security cases use a test pack of example files. Every holder in it is fictional (SPECIMEN, or "
        "the ICAO Doc 9303 specimen holder of Utopia); nothing in it is a real document, so it may be used in any environment "
        "and shared freely. Build it from the project folder:")
    b.code("python tools/make_test_pack.py test-pack")
    b.table([["Folder", "Content"],
             [C % "images/", "Documents to upload: TD3 passport, MRV-A and MRV-B visas, TD1 and TD2 cards, a Gulf residence card "
              "front, a blurred page, a one-page PDF, and a photo without a face (examples in Appendix B)"],
             [C % "refused/", "Files the upload checks must refuse: a text file named .jpg, a corrupt JPEG, a tiny image, a long "
              "thin strip, an image over 40 megapixels, a file over 10 MB, a three-page PDF"],
             [C % "mrz/", "JSON bodies for POST /v1/mrz/parse: a valid zone, one with a failing check digit, one that breaks "
              "Doc 9303, the expired ICAO specimen, a name mismatch, and the five Doc 9303 specimens"],
             [C % "expected_passport_td3.json", "The values to send as expected_* with images/passport_td3.png"]], [1.3, 4])
    b.p("Personal photos are not in the pack: the photo check and the face comparison need consented photos of real "
        "people.")

    # scenarios ----------------------------------------------------------------------------------------------------
    b.h1("End-to-end scenarios: happy and unhappy paths")
    b.p("Each scenario follows one applicant or operator journey through the portal and TrueZone, end to end. Run them in "
        "the integration environment with the test pack, together with the portal. The case IDs point to the detailed "
        "checks of levels 4 and 5.")
    b.h2("Happy paths")
    b.table([["ID", "Scenario", "Steps and API", "Example", "Expected outcome", "Cases"],
             ["H1", "Passport accepted automatically", "Portal sends the passport with the form data: POST "
              "/v1/documents/extract; the same call answers with the result", C % "passport_td3.png" + " + " +
              C % "expected_passport_td3.json", "done, needsReview false; the portal fills the fields", "F01, F09"],
             ["H2", "Visa sticker accepted", "Same flow with the visa", C % "visa_mrva.png" + ", " + C % "visa_mrvb.png",
              "done, needsReview false", "F04"],
             ["H3", "Residence or ID card read", "POST /v1/cards/extract with the card", C % "card_td2.png",
              "done; the card's fields", "F05"],
             ["H4", "Data page sent as PDF", "Upload the one-page PDF", C % "passport_one_page.pdf", "done, the same values "
              "as the image", "F07"],
             ["H5", "Applicant retries after a lost answer", "Same upload sent twice with one Idempotency-Key",
              C % "passport_td3.png", "One reading; the second call gets the same answer", "F10"],
             ["H6", "Quick check before upload", "POST /v1/documents/check on the phone photo", C % "passport_td3.png",
              "acceptable true; the portal lets the upload go ahead", "F15"],
             ["H7", "Answer in one call", "Upload the passport and read the answer of the same call", C % "passport_td3.png",
              "200 with correlationId, status, result, error; no jobId and no second call", "F09"],
             ["H8", "MRZ text from a counter reader", "POST /v1/mrz/parse with the lines", C % "mrz/valid_td3.json",
              "valid true, icao9303.conforms true, needsReview false", "F24"],
             ["H9", "Operations check after a deploy", "GET /healthz, /readyz, /v1/models", "None", "ok; ready; every model "
              "verified", "F22, F23"]], [0.3, 1.1, 1.6, 1.2, 1.3, 0.55], font=S_SMALL)
    b.h2("Unhappy paths")
    b.table([["ID", "Scenario", "Steps and API", "Example", "Expected outcome and portal action", "Cases"],
             ["U1", "Blurred photo", "Upload a blurred page", C % "passport_td3_blurred.jpg", "422 image_unclear; the portal "
              "shows retake.messages in Arabic or English and asks for a new photo", "F16"],
             ["U2", "Form data does not match", "Upload with a different expected_surname", C % "passport_td3.png",
              "done, needsReview true, applicant_name_mismatch; the case goes to the review queue", "F03"],
             ["U3", "Misread or altered MRZ", "mrz/parse with one digit changed", C % "mrz/check_digit_fails.json",
              "valid false, mrz_checksum_failed; review", "F24"],
             ["U4", "Expired document", "mrz/parse with the expired specimen", C % "mrz/expired_icao_specimen.json",
              "document_expired; review; the business rule decides", "F12"],
             ["U5", "Zone not ICAO conformant", "mrz/parse with state ZZZ", C % "mrz/not_icao_state_zzz.json",
              "icao9303_nonconformant; review", "F14"],
             ["U6", "Wrong document for the step", "Card sent on the passport route", C % "card_td1.png",
              "failed not_a_passport; the portal asks for the passport", "F08"],
             ["U7", "Gulf card without MRZ", "Upload the residence card front", C % "residence_card_front.png",
              "done, needsReview true, visual_zone_only; always reviewed", "F06"],
             ["U8", "Unusable file", "Upload a text file, corrupt JPEG, tiny or thin image, huge file",
              C % "refused/" + " files", "415, 413 or 422 with its code (or 200 failed invalid_image); the portal asks for "
              "another file", "S07 to S10"],
             ["U9", "Too many pages or files", "Three-page PDF; five files", C % "passport_three_pages.pdf",
              "422 pdf_too_many_pages; 422 bad_file_count", "F07, S09"],
             ["U10", "Photo without a face", "POST /v1/photos/check", C % "photo_no_face.jpg", "acceptable false, no_face, "
              "message in the applicant's language", "F17, F18"],
             ["U11", "Bad or expired key", "Any call with a wrong or expired key", "Any", "401; configuration fault, alert "
              "operations, no retry", "S01, S02"],
             ["U12", "Too many calls", "Burst above the key's limit", C % "mrz/valid_td3.json", "429 with Retry-After; the "
              "portal backs off and succeeds", "S06"],
             ["U13", "Service busy or starting", "Uploads while the queue is full or the service starts", "Any", "503 busy "
              "or not_ready with Retry-After; the portal retries with backoff", "Level 8"],
             ["U14", "Worker lost during a read", "Delete a worker pod while a document is read", C % "passport_td3.png",
              "Answer from another worker, or failed service_restarted (or 504) and retried once", "Level 8"],
             ["U15", "Reading takes too long", "Upload while readings are slower than EXTRACT_WAIT_SECONDS", C % "passport_td3.png",
              "504 timed_out; the portal sends it again with the same Idempotency-Key", "F11"],
             ["U16", "Calls removed in 2.0.0", "GET /v1/jobs/{id}; POST /v1/jobs/{id}/corrections", "None",
              "404 or 405: the portal must not call them", "F20"],
             ["U17", "Face comparison not enabled", "POST /v1/faces/compare", C % "passport_td3.png", "404 "
              "face_compare_disabled; the portal skips the step", "F19"]], [0.35, 1.05, 1.45, 1.2, 1.55, 0.5], font=S_SMALL)
    b.p("Arabic details: a passport of an Arab state (for example Jordan, Egypt, Saudi Arabia) returns the Arabic values "
        "printed on its page under " + C % "result.printed.fields" + " (case F25), and the country names in Arabic under "
        + C % "result.document" + ". A real passport is tested on the test team's own machine and never sent elsewhere.")
    b.h3("Arabic details on real passports")
    b.p("To measure how well the Arabic is read across many passports, on the test team's own machine (nothing leaves it):")
    b.bullets(["<b>Read the folder:</b> " + C % "python tools/read_folder.py &lt;passports&gt; --out &lt;results&gt; --review-page"
               + ". summary.txt counts, per issuing state, on how many passports each Arabic field was found (counts only).",
               "<b>Confirm:</b> open review.html, correct each value (Arabic is typed right to left), press Confirm, then "
               "Save sheet and put sheet.csv back in the results folder.",
               "<b>Score:</b> " + C % "python tools/read_folder.py &lt;passports&gt; --out &lt;results&gt; --make-labels" + ", then "
               + C % "python tools/accuracy_real.py &lt;passports&gt; --labels &lt;results&gt;/labels.json" + ". The report gives the "
               "accuracy of every field and arabicFields (all Arabic fields together); Arabic is compared with its letter "
               "forms unified (ة and ه, ى and ي, the forms of alef)."])

    # 4 ------------------------------------------------------------------------------------------------------------
    b.h1("Level 1: automated tests")
    b.code("""python -m pytest -q                                   # all tests, about 2 minutes
TEST_DATABASE_URL=postgresql://user:pw@127.0.0.1:5432/visa python -m pytest -q   # also the PostgreSQL store
python -m pyflakes app tools tests && python -m mypy && python -m bandit -q -r app -ll -c bandit.yaml
python tools/export_openapi.py --check
python tools/compliance_check.py --json compliance.json""")
    b.table([["Check", "Passes when"],
             ["Test suite", "0 failures. About 625 tests; some are skipped without PostgreSQL or optional packages"],
             ["PostgreSQL store", "0 failures with TEST_DATABASE_URL set"],
             ["Static checks", "pyflakes and mypy clean; bandit reports no medium or high finding"],
             ["OpenAPI", "docs/openapi.json matches the code"],
             ["Compliance check", "Every code requirement evidenced, every check passes"]], [1.4, 4])
    b.p("CI runs all of these on every push (" + C % ".github/workflows/ci.yml" + "). A red CI run blocks the release.")

    # 5 ------------------------------------------------------------------------------------------------------------
    b.h1("Level 2: accuracy on generated documents")
    b.p("Generated documents are a regression guard: they show that a change did not make reading worse. They are not an "
        "accuracy claim for real documents (level 9).")
    b.code("""python tools/accuracy_gate.py                      # exit 1 if a threshold is missed
E2E_SEED=5000 python tools/e2e_accuracy.py 12 /tmp/e2e.json   # 240 documents, hold-out seed
python tools/score_e2e.py /tmp/e2e.json             # per format: correct, sent to review, wrong
python tools/make_scenarios.py && python tools/run_scenarios.py   # scenario matrix: types x photo conditions""")
    b.table([["Measure", "Threshold (config/acceptance.json)", "Last result"],
             ["Fully correct", "at least 80%", "90.0% (gate); TD1 cards 96%"],
             ["Not read", "at most 3%", "within"],
             ["Wrong and accepted without review (silent wrong)", "0", "0"]], [2.2, 1.8, 1.6])
    b.p("A silent wrong read fails the level whatever the other figures are.")

    # 6 ------------------------------------------------------------------------------------------------------------
    b.h1("Level 3: ICAO Doc 9303 conformance")
    b.code("python -m pytest -q tests/test_icao9303.py        # 32 tests")
    b.p("The tests parse the five Doc 9303 specimen zones (TD1, TD2, TD3, MRV-A, MRV-B) and zones built with their check "
        "digits worked out by the rule, and prove each rule: character set, check digits (weights 7-3-1), composite ranges, "
        "long document numbers, dates including unknown day or month of birth, sex, state codes, names and document code "
        "letters. Rules and tests are listed in docs/ICAO9303_CONFORMANCE.md.")
    b.h2("Manual check through the API")
    b.code("""curl -sS https://<host>/v1/mrz/parse -H "X-API-Key: $KEY" -H "Content-Type: application/json" \\
  -d @test-pack/mrz/valid_td3.json""")
    b.p("Passes when every value of " + C % "document.checks" + " is true and " + C % "mrz.icao9303.conforms" + " is true. "
        "Send " + C % "test-pack/mrz/check_digit_fails.json" + " (one digit of the document number changed): "
        + C % "document.valid" + " becomes false and the flag " + C % "mrz_checksum_failed" + " appears.")

    # 7 ------------------------------------------------------------------------------------------------------------
    b.h1("Level 4: functional API tests")
    b.p("Run against the integration environment with the files of the test pack (section 3.3). Each case names the API, "
        "the example file and the expected answer; the API Reference gives the full response shapes. Record the correlation "
        "id of each run. Upload routes answer 200 in the same call with exactly " + C % "correlationId" + ", " + C % "status"
        + ", " + C % "result" + " and " + C % "error" + ": no job id and nothing to call afterwards. A reading that takes "
        "longer than 20 s answers 504 " + C % "timed_out" + ". "
        "The reading results below were checked against build d6744b7 with this pack and are the same in 2.1.0.")
    E = lambda f: C % f
    rows = [["ID", "API", "Case", "Example (test pack)", "Expected"],
            ["F01", "POST /v1/documents/extract", "TD3 passport with matching expected_* values",
             E("images/passport_td3.png") + " + values in " + E("expected_passport_td3.json"),
             "200 done in the same call, needsReview false, no flag"],
            ["F02", "POST /v1/documents/extract", "Same passport, no expected_* values", E("images/passport_td3.png"),
             "done; accepted when both readers agree (fieldStatus: both readers agree), otherwise needsReview true with "
             "unprotected_fields_unverified"],
            ["F03", "POST /v1/documents/extract", "Same passport, expected_surname=SOMEONE", E("images/passport_td3.png"),
             "done, needsReview true, applicant_name_mismatch"],
            ["F04", "POST /v1/documents/extract", "Visa stickers MRV-A and MRV-B",
             E("images/visa_mrva.png") + ", " + E("images/visa_mrvb.png"),
             "done; checks without composite; numbers 736482915 and 529174836"],
            ["F05", "POST /v1/cards/extract", "TD1 and TD2 cards", E("images/card_td1.png") + ", " + E("images/card_td2.png"),
             "done; numbers 837261945 and 612948375 (a card may go to review when a character is ambiguous)"],
            ["F06", "POST /v1/documents/extract (doc_type_hint=iqama)", "Gulf residence card front, no MRZ",
             E("images/residence_card_front.png"), "done, needsReview true, visual_zone_only; ID 2612428256"],
            ["F07", "POST /v1/documents/extract", "PDF of one page; PDF of three pages",
             E("images/passport_one_page.pdf") + ", " + E("refused/passport_three_pages.pdf"),
             "One page read (481937265); three pages: 422 pdf_too_many_pages"],
            ["F08", "POST /v1/passports/extract; POST /v1/cards/extract", "Card on the passport route; passport on the card "
             "route", E("images/card_td1.png") + ", " + E("images/passport_td3.png"), "failed not_a_passport; failed not_a_card"],
            ["F09", "POST /v1/documents/extract", "Shape of the answer", E("images/passport_td3.png"),
             "200 with exactly correlationId, status, result, error; no jobId, createdAt or reused"],
            ["F10", "POST /v1/documents/extract", "Same upload twice with the same Idempotency-Key", E("images/passport_td3.png"),
             "The same answer both times; the second comes at once"],
            ["F11", "POST /v1/documents/extract", "Reading longer than the wait (test instance with EXTRACT_WAIT_SECONDS=5 "
             "and five uploads sent together)", E("images/passport_td3.png"), "504 detail.code timed_out for the uploads "
             "still waiting; a repeat with the same Idempotency-Key answers 200 once its reading is done"],
            ["F12", "POST /v1/mrz/parse", "Expired ICAO specimen", E("mrz/expired_icao_specimen.json"),
             "valid true, needsReview true, document_expired"],
            ["F13", "POST /v1/mrz/parse", "The five Doc 9303 specimens, one call each", E("mrz/icao_specimens.json"),
             "Every check passes; icao9303.conforms true"],
            ["F14", "POST /v1/mrz/parse", "Zone with state code ZZZ (check digits correct)", E("mrz/not_icao_state_zzz.json"),
             "icao9303.conforms false, icao9303_nonconformant, needsReview true"],
            ["F15", "POST /v1/documents/check", "Sharp page; blurred page",
             E("images/passport_td3.png") + ", " + E("images/passport_td3_blurred.jpg"), "acceptable true; acceptable false"],
            ["F16", "POST /v1/documents/extract", "Blurred page uploaded", E("images/passport_td3_blurred.jpg"),
             "422 image_unclear with retake.messages.en and .ar"],
            ["F17", "POST /v1/photos/check (lang=ar)", "Photo check in Arabic", E("images/photo_no_face.jpg"),
             "messages in Arabic"],
            ["F18", "POST /v1/photos/check", "No face; two faces", E("images/photo_no_face.jpg") + "; a consented photo of "
             "two people", "acceptable false: no_face; several_faces"],
            ["F19", "POST /v1/faces/compare", "Face comparison while off", E("images/passport_td3.png") + " as both files",
             "404 face_compare_disabled"],
            ["F20", "GET /v1/jobs/{id}; POST /v1/jobs/{id}/corrections", "Calls removed in 2.0.0", "Any 32-character id",
             "404 or 405"],
            ["F21", "POST /v1/passports/extract; POST /v1/cards/extract", "Shape of the answer on the passport and card routes",
             E("images/passport_td3.png") + ", " + E("images/card_td2.png"), "200 with the same four keys as F09"],
            ["F22", "GET /v1/models", "Model list (admin key)", "None", "Each model with status verified"],
            ["F23", "GET /healthz; GET /readyz", "Health and readiness", "None", "200; ready, no warning in production"],
            ["F24", "POST /v1/mrz/parse", "Valid zone with matching expected_* values; one digit changed",
             E("mrz/valid_td3.json") + ", " + E("mrz/check_digit_fails.json"),
             "valid true, no flag; valid false, mrz_checksum_failed, needsReview true"],
            ["F25", "POST /v1/passports/extract", "Passport of an Arab state with details printed in English and Arabic",
             "A passport of an Arab state (sample on the test machine)", "200 done; document.issuingStateNameAr and "
             "nationalityNameAr in Arabic; printed.fields holds nameArabic and, where printed, placeOfBirth with "
             "placeOfBirthArabic, motherName with motherNameArabic, authority with authorityArabic; printed.reviewRequired true"],
            ["F26", "POST /v1/visas/extract", "Visa sticker; passport page", E("images/visa_mrva.png") + ", "
             + E("images/passport_td3.png"), "A UK, US or Schengen visa: done. The specimen visa (state UTO) and the passport: "
             "failed not_a_visa, with retake messages in English and Arabic"],
            ["F27", "POST /v1/residence-cards/extract", "Passport page on the residence-card route", E("images/passport_td3.png"),
             "failed not_a_western_card"],
            ["F28", "POST /v1/gcc-cards/extract", "Gulf residence card front; passport page",
             E("images/residence_card_front.png") + ", " + E("images/passport_td3.png"),
             "done, needsReview true; failed not_a_gcc_card"],
            ["F29", "POST /v1/passports/extract", "Small phone photo of a passport (under 1,300 px wide)",
             "A small passport photo (sample on the test machine)", "200 done; surname and given names whole, first and last "
             "letters kept; flag image_low_resolution when the reading goes to review"],
            ["F30", "POST /v1/passports/extract", "Passport whose names have several parts",
             E("images/passport_td3.png"), "document.surnameParts and givenNameParts list each name in printed order"],
            ["F31", "POST /v1/mrz/parse", "Zone of a German passport (issuing state and nationality D)",
             "The ICAO specimen zone P&lt;D&lt;&lt;MUSTERMANN&lt;&lt;ERIKA", "nationality D, nationalityIso DEU, issuingStateIso DEU; "
             "a stateless zone (XXA) gives an empty nationalityIso"]]
    b.table(rows, [0.35, 1.25, 1.35, 1.35, 1.7], font=S_SMALL)

    # 8 ------------------------------------------------------------------------------------------------------------
    b.h1("Level 5: security and negative tests")
    b.table([["ID", "API", "Case", "Example (test pack)", "Expected"],
             ["S01", "Any /v1 endpoint", "No key; wrong key", E("images/passport_td3.png"), "401 unauthorized"],
             ["S02", "Any /v1 endpoint", "Expired key", E("images/passport_td3.png"), "401 key_expired"],
             ["S03", "POST /v1/documents/extract; GET /v1/models", "Reviewer key uploading; uploader key reading models",
              E("images/passport_td3.png"), "403 forbidden"],
             ["S04", "POST /v1/documents/extract", "Uploader B repeats uploader A's Idempotency-Key value",
              E("images/passport_td3.png") + " (A), " + E("images/card_td2.png") + " (B)",
              "B gets its own reading, never A's answer"],
             ["S05", "Any /v1 endpoint", "Wrong keys repeated from one address", "None", "429 after the limit, with "
              "Retry-After"],
             ["S06", "POST /v1/mrz/parse", "Calls above the key's rate limit", E("mrz/valid_td3.json"), "429 rate_limited, "
              "Retry-After"],
             ["S07", "POST /v1/documents/extract", "A text file named .jpg", E("refused/not_an_image.jpg"), "415 type_mismatch"],
             ["S08", "POST /v1/documents/extract", "File over 10 MB; image over 40 megapixels",
              E("refused/too_large.jpg") + ", " + E("refused/too_many_pixels.png"), "413 too_large; 413 image_too_many_pixels"],
             ["S09", "POST /v1/documents/extract", "No file; five files", E("images/passport_td3.png") + " five times",
              "422 (schema error); 422 bad_file_count"],
             ["S10", "POST /v1/documents/extract", "Corrupt JPEG; tiny image; long thin strip",
              E("refused/corrupt.jpg") + ", " + E("refused/tiny.png") + ", " + E("refused/wide_strip.png"),
              "200 failed invalid_image; 422 image_too_small; 422 image_bad_aspect"],
             ["S11", "POST /v1/documents/extract", "Idempotency-Key with spaces or over 128 characters",
              E("images/passport_td3.png"), "422 bad_idempotency_key"],
             ["S12", "POST /v1/documents/extract", "EICAR antivirus test file (scanner configured)", "eicar.com from "
              "eicar.org, on the test host only", "422 malware_detected; audit event"],
             ["S13", "POST /v1/documents/extract", "Scanner configured but stopped", E("images/passport_td3.png"),
              "503 scan_unavailable; nothing read"],
             ["S14", "POST /v1/documents/extract", "Encrypted, damaged or very complex PDF", "Made with any PDF tool",
              "415 pdf_encrypted, bad_pdf or pdf_too_complex; no crash"],
             ["S15", "Service start", "PRODUCTION=1 with no API key, unsigned models or unencrypted storage", "None",
              "Refuses to start, naming the problem"],
             ["S16", "GET /readyz; GET /v1/models", "A model file changed on disk", "None", "Not ready; model status "
              "mismatch"],
             ["S17", "Any endpoint", "Response headers", "Any", "Cache-Control no-store; HSTS on HTTPS"],
             ["S18", "Logs and audit", "After a read", E("images/passport_td3.png"), "Correlation id, key name and event "
              "only; no names, numbers, dates or images"],
             ["S19", "Database", "Stored result read directly", "Any finished upload", "Encrypted, not readable as text"],
             ["S20", "Any endpoint", "Error responses", E("refused/") + " files", "No stack trace, file path or internal "
              "detail"]], [0.35, 1.25, 1.45, 1.45, 1.5], font=S_SMALL)
    b.p("The EICAR file is the industry's harmless antivirus test string; it contains no malware. Keep it on the test host "
        "only, since antivirus software on other machines will quarantine it. An independent penetration test and code "
        "review are still required before go-live.")

    # 9 ------------------------------------------------------------------------------------------------------------
    b.h1("Level 6: offline and release proofs")
    b.code("""cd ~/Development/visa-ocr
sh tools/build_release.sh <commit>           # Docker Desktop running; builds, signs, proves, writes release/""")
    b.p("The build stops at the first failure. It passes when both lines read PASS:")
    b.table([["Proof", "What it checks"],
             ["Offline proof", "The image starts and reads a document with no network interface at all (--network none)"],
             ["Production proof", "Production settings, no network, read-only image, arbitrary user id in group 0: reads a "
              "passport and a PDF, refuses a blank photo with a retake message, stores the result encrypted, writes audit "
              "lines, sends HSTS, answers 422 without input, honours Idempotency-Key, accepts only signed models"]],
            [1.2, 4])
    b.h2("Offline proof without Docker")
    b.code("sudo tools/offline_selftest.sh               # on a Linux host: a network namespace with loopback only")
    b.p("Last proof (3 Dec 2026, build d6744b7): both PASS. With the network cut off, the full test suite and the accuracy "
        "gate also pass and a model training run completes (docs/OFFLINE_PROOF.md).")

    # 10 -----------------------------------------------------------------------------------------------------------
    b.h1("Level 7: deployment verification")
    b.p("After each installation, the server team runs step 5 of release/DEPLOYMENT.txt on the target server:")
    b.table([["Check", "Expected"],
             [C % "curl --cacert &lt;CA&gt; https://&lt;host&gt;/healthz", C % "{\"status\":\"ok\"}"],
             [C % "curl --cacert &lt;CA&gt; https://&lt;host&gt;/readyz", "ready, authEnabled true, no warning"],
             [C % "GET /v1/models" + " (admin key)", "Every model verified"],
             ["Upload a generated passport and read the answer", "done, the made-up holder's values"],
             ["Before loading: verify SHA256SUMS.txt with release-signing.pub", "Signature verified; every file's checksum "
              "matches"]], [2.8, 2.4])

    # 11 -----------------------------------------------------------------------------------------------------------
    b.h1("Level 8: performance and capacity")
    b.h2("Inputs")
    b.code("""python tools/load_test.py --make-sample load-input     # generated passport page and its MRZ""")
    b.h2("From a workstation")
    b.code("""python tools/load_test.py --url https://<host> --key-file ~/.visa-ocr-key \\
  --image load-input/page.jpg --mix ocr=6,passport=2,mrz=2 -c 20 -n 400 --json load.json
python tools/capacity_test.py --url https://<host> --key-file ~/.visa-ocr-key --images load-input --json capacity.json""")
    b.h2("Inside the cluster")
    b.p("The load test runs as a Job from the service's own image: " + C % "deploy/openshift/load-test.yaml" + " (its "
        "header has the steps). Change CLIENTS, REQUESTS and MIX for each test below.")
    b.table([["Test", "How", "Passes when"],
             ["Steady load at the agreed peak", "Peak clients for 30 minutes", "p95 of each call within the programme's "
              "target; no lost reading; no wrong value"],
             ["10x and 20x the average", "More clients", "The queue drains; 429 and 503 only as designed"],
             ["Spikes", "0 to peak in one minute, then back", "Workers added by KEDA; no failed reading"],
             ["Soak", "Peak for 12 to 24 hours", "Memory flat; no failed reading"],
             ["Pod and node loss", "Delete a worker pod, drain a node, under load", "Jobs finished or retried; none lost"],
             ["Database failover", "Switch the PostgreSQL primary under load", "Reconnects; no reading lost"],
             ["Rolling deploy", "Roll a new image under load", "No failed request"]], [1.4, 1.8, 2.2])
    b.p("Reference figures on a 2-core test machine with generated documents: median 3.5 s, p95 6.4 s, about 17 documents "
        "a minute per core. Real photos on the build Mac: median 6.3 s, 95% within 19.3 s. The programme sets the p95 "
        "target; record results in docs/SERVER_SIZING.md and docs/GO_LIVE_RECORD.md.")

    # 12 -----------------------------------------------------------------------------------------------------------
    b.h1("Level 9: accuracy on real documents")
    b.p("The go-live accuracy figure. Run on the machine that holds the consented documents; only counts leave it.")
    b.h2("Steps")
    b.code("""# 1. read the folder and build the review page (resumable: run again to continue)
python tools/read_folder.py ~/Development/visa-ocr-testdata --out ~/Development/visa-ocr-testdata-results13 --review-page
open ~/Development/visa-ocr-testdata-results13/review.html""")
    b.bullets([
        "<b>2. Confirm.</b> For each document compare every value with the image, correct a wrong value from the document "
        "itself, then press Confirm (or Skip when unreadable). Confirm at least 30 per document family.",
        "<b>3. Save.</b> Press Save sheet and move the downloaded sheet.csv into the results folder."])
    b.code("""mv ~/Downloads/sheet.csv ~/Development/visa-ocr-testdata-results13/sheet.csv
# 4. turn the confirmed rows into the answer file, then score
python tools/read_folder.py ~/Development/visa-ocr-testdata --out ~/Development/visa-ocr-testdata-results13 --make-labels
python tools/accuracy_real.py ~/Development/visa-ocr-testdata \\
  --labels ~/Development/visa-ocr-testdata-results13/labels.json \\
  --json ~/Development/visa-ocr-testdata-results13/report.json""")
    b.table([["Measure", "Go-live threshold (proposed, config/acceptance.json)"],
             ["Fully correct, per document family (MRZ documents)", "at least 95%"],
             ["Iqama and Gulf ID key fields", "at least 90%"],
             ["Wrong and accepted without review (wronglyAccepted)", "0"],
             ["Accepted without review and wrong, as a share", "at most 1%"],
             ["Median seconds per document", "at most 10"],
             ["Confirmed documents per family", "at least 30; about 1,200 in total"]], [2.6, 2.6])
    b.p("accuracy_real.py exits with code 1 when any value was wrong and accepted without review: that blocks the release. "
        "Thresholds are proposed until the business owner signs docs/ACCEPTANCE_SIGNOFF.md.")
    b.p("Last run (2 Dec 2026, build 2bd3b93, 432 images): 276 MRZ found, 261 pass every check digit, 73 accepted without "
        "review, 131 card fronts read from printed text, 25 turned back for a retake. Values not yet confirmed, so no "
        "accuracy figure yet.")

    # 13 -----------------------------------------------------------------------------------------------------------
    b.h1("Level 10: photo checks and face comparison")
    b.h2("Photo checks")
    b.code("""mkdir -p ~/Development/visa-ocr-photos/{good,eyes_closed,glasses,dark_glasses,head_turned,head_up_down,head_tilted,not_neutral,face_covered,head_covered,uneven_light,glare}
# 200+ consented photos that meet the rules in good/, 30+ per fault folder
python tools/calibrate_photos.py ~/Development/visa-ocr-photos --json ~/Development/visa-ocr-photos/calibration.json""")
    b.p("Passes when no good photo is flagged at the printed limits. Checks that catch at least 80% of their fault photos "
        "are proposed for PHOTO_REFUSE; paste the printed settings into the production settings. Until then the pose, eye, "
        "expression, glasses, covering and light checks are advice only.")
    b.h2("Face comparison")
    b.code("""python tools/face_benchmark.py --pairs pairs.csv --target-fmr 0.001 --out face.json --report face.md
# pairs.csv: document,photo,same   (same = 1 for the same person, 0 for different people)""")
    b.p("Gives the false match rate (FMR) and false non-match rate (FNMR) at each threshold with 95% intervals (ISO/IEC "
        "19795-1) and the thresholds for the targets. A claim of FMR 0.1% needs at least 3,000 different-person pairs. Face "
        "comparison stays off until the data protection decision is made.")

    # 14 -----------------------------------------------------------------------------------------------------------
    b.h1("Defects and reporting")
    b.h2("Severity")
    b.table([["Severity", "Meaning", "Examples"],
             ["Blocker", "Wrong data could be used, or data is exposed", "A wrong value accepted without review; personal "
              "data in a log or error; authentication bypass; the service starts with an unsafe production setting"],
             ["Critical", "A main flow fails", "Uploads fail; readings lost; readiness wrong; release proof fails"],
             ["Major", "A documented behaviour is wrong", "Wrong error code; missing retake message; a flag missing"],
             ["Minor", "Cosmetic or wording", "Message wording; documentation mismatch"]], [0.8, 1.9, 2.8])
    b.h2("What a defect report holds")
    b.bullets(["Build (for example d6744b7) and environment", "Endpoint, request fields (no personal values), HTTP status, "
               "error or flag codes", "Correlation id", "For real documents: document family and counts only, "
               "never the image or its values", "Expected and actual result, with the case ID from this guide"])
    b.h2("Test summary report")
    b.table([["Section", "Content"],
             ["Build and dates", "Build id, image id, environments, test window"],
             ["Results per level", "Run, passed, failed, blocked, with the command output summaries"],
             ["Accuracy", "Generated: gate result. Real: per family fully correct, wronglyAccepted, median time"],
             ["Performance", "Per call average and p95 at each load; throughput; resources"],
             ["Open defects", "By severity, with owners"],
             ["Decision", "Pass or fail against the thresholds; sign-off"]], [1.3, 4])

    # Appendix -----------------------------------------------------------------------------------------------------
    b.h1("Appendix A: command quick reference")
    b.code("""# test pack (fictional examples for levels 3 to 5)
python tools/make_test_pack.py test-pack

# level 1-3: every change
python -m pytest -q
python tools/accuracy_gate.py
python tools/export_openapi.py --check
python tools/compliance_check.py --json compliance.json

# level 6: each release build
sh tools/build_release.sh <commit>

# level 8: load
python tools/load_test.py --make-sample load-input
python tools/load_test.py --url https://<host> --key-file ~/.visa-ocr-key --image load-input/page.jpg \\
  --mix ocr=6,passport=2,mrz=2 -c 20 -n 400 --json load.json

# level 9: real documents
python tools/read_folder.py <testdata> --out <results> --review-page
python tools/read_folder.py <testdata> --out <results> --make-labels
python tools/accuracy_real.py <testdata> --labels <results>/labels.json --json <results>/report.json

# level 10: photos and faces
python tools/calibrate_photos.py <photos> --json <photos>/calibration.json
python tools/face_benchmark.py --pairs pairs.csv --out face.json --report face.md""")

    b.h1("Appendix B: example images")
    b.p("From the test pack (tools/make_test_pack.py). Fictional holders; check digits are correct.")
    for f, cap in EXAMPLES:
        b.image(f"{PACK}/images/{f}", f"<b>{f}</b>: {cap}", max_h=62 * 2.835)

    b.h1("Appendix C: official specimens")
    b.p("Official specimens are real document designs with fictional holders, published by the issuers for checking "
        "documents. They test the readers on real layouts, security backgrounds and OCR-B print, which the generated pack "
        "does not. Their publishers do not allow them to be copied into other documents, so this guide links to them; "
        "download them on the test host only and do not redistribute them.")
    b.table([["Source", "What it holds", "How to use it"],
             ["ICAO Doc 9303, Parts 3 to 7 (icao.int/publications, documents 9303_p3_cons_en.pdf to 9303_p7_cons_en.pdf)",
              "The specimen MRZs of every format (TD3, TD1, TD2, MRV-A, MRV-B) and the rules", "The MRZ text is already in "
              + C % "test-pack/mrz/icao_specimens.json" + " (case F13)"],
             ["PRADO, the EU Council's Public Register of Authentic travel and identity Documents Online "
              "(consilium.europa.eu/prado)", "Specimen images of passports, ID cards, residence permits and visas of EU and "
              "many other states, page by page", "Save the data page of each document family in scope; upload it (case F01 "
              "flow) and compare the result with the values printed on the specimen"],
             ["Issuers' own specimen publications (for example the German Mustermann passport and ID card specimens)",
              "Data pages with an MRZ", "As PRADO"]], [1.9, 1.7, 1.8])
    b.p("Record the result per specimen as counts and pass or fail in the test summary report, with the source and the "
        "specimen's reference (for example its PRADO code), not the image.")


if __name__ == "__main__":
    build(sys.argv[1], "TrueZone Test Guide", "Test Guide", "1.0", "", "", fill)
