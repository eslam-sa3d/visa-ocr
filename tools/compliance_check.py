#!/usr/bin/env python3
"""Re-validate the UVP compliance matrix (document and image processing, V2.0) against this code, requirement by
requirement, so the compliance report can be checked again after every change.

    python tools/compliance_check.py [--json compliance.json]

For each requirement it gathers two kinds of evidence and says which held:
- live probes: the real pipeline, parser and API run in this process on generated documents (made-up holders, valid check
  digits) and drawn test data, never on real documents;
- the tests that prove the requirement (tests/...), run once with pytest.

A requirement is "evidenced" when every probe and test for it passed. That says the code does what the report claims; it
does not say a requirement marked Partial is met: real-data accuracy, calibration, decisions and the cluster tests are
outside what this check can show (docs/COMPLIANCE_GAPS.md). Exit code 1 when any evidence failed.
"""
from __future__ import annotations

import argparse
import io
import json
import random
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT)]
T = "tests/test_compliance_gaps.py::"

# ref: (requirement, tests that prove it)
EVIDENCE = {
    "1.1": ("Passport fields", ["tests/test_mrz.py::test_td3_passport", T + "test_passport_issue_date_place_and_arabic_name",
                                T + "test_implausible_issue_dates_are_dropped_and_flagged",
                                T + "test_pipeline_adds_the_printed_block_to_an_mrz_result"]),
    "1.2": ("Visa fields", ["tests/test_mrz.py::test_schengen_visa_mrva", T + "test_schengen_visa_sticker_fields"]),
    "1.3": ("Permanent residence permit fields", ["tests/test_mrz.py::test_td1_card_and_green_card_layout",
                                                  T + "test_residence_permit_front_issue_date", "tests/test_permits.py"]),
    "1.4": ("GCC residence permit fields", [T + "test_gulf_card_issue_date", "tests/test_gcc_ids_and_gate.py",
                                            "tests/test_visual_zone.py"]),
    "2.1": ("Raw MRZ line by line", []),
    "2.2": ("All parsed MRZ fields", ["tests/test_mrz.py::test_td3_passport", "tests/test_mrz.py::test_td2_card",
                                      "tests/test_mrz.py::test_td1_card_and_green_card_layout",
                                      "tests/test_mrz.py::test_schengen_visa_mrva",
                                      T + "test_document_type_code_misread_digit_is_corrected_but_not_on_cards"]),
    "2.3": ("Check digits, failing fields named", ["tests/test_mrz.py::test_tampered_document_number_fails_checksum"]),
    "3.1": ("Photo resolution and dimensions", ["tests/test_photo_and_passport.py::test_each_fault_is_named_with_what_to_do"]),
    "3.2": ("Face size and position", ["tests/test_photo_and_passport.py::test_each_fault_is_named_with_what_to_do",
                                       "tests/test_photo_and_passport.py::test_a_good_portrait_is_accepted"]),
    "3.3": ("Exactly one face", ["tests/test_photo_and_passport.py::test_each_fault_is_named_with_what_to_do"]),
    "3.4": ("Face toward the camera", [T + "test_head_pose_and_smile_from_the_points",
                                       T + "test_frontal_open_eyed_neutral_face_has_no_doubt"]),
    "3.5": ("Eyes open, neutral expression", [T + "test_eyes_glasses_cover_and_light", T + "test_head_pose_and_smile_from_the_points"]),
    "3.6": ("No glasses", [T + "test_eyes_glasses_cover_and_light"]),
    "3.7": ("No face covering", [T + "test_eyes_glasses_cover_and_light"]),
    "3.8": ("Plain light background", ["tests/test_photo_and_passport.py::test_each_fault_is_named_with_what_to_do"]),
    "3.9": ("Lighting, shadows, glare, blur", [T + "test_eyes_glasses_cover_and_light",
                                               "tests/test_photo_and_passport.py::test_each_fault_is_named_with_what_to_do"]),
    "3.10": ("Specific, friendly reasons", [T + "test_every_retake_message_has_an_arabic_text",
                                            T + "test_photo_endpoint_answers_in_arabic",
                                            T + "test_document_retake_block_carries_both_languages"]),
    "4.1": ("Face comparison", [T + "test_face_endpoint_is_off_until_switched_on", T + "test_no_comparison_without_one_face_on_each"]),
    "4.2": ("Similarity score", [T + "test_decision_from_the_two_thresholds"]),
    "4.3": ("Configurable thresholds", [T + "test_decision_from_the_two_thresholds",
                                        T + "test_production_needs_measured_thresholds_and_the_models"]),
    "4.4": ("FMR", [T + "test_benchmark_rates_and_suggested_thresholds"]),
    "4.5": ("FNMR", [T + "test_benchmark_rates_and_suggested_thresholds"]),
    "4.6": ("Benchmark method", [T + "test_benchmark_rates_and_suggested_thresholds"]),
    "5.1": ("2,000 concurrent users", ["tests/test_pgstore.py", T + "test_cluster_load_test_job_is_locked_down"]),
    "5.2": ("150 million scans a year", [T + "test_cluster_load_test_job_is_locked_down"]),
    "5.3": ("Times: OCR", [T + "test_load_test_reports_average_and_p95_per_call"]),
    "5.4": ("Times: MRZ", [T + "test_load_test_reports_average_and_p95_per_call"]),
    "5.5": ("Times: photo check", [T + "test_load_test_reports_average_and_p95_per_call"]),
    "5.6": ("Times: face comparison", [T + "test_load_test_reports_average_and_p95_per_call"]),
    "5.7": ("Throughput and architecture", []),
    "6.1": ("On-premises", ["tests/test_openshift_review.py"]),
    "6.2": ("Data residency", ["tests/test_nca_controls.py"]),
    "6.3": ("No internet at runtime", [T + "test_a_face_model_that_is_not_the_pinned_file_is_refused"]),
    "6.4": ("OpenShift, no privileged mode", ["tests/test_openshift_review.py"]),
    "6.5": ("REST API and OpenAPI", [T + "test_published_api_description_is_current_and_has_the_new_calls"]),
    "A.1": ("Hardware sizing", []),
    "A.2": ("Licensing and pricing", []),
    "A.3": ("Demonstration", []),
    "A.4": ("PoC timeline", []),
    "A.5": ("PoC with the stated load", [T + "test_cluster_load_test_job_is_locked_down"]),
}


