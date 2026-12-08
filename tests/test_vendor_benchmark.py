"""tools/vendor_benchmark.py: scoring, the services' answers mapped to the same fields, and the no-cloud rule (only
generated documents of made-up people ever go to a cloud service)."""
import importlib.util
import json
from pathlib import Path

import pytest


def _tool():
    spec = importlib.util.spec_from_file_location("vb", Path(__file__).resolve().parent.parent / "tools" / "vendor_benchmark.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TRUTH = {"documentNumber": "A1234567", "surname": "SAMPLE", "givenNames": "NORA JANE", "nationality": "FRA",
         "birthDate": "1990-03-15", "expiryDate": "2031-06-14", "sex": "F", "issuingState": "FRA"}


def test_values_in_other_shapes_score_the_same():
    vb = _tool()
    got = {"documentNumber": "a1234567", "surname": "Sample", "givenNames": "Nora-Jane", "nationality": "FRA",
           "birthDate": {"day": 15, "month": 3, "year": 1990}, "expiryDate": "14.06.2031", "sex": "Female",
           "issuingState": "FRA"}
    assert all(vb.score(got, TRUTH).values())
    assert vb.score({**got, "expiryDate": "2031-06-15"}, TRUTH)["expiryDate"] is False


def test_azure_answer_is_mapped(monkeypatch):
    vb = _tool()
    monkeypatch.setenv("AZURE_DI_ENDPOINT", "https://example.cognitiveservices.azure.com")
    monkeypatch.setenv("AZURE_DI_KEY", "k")
    calls = []

    def http(method, url, body=None, headers=None, timeout=60):
        calls.append(method)
        if method == "POST":
            return 202, {"Operation-Location": "https://example/op"}, {}
        fields = {"DocumentNumber": {"valueString": "A1234567"}, "LastName": {"valueString": "SAMPLE"},
                  "FirstName": {"valueString": "NORA JANE"}, "Nationality": {"valueCountryRegion": "FRA"},
                  "DateOfBirth": {"valueDate": "1990-03-15"}, "DateOfExpiration": {"valueDate": "2031-06-14"},
                  "Sex": {"valueString": "F"}, "CountryRegion": {"valueCountryRegion": "FRA"}}
        return 200, {}, {"status": "succeeded", "analyzeResult": {"documents": [{"fields": fields}]}}
    monkeypatch.setattr(vb, "_http", http)
    monkeypatch.setattr(vb.time, "sleep", lambda s: None)
    got, _ = vb.Azure().read(Path(__file__))
    assert all(vb.score(got, TRUTH).values()) and calls == ["POST", "GET"]


def test_microblink_and_regula_answers_are_mapped(monkeypatch):
    vb = _tool()
    monkeypatch.setenv("MICROBLINK_URL", "http://localhost:8080/recognize")
    mb = {"result": {"mrzData": {"primaryId": "SAMPLE", "secondaryId": "NORA JANE", "documentNumber": "A1234567",
                                 "nationality": "FRA", "issuer": "FRA", "gender": "F",
                                 "dateOfBirth": {"day": 15, "month": 3, "year": 1990},
                                 "dateOfExpiry": {"day": 14, "month": 6, "year": 2031}, "rawMrzString": "P<FRA..."}}}
    monkeypatch.setattr(vb, "_http", lambda *a, **k: (200, {}, mb))
    m = vb.Microblink()
    assert m.local and all(vb.score(m.read(Path(__file__))[0], TRUTH).values())
    monkeypatch.setenv("REGULA_URL", "http://127.0.0.1:8080")
    fl = [{"fieldName": n, "value": v} for n, v in [("Document Number", "A1234567"), ("Surname", "SAMPLE"),
          ("Given Names", "NORA JANE"), ("Nationality Code", "FRA"), ("Date of Birth", "15.03.1990"),
          ("Date of Expiry", "14.06.2031"), ("Sex", "F"), ("Issuing State Code", "FRA")]]
    monkeypatch.setattr(vb, "_http", lambda *a, **k: (200, {}, {"ContainerList": {"List": [{"Text": {"fieldList": fl}}]}}))
    r = vb.Regula()
    assert r.local and all(vb.score(r.read(Path(__file__))[0], TRUTH).values())


class _Cloud:
    name, local = "cloud", False
    sent = []

    def ready(self):
        return ""

    def read(self, path):
        self.sent.append(path.name)
        return dict(TRUTH), {}


def test_only_generated_documents_go_to_a_cloud_service(tmp_path, monkeypatch):
    vb = _tool()
    monkeypatch.setattr(vb, "service", lambda name: _Cloud())
    _Cloud.sent = []
    (tmp_path / "made.jpg").write_bytes(b"made up")
    (tmp_path / "slipped_in.jpg").write_bytes(b"a real passport")
    import hashlib
    (tmp_path / "GENERATED.json").write_text(json.dumps({"sha256": {"made.jpg": hashlib.sha256(b"made up").hexdigest()}}), encoding="utf-8")
    (tmp_path / "truth.json").write_text(json.dumps({"made.jpg": TRUTH, "slipped_in.jpg": TRUTH}), encoding="utf-8")
    vb.run(tmp_path, ["cloud"], tmp_path / "out", None, {}, False, None)
    assert _Cloud.sent == ["made.jpg"]


def test_a_real_folder_is_never_read_by_a_cloud_service(tmp_path, monkeypatch):
    vb = _tool()
    monkeypatch.setattr(vb, "service", lambda name: _Cloud())
    _Cloud.sent = []
    (tmp_path / "p.jpg").write_bytes(b"a real passport")
    (tmp_path / "labels.json").write_text(json.dumps({"p.jpg": TRUTH}), encoding="utf-8")
    with pytest.raises(SystemExit):
        vb.run(tmp_path, ["cloud"], tmp_path / "out", None, {}, False, tmp_path / "labels.json")
    assert _Cloud.sent == []


def test_local_addresses():
    vb = _tool()
    assert vb.is_local_url("http://localhost:8080") and vb.is_local_url("http://127.0.0.1:1") and vb.is_local_url("http://[::1]:80")
    assert not vb.is_local_url("https://api.microblink.com/v1") and not vb.is_local_url("http://10.0.0.5")
