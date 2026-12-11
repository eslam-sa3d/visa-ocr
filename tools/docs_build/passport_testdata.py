"""TrueZone passport test data (PDF): requests and the real responses captured from the service."""
import json
import re
import sys

from common import build

EX = json.load(open(sys.argv[2], encoding="utf-8"))
PACK = sys.argv[3]
C = "<font face='Courier'>%s</font>"
AR = "(Arabic text)"


def no_ar(o):
    if isinstance(o, dict):
        return {k: (AR if isinstance(v, str) and (k == "ar" or re.search("[\u0600-\u06ff]", v)) else no_ar(v))
                for k, v in o.items()}
    if isinstance(o, list):
        return [no_ar(x) for x in o]
    return o


def js(obj) -> str:
    text = json.dumps(no_ar(obj), indent=2, ensure_ascii=True)
    return re.sub(r"\[\s*((?:-?\d+(?:\.\d+)?,\s*)*-?\d+(?:\.\d+)?)\s*\]",
                  lambda m: "[" + ", ".join(x.strip() for x in m.group(1).split(",")) + "]", text)


EXPECTED = json.load(open(f"{PACK}/expected_passport_td3.json", encoding="utf-8"))
CURL_UP = """curl -sS https://<host>/v1/passports/extract \\
  -H "X-API-Key: $KEY" -H "X-Correlation-ID: APP-2026-000123" \\
  -H "Idempotency-Key: APP-2026-000123-passport-1" \\
  -F "files=@images/passport_td3.png;type=image/png" \\
  -F "expected_surname=SPECIMEN" -F "expected_given_names=NORA SAMPLE" \\
  -F "expected_nationality=SAU" -F "expected_document_number=481937265" \\
  -F "expected_birth_date=1990-03-15" -F "expected_expiry_date=2031-06-14\""""


def case(b, key, title, purpose, request_rows, curl, expect):
    x = EX[key]
    b.h1(title)
    b.p(purpose)
    b.h2("Request")
    b.table([["Item", "Value"]] + request_rows, [1.3, 4])
    b.code(curl)
    b.h2("Response")
    b.p(f"HTTP {x['response']['status']}")
    b.code(js(x["response"]["body"]))
    b.h2("Expected and checked")
    b.bullets(expect)