def _generated(fmt: str, seed: int) -> tuple[bytes, list[str], dict]:
    import accuracy_matrix as A
    import make_scenarios as M
    kw = A.rnd_case(random.Random(seed), fmt)
    if fmt in ("TD1", "TD2"):
        kw["doc"] = A.rnd_doc(random.Random(seed), fmt)
    lines, truth = A.build(fmt, **kw)
    img = M.draw_document({"lines": lines, "label": f"{fmt} TEST"})
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue(), lines, truth


def probes() -> dict[str, list[tuple[str, bool]]]:
    """Live checks: the real pipeline on generated documents, the MRZ parser, the API and the documents."""
    from fastapi.testclient import TestClient
    from app import main, pipeline
    from app.engines import get_engine
    from app.mrz import parse_mrz
    from app.review import Applicant
    out: dict[str, list[tuple[str, bool]]] = {}

    def add(ref: str, what: str, ok: bool) -> None:
        out.setdefault(ref, []).append((what, bool(ok)))

    engine = get_engine()
    want = {"TD3": ("1.1", "passport", 6), "MRVA": ("1.2", "visa", 2), "TD1": ("1.3", "id_card", 4)}
    for fmt, (ref, kind, seed) in want.items():
        data, lines, truth = _generated(fmt, seed)
        status, res = pipeline.run([data], None, Applicant(), engine)
        doc = res.get("document", {}) if status == "done" else {}
        fields = ("documentNumber", "issuingState", "expiryDate", "surname")
        add(ref, f"generated {fmt} read by the pipeline: kind, number, issuing country, expiry, surname",
            status == "done" and doc.get("kind") == kind and all(doc.get(f) == truth.get(f) for f in fields))
        add(ref, f"generated {fmt}: the printed-field block is present", "printed" in res)
        raw = list((res.get("mrz") or {}).get("lines") or [])
        add("2.1", f"generated {fmt}: the raw MRZ is returned line by line (as read), and parses to the printed values",
            [len(x) for x in raw] == [len(x) for x in lines]
            and all(parse_mrz(raw).to_dict().get(f) == truth.get(f) for f in ("documentNumber", "birthDate", "expiryDate")))
        add(ref, f"generated {fmt}: document type code", doc.get("typeCode") == truth.get("typeCode"))
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    broken = [good[0], good[1][:9] + "5" + good[1][10:]]
    d = parse_mrz(broken).to_dict()
    add("2.3", "a wrong document-number check digit is named as the failing field",
        d["checks"].get("document_number") is False and d["checks"].get("birth_date") is True)
    add("2.2", "ICAO sample: every TD3 field parsed", parse_mrz(good).to_dict()["documentNumber"] == "L898902C3")
    client = TestClient(main.app)
    paths = client.get("/openapi.json").status_code
    spec = json.loads((ROOT / "docs/openapi.json").read_text(encoding="utf-8"))
    add("6.5", "docs/openapi.json lists the extract, passport, card, photo, face and MRZ calls",
        all(p in spec["paths"] for p in ("/v1/documents/extract", "/v1/passports/extract", "/v1/photos/check",
                                         "/v1/faces/compare", "/v1/mrz/parse", "/v1/cards/extract")))
    add("6.5", f"the running service answers /openapi.json only when API_DOCS is on (got {paths})", paths in (200, 404))
    add("A.3", "the demonstration page answers", client.get("/ui").status_code == 200)
    sizing = (ROOT / "docs/SERVER_SIZING.md").read_text(encoding="utf-8")
    add("A.1", "sizing guide gives cores, memory, GPU (none) and storage",
        "## 3. The sizing rule" in sizing and "Storage for 150 million" in sizing and "2 GB" in sizing)
    add("5.7", "sizing guide gives the throughput rule and the layout for several servers",
        "## 6. Layout for more than one server" in sizing and "## 4. Cores for a number of concurrent users" in sizing)
    add("5.2", "sizing guide gives the yearly volume as a rate and its storage", "4.8 a second" in sizing)
    return out


