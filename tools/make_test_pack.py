"""Build the test pack the Test Guide refers to: example images and request bodies for its functional (F) and security
(S) test cases. Every holder is fictional (SPECIMEN, or the ICAO Doc 9303 specimen holder of Utopia); nothing here is a
real document. Run from the project root:

    python tools/make_test_pack.py test-pack

Documents are drawn here with correct check digits (the same drawing as tools/make_scenarios.py) at twice the scenario
size, so they are not flagged as low resolution. The pack also holds files the upload checks must refuse, and JSON
bodies for POST /v1/mrz/parse. Personal photos are not included: the photo check and face comparison need consented
photos of real people.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]

import accuracy_matrix as A  # noqa: E402
import make_scenarios as M  # noqa: E402

DOCS = {  # file: (format, label, fields). Document numbers use digits only, so no look-alike letter makes them ambiguous
    "passport_td3.png": ("TD3", "PASSPORT / SPECIMEN", dict(tcode="P", issuing="SAU", nat="SAU", surname="SPECIMEN",
                         given="NORA SAMPLE", doc="481937265", dob="900315", sex="F", exp="310614")),
    "visa_mrva.png": ("MRVA", "VISA / SPECIMEN", dict(tcode="V", issuing="FRA", nat="SAU", surname="SPECIMEN",
                      given="NORA SAMPLE", doc="736482915", dob="900315", sex="F", exp="270512")),
    "visa_mrvb.png": ("MRVB", "VISA / SPECIMEN", dict(tcode="V", issuing="DEU", nat="IND", surname="SPECIMEN",
                      given="MARIA SAMPLE", doc="529174836", dob="920314", sex="F", exp="280630")),
    "card_td1.png": ("TD1", "RESIDENCE PERMIT / SPECIMEN", dict(tcode="IR", issuing="GBR", nat="IND", surname="SPECIMEN",
                     given="RAVI TEST", doc="837261945", dob="880810", sex="M", exp="331015")),
    "card_td2.png": ("TD2", "IDENTITY CARD / SPECIMEN", dict(tcode="I", issuing="EGY", nat="EGY", surname="SPECIMEN",
                     given="AHMED TEST", doc="612948375", dob="850702", sex="M", exp="321128")),
}
EXPECTED = {"passport_td3.png": {"surname": "SPECIMEN", "given_names": "NORA SAMPLE", "nationality": "SAU",
                                 "document_number": "481937265", "birth_date": "1990-03-15", "expiry_date": "2031-06-14"}}

ICAO = {  # ICAO Doc 9303 specimen zones, holder ANNA MARIA ERIKSSON of Utopia (expired: 2012 and 1996)
    "TD3": ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"],
    "TD2": ["I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<", "D231458907UTO7408122F1204159<<<<<<<6"],
    "TD1": ["I<UTOD231458907<<<<<<<<<<<<<<<", "7408122F1204159UTO<<<<<<<<<<<6", "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"],
    "MRVA": ["V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L8988901C4XXX4009078F96121096ZE184226B<<<<<<"],
    "MRVB": ["V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<", "L8988901C4XXX4009078F9612109<<<<<<<<"],
}


def draw(fmt: str, label: str, fields: dict) -> Image.Image:
    lines, _ = A.build(fmt, **fields)
    img = M.draw_document({"lines": lines, "label": label})
    return img.resize((img.width * 2, img.height * 2), Image.LANCZOS)


def td3_lines(state: str = "SAU") -> list[str]:
    f = dict(DOCS["passport_td3.png"][2], issuing=state)
    return A.build("TD3", **f)[0]


def main(out: Path) -> int:
    for sub in ("images", "refused", "mrz"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    pages = {}
    for name, (fmt, label, fields) in DOCS.items():
        pages[name] = draw(fmt, label, fields)
        pages[name].save(out / "images" / name)
    passport = pages["passport_td3.png"].convert("RGB")
    shutil.copy2(ROOT / "scenarios" / "images" / "iqama_1__clean.png", out / "images" / "residence_card_front.png")
    passport.filter(ImageFilter.GaussianBlur(10)).save(out / "images" / "passport_td3_blurred.jpg", quality=90)
    passport.save(out / "images" / "passport_one_page.pdf", "PDF", resolution=200)
    Image.new("RGB", (600, 800), (225, 228, 232)).save(out / "images" / "photo_no_face.jpg", quality=92)

    passport.save(out / "refused" / "passport_three_pages.pdf", "PDF", resolution=200, save_all=True,
                  append_images=[passport.copy(), passport.copy()])
    (out / "refused" / "not_an_image.jpg").write_text("This is a text file with a .jpg name.\n", encoding="utf-8")
    buf = io.BytesIO()
    passport.save(buf, "JPEG", quality=90)
    jpeg = buf.getvalue()
    (out / "refused" / "corrupt.jpg").write_bytes(jpeg[: len(jpeg) // 3])
    Image.new("RGB", (40, 30), "white").save(out / "refused" / "tiny.png")
    Image.new("RGB", (4000, 100), "white").save(out / "refused" / "wide_strip.png")
    Image.new("L", (8000, 6000), 255).save(out / "refused" / "too_many_pixels.png", optimize=True)
    with open(out / "refused" / "too_large.jpg", "wb") as fh:      # a real JPEG followed by 11 MB of padding
        fh.write(jpeg)
        fh.write(b"\0" * (11 * 1024 * 1024))

    good = td3_lines()
    i = 0                                       # one digit of the document number changed: its check digit now fails
    bad = [good[0], good[1][:i] + str((int(good[1][i]) + 1) % 10) + good[1][i + 1:]]
    bodies = {"valid_td3.json": {"lines": good, **{"expected_" + k: v for k, v in EXPECTED["passport_td3.png"].items()}},
              "check_digit_fails.json": {"lines": bad},
              "not_icao_state_zzz.json": {"lines": td3_lines("ZZZ")},
              "expired_icao_specimen.json": {"lines": ICAO["TD3"]},
              "name_mismatch.json": {"lines": good, "expected_surname": "SOMEONE"}}
    for name, body in bodies.items():
        (out / "mrz" / name).write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
    (out / "mrz" / "icao_specimens.json").write_text(json.dumps({k: {"lines": v} for k, v in ICAO.items()}, indent=1) + "\n",
                                                     encoding="utf-8")
    (out / "expected_passport_td3.json").write_text(json.dumps(EXPECTED["passport_td3.png"], indent=1) + "\n",
                                                    encoding="utf-8")
    (out / "README.txt").write_text(
        "TrueZone test pack. Every holder is fictional; nothing here is a real document.\n\n"
        "images/   documents and a photo to upload (functional cases of the Test Guide)\n"
        "refused/  files the upload checks must refuse (security cases)\n"
        "mrz/      JSON bodies for POST /v1/mrz/parse\n"
        "expected_passport_td3.json   the values to send as expected_* with images/passport_td3.png\n\n"
        "Every upload answers in the same call (HTTP 200) with correlationId, status, result and error: no job id and\n"
        "nothing to call afterwards. A reading longer than 85 s answers 504 timed_out: send it again with the same\n"
        "Idempotency-Key. Expected answers are in the TrueZone Test Guide and Passport Test Data.\n\n"
        "Personal photos for the photo check and face comparison are not included: use consented photos.\n",
        encoding="utf-8")
    print(f"test pack written to {out}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "test-pack")))