def fill(b):
    b.cover("Passport Test Data",
            "Passport requests for TrueZone with the real responses the service returned, for integration and test teams",
            [["Document", "TrueZone Passport Test Data"], ["Version", "2.2.2"], ["Product version", "TrueZone 2.2.2"], ["Owner", "TrueZone"],
             ["Audience", "Portal integration developers, test team"],
             ["Companion documents", "TrueZone API Reference; TrueZone Test Guide; TrueZone-passport-test-data.zip (files and "
              "Postman collection)"]])

    b.h1("Test passport")
    b.p("Every response in this document was captured from TrueZone 2.1.0 with the files below. The holder is "
        "fictional and the check digits are correct; nothing here is a real document, so it may be shared and used in any "
        "environment. The files come with this document in TrueZone-passport-test-data.zip, and can be rebuilt with "
        + C % "python tools/make_test_pack.py test-pack" + ".")
    b.image(f"{PACK}/images/passport_td3.png", "images/passport_td3.png: the passport data page (TD3)", max_h=80 * 2.835)
    b.table([["Field", "Value"],
             ["Holder", "SPECIMEN, NORA SAMPLE"], ["Document type", "P (passport), format TD3"],
             ["Issuing state, nationality", "SAU (Saudi Arabia)"], ["Passport number", "481937265"],
             ["Date of birth", "1990-03-15"], ["Sex", "F"], ["Date of expiry", "2031-06-14"],
             ["MRZ line 1", C % "P&lt;SAUSPECIMEN&lt;&lt;NORA&lt;SAMPLE&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;"],
             ["MRZ line 2", C % "4819372659SAU9003152F3106143&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;8"]], [1.4, 3.8])
    b.h2("Files")
    b.table([["File", "Use"],
             [C % "images/passport_td3.png", "Data page to upload (cases 1 and 2)"],
             [C % "images/passport_td3_blurred.jpg", "The same page, blurred (case 3)"],
             [C % "images/card_td1.png", "A residence card, the wrong document for the passport route (case 4)"],
             [C % "expected_passport_td3.json", "The applicant's form values, sent as expected_*"],
             [C % "mrz/valid_td3.json", "Body for POST /v1/mrz/parse (case 5)"],
             [C % "mrz/check_digit_fails.json", "The same zone with one digit of the number changed (case 6)"],
             [C % "passport_examples.json", "Every request with its real response"],
             [C % "TrueZone-Passport.postman_collection.json", "The same as a Postman collection: set baseUrl and apiKey"]],
            [2.2, 3])
    b.h2("Cases")
    b.table([["#", "Case", "API", "Outcome"],
             ["1", "Passport with matching form data", "POST /v1/passports/extract", "200 done, needsReview false"],
             ["2", "Surname differs from the form", "Same", "200 done, needsReview true, applicant_name_mismatch"],
             ["3", "Blurred photo", "POST /v1/passports/extract", "422 image_unclear, retake messages"],
             ["4", "Residence card on the passport route", "POST /v1/passports/extract",
              "200 failed, not_a_passport"],
             ["5", "MRZ text, valid", "POST /v1/mrz/parse", "valid, ICAO conforms, needsReview false"],
             ["6", "MRZ text, one digit changed", "POST /v1/mrz/parse", "valid false, mrz_checksum_failed, needsReview true"]],
            [0.3, 1.8, 1.9, 1.8])
    b.p("Each upload answers in the same call (HTTP 200) with exactly correlationId, status, result and error: there is "
        "no job id and nothing to call afterwards. A reading that takes longer than 85 seconds answers 504 with "
        "detail.code timed_out; send it again with the same Idempotency-Key.")
    b.p("Arabic messages are shown as (Arabic text) in this PDF; the service returns them in Arabic script. Timings differ "
        "on every run. The API key is shown as $KEY.")

    form = [[f"expected_{k}", v] for k, v in EXPECTED.items()]
    case(b, "1_accepted_with_form_data", "Case 1: passport accepted",
         "The applicant uploads a clear data page and the portal sends the form values. Every check digit passes and the "
         "fields without a check digit are confirmed, so the reading is accepted without review.",
         [["API", "POST /v1/passports/extract (multipart/form-data)"],
          ["Headers", "X-API-Key, X-Correlation-ID: APP-2026-000123, Idempotency-Key: APP-2026-000123-passport-1"],
          ["files", "images/passport_td3.png"]] + form, CURL_UP,
         ["200 with the result in the same call: status done, no job id", "needsReview false and no flag", "document.valid true; all five check digits "
          "true", "fieldStatus: names and nationality confirmed by form; sex, issuing state and type: both readers agree",
          "mrz.icao9303.conforms true", "printed: nothing found outside the MRZ on this page (status none_found)"])

    case(b, "2_name_mismatch_review", "Case 2: surname differs, sent to review",
         "The same page, but the form says the surname is SOMEONE. The document is read correctly, but it disagrees with the "
         "form, so a person must look.",
         [["API", "POST /v1/passports/extract"], ["files", "images/passport_td3.png"],
          ["expected_surname", "SOMEONE (other values as case 1)"]],
         CURL_UP.replace("expected_surname=SPECIMEN", "expected_surname=SOMEONE").replace(
             ' -H "Idempotency-Key: APP-2026-000123-passport-1"', ""),
         ["200, status done, needsReview true", "flag applicant_name_mismatch", "The values read are still those of the document"])

    case(b, "3_blurred_retake", "Case 3: blurred photo, retake",
         "The photo is too blurred to read reliably. It is refused on the upload call, before any reading, with a "
         "message for the applicant in English and Arabic.",
         [["API", "POST /v1/passports/extract"], ["files", "images/passport_td3_blurred.jpg"]],
         CURL_UP.replace("images/passport_td3.png;type=image/png", "images/passport_td3_blurred.jpg;type=image/jpeg").replace(
             ' -H "Idempotency-Key: APP-2026-000123-passport-1"', ""),
         ["422 with detail.code image_unclear", "retake.reasons blurred; retake.messages.en and .ar for the applicant",
          "Nothing is read: the portal shows the message and asks for a new photo"])

    case(b, "4_card_on_passport_route", "Case 4: wrong document",
         "A residence card is uploaded where a passport is expected. The answer is status failed because the document is not "
         "a passport.",
         [["API", "POST /v1/passports/extract"], ["files", "images/card_td1.png"], ["Form values", "None"]],
         'curl -sS https://<host>/v1/passports/extract -H "X-API-Key: $KEY" \\\n  -F "files=@images/card_td1.png;type=image/png"',
         ["200, status failed", "error.code not_a_passport", "The portal asks for the passport, or uses "
          "POST /v1/documents/extract when any document is acceptable"])

    x = EX["5_mrz_parse_valid_td3"]
    b.h1("Case 5: MRZ text, valid")
    b.p("The portal already has the MRZ text, for example from a chip reader at a counter. No image is sent and the answer "
        "comes at once.")
    b.h2("Request")
    b.code('curl -sS https://<host>/v1/mrz/parse -H "X-API-Key: $KEY" \\\n  -H "Content-Type: application/json" '
           '-d @mrz/valid_td3.json')
    b.code(js(x["request"]["json"]))
    b.h2("Response")
    b.p(f"HTTP {x['response']['status']}")
    b.code(js(x["response"]["body"]))
    b.h2("Expected and checked")
    b.bullets(["valid true, needsReview false, no flag", "mrz.icao9303.conforms true"])

    x = EX["5_mrz_parse_check_digit_fails"]
    b.h1("Case 6: MRZ text, one digit changed")
    b.p("The first digit of the passport number is changed (4 becomes 5), as a misread or an altered document would show. "
        "The document number's check digit no longer matches.")
    b.h2("Request")
    b.code('curl -sS https://<host>/v1/mrz/parse -H "X-API-Key: $KEY" \\\n  -H "Content-Type: application/json" '
           '-d @mrz/check_digit_fails.json')
    b.code(js(x["request"]["json"]))
    b.h2("Response")
    b.p(f"HTTP {x['response']['status']}")
    b.code(js(x["response"]["body"]))
    b.h2("Expected and checked")
    b.bullets(["document.valid false; checks.document_number false", "flags mrz_checksum_failed and mrz_field_repaired: the "
               "service tried a look-alike repair of the number (58193726S) and says so; it is never accepted",
               "needsReview true: a person checks the document"])


if __name__ == "__main__":
    build(sys.argv[1], "TrueZone Passport Test Data", "Passport Test Data", "1.0", "", "", fill)