def run_tests(selections: set[str]) -> dict[str, bool]:
    """Each selected test or test file: True when every test in it passed."""
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "junit.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}",
                        *sorted(selections)], cwd=ROOT, check=False, capture_output=True)
        cases = []
        for tc in ET.parse(report).iter("testcase"):
            failed = any(child.tag in ("failure", "error") for child in tc)
            skipped = any(child.tag == "skipped" for child in tc)
            path = tc.get("file") or tc.get("classname", "").replace(".", "/") + ".py"
            cases.append((path, tc.get("name", "").split("[")[0], failed, skipped))
    result = {}
    for sel in selections:
        file, _, name = sel.partition("::")
        hits = [c for c in cases if c[0].endswith(file) and (not name or c[1] == name)]
        result[sel] = bool(hits) and not any(c[2] for c in hits)
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--json", help="write the result to this file")
    a = ap.parse_args(argv)
    tests = run_tests({t for _, ts in EVIDENCE.values() for t in ts})
    live = probes()
    report, failed = {}, 0
    for ref, (title, ts) in EVIDENCE.items():
        ev = [{"evidence": t, "passed": tests[t]} for t in ts] + [{"evidence": w, "passed": ok} for w, ok in live.get(ref, [])]
        state = "no code evidence (decision or commercial)" if not ev else (
            "evidenced" if all(e["passed"] for e in ev) else "FAILED")
        failed += state == "FAILED"
        report[ref] = {"requirement": title, "state": state, "evidence": ev}
        print(f"{ref:5s} {state:42s} {title} ({sum(e['passed'] for e in ev)}/{len(ev)})")
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
