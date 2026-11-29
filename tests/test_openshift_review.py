"""Fixes from the CPU-only OpenShift solution verification (29 Nov 2026). Each test names the report's finding."""
import hashlib
import json
import os
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import audit, config, crypto, jobs, main, metrics, security, signing, startup
from app.model_registry import ManifestError, ModelInfo, Registry, signed_file_ok
from app.training_store import TrainingStore, approval_message, approved_correction, record_digest
from tests.prod_env import safe_production
from tests.test_model_and_training import FixedEngine, png_bytes

ROOT = Path(__file__).resolve().parent.parent
KEYS = {"portal-a": "a" * 40, "portal-b": "b" * 40, "review-a": "r" * 40, "review-all": "w" * 40, "ops": "o" * 40}


class _HoldPool:
    """Accepts jobs and never runs them, so they stay pending."""

    def submit(self, *a, **k):
        return None


@pytest.fixture
def svc(tmp_path, monkeypatch):
    entries = [
        {"name": "portal-a", "sha256": hashlib.sha256(KEYS["portal-a"].encode()).hexdigest(), "role": "uploader", "tenant": "a"},
        {"name": "portal-b", "sha256": hashlib.sha256(KEYS["portal-b"].encode()).hexdigest(), "role": "uploader", "tenant": "b"},
        {"name": "review-a", "sha256": hashlib.sha256(KEYS["review-a"].encode()).hexdigest(), "role": "reviewer", "tenant": "a"},
        {"name": "review-all", "sha256": hashlib.sha256(KEYS["review-all"].encode()).hexdigest(), "role": "reviewer",
         "tenants": ["*"]},
        {"name": "ops", "sha256": hashlib.sha256(KEYS["ops"].encode()).hexdigest(), "role": "admin"},
    ]
    f = tmp_path / "keys.json"
    f.write_text(json.dumps(entries))
    monkeypatch.setenv("API_KEYS_FILE", str(f))
    monkeypatch.delenv("API_KEYS", raising=False)
    monkeypatch.delenv("API_KEY_SHA256", raising=False)
    monkeypatch.setenv("AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    monkeypatch.setattr(main, "get_engine", lambda: FixedEngine())
    monkeypatch.setattr(main, "store", jobs.JobStore())
    monkeypatch.setattr(main, "training", TrainingStore(tmp_path / "store"))
    monkeypatch.setattr(main, "_inflight", set())
    monkeypatch.setattr(security, "limiter", security.RateLimiter())
    return TestClient(main.app), tmp_path


def h(name, **extra):
    return {"X-API-Key": KEYS[name], **extra}


def upload(client, name="portal-a", headers=None, consent=False):
    return client.post("/v1/documents/extract", files=[("files", ("p.png", png_bytes(), "image/png"))],
                       data={"consent_training": "true" if consent else "false"}, headers={**h(name), **(headers or {})})


def events(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


# ---------------------------------------------------------------------------------------------------------- S8, S9


def test_s8_every_answer_carries_hsts(svc):
    client, _ = svc
    for path in ("/healthz", "/v1/models"):
        assert "max-age=31536000" in client.get(path, headers=h("ops")).headers["strict-transport-security"]


def test_s9_validation_errors_do_not_repeat_what_was_sent(svc):
    client, _ = svc
    r = client.post("/v1/mrz/parse", json={"lines": "ERIKSSON-SECRET"}, headers=h("portal-a"))
    assert r.status_code == 422 and "ERIKSSON-SECRET" not in r.text
    assert r.json()["detail"][0]["loc"] == ["body", "lines"] and "input" not in r.json()["detail"][0]


def test_s9_role_is_checked_before_the_body_is_read(svc):
    client, log = svc
    # a reviewer may not upload: refused before the multipart body is parsed (a broken body would otherwise give 400/422)
    r = client.post("/v1/documents/extract", content=b"not multipart at all", headers=h("review-a", **{"Content-Type": "multipart/form-data; boundary=x"}))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden"
    r = client.post("/v1/mrz/parse", content=b"{broken", headers=h("ops", **{"Content-Type": "application/json"}))
    assert r.status_code == 403
    assert security.permission_for("/v1/jobs/" + "a" * 32 + "/corrections") == "correct"
    assert any(e["event"] == "forbidden" for e in events(log / "audit.log"))


# ---------------------------------------------------------------------------------------------------------- S2, S3


def test_s2_one_key_cannot_take_the_whole_queue(svc, monkeypatch):
    client, log = svc
    monkeypatch.setattr(main, "_ocr_pool", _HoldPool())
    monkeypatch.setenv("MAX_PENDING_JOBS", "4")
    monkeypatch.delenv("MAX_PENDING_PER_KEY", raising=False)       # two uploading keys: half the queue each by default
    assert config.max_pending_per_key() == 2
    assert [upload(client).status_code for _ in range(3)] == [202, 202, 429]
    r = upload(client)
    assert r.json()["detail"]["code"] == "key_busy" and r.headers["retry-after"]
    assert upload(client, "portal-b").status_code == 202          # the other caller still gets in
    assert sum(1 for e in events(log / "audit.log") if e.get("reason") == "key_busy") == 1     # recorded once a minute


def test_s2_per_key_limit_from_the_key_file_and_setting(svc, monkeypatch, tmp_path):
    client, _ = svc
    monkeypatch.setattr(main, "_ocr_pool", _HoldPool())
    monkeypatch.setenv("MAX_PENDING_JOBS", "10")
    monkeypatch.setenv("MAX_PENDING_PER_KEY", "1")
    assert [upload(client).status_code for _ in range(2)] == [202, 429]
    monkeypatch.setenv("MAX_PENDING_PER_KEY", "0")                 # 0: no limit of its own
    assert upload(client).status_code == 202
    entries = json.loads(Path(os.environ["API_KEYS_FILE"]).read_text())
    entries[1]["max_pending"] = 1
    Path(os.environ["API_KEYS_FILE"]).write_text(json.dumps(entries))
    os.utime(os.environ["API_KEYS_FILE"], (1, 2))
    assert [upload(client, "portal-b").status_code for _ in range(2)] == [202, 429]


def test_s2_single_uploading_key_keeps_the_whole_queue(monkeypatch):
    monkeypatch.delenv("API_KEYS_FILE", raising=False)
    monkeypatch.setenv("API_KEYS", "k" * 40)
    monkeypatch.delenv("MAX_PENDING_PER_KEY", raising=False)
    assert config.max_pending_per_key() == 0


@pytest.mark.parametrize("make", [lambda p: jobs.JobStore(), lambda p: jobs.SqliteJobStore(str(p / "j.db"))])
def test_s2_stores_count_each_owner(tmp_path, make):
    st = make(tmp_path)
    assert st.create_if_room("c", "o1", 3, 2) and st.create_if_room("c", "o1", 3, 2)
    with pytest.raises(jobs.OwnerBusy):
        st.create_if_room("c", "o1", 3, 2)
    assert st.create_if_room("c", "o2", 3, 2) is not None
    assert st.create_if_room("c", "o3", 3, 2) is None              # the queue as a whole is full


# ---------------------------------------------------------------------------------------------------------- A3


def test_a3_a_retry_with_the_same_idempotency_key_returns_the_same_job(svc):
    client, _ = svc
    first = upload(client, headers={"Idempotency-Key": "upload-123"}).json()
    again = upload(client, headers={"Idempotency-Key": "upload-123"}).json()
    assert again["jobId"] == first["jobId"] and again["reused"] is True
    other = upload(client, "portal-b", headers={"Idempotency-Key": "upload-123"}).json()
    assert other["jobId"] != first["jobId"]                          # bound to the caller: another key gets its own job
    assert upload(client, headers={"Idempotency-Key": "upload-124"}).json()["jobId"] != first["jobId"]
    assert upload(client, headers={"Idempotency-Key": "bad key with spaces"}).status_code == 422


def test_a3_the_store_keeps_a_digest_not_the_callers_value(tmp_path):
    st = jobs.SqliteJobStore(str(tmp_path / "j.db"))
    d = jobs.idem_digest("owner", "portal-upload-9")
    job = st.create_if_room("c", "owner", 5, 0, "a", d)
    again = st.create_if_room("c", "owner", 5, 0, "a", d)
    assert again.id == job.id and again.reused and again.tenant == "a"
    assert b"portal-upload-9" not in (tmp_path / "j.db").read_bytes()


def test_a3_long_poll_answers_when_the_job_is_done(svc):
    client, _ = svc
    job = upload(client).json()["jobId"]
    r = client.get(f"/v1/jobs/{job}?wait=5", headers=h("portal-a"))
    assert r.status_code == 200 and r.json()["status"] == "done"
    assert client.get(f"/v1/jobs/{job}?wait=999", headers=h("portal-a")).status_code == 422


def test_a3_long_poll_gives_up_after_the_wait(svc, monkeypatch):
    client, _ = svc
    monkeypatch.setattr(main, "_ocr_pool", _HoldPool())
    monkeypatch.setenv("LONG_POLL_MAX_SECONDS", "0.5")
    job = upload(client).json()["jobId"]
    r = client.get(f"/v1/jobs/{job}?wait=10", headers=h("portal-a"))
    assert r.status_code == 200 and r.json()["status"] == "queued"


# ---------------------------------------------------------------------------------------------------------- S4 / A2


def test_s4_reviewers_open_only_their_tenants_jobs(svc):
    client, log = svc
    job_a = upload(client, "portal-a").json()["jobId"]
    job_b = upload(client, "portal-b").json()["jobId"]
    assert client.get(f"/v1/jobs/{job_a}", headers=h("review-a")).status_code == 200
    r = client.get(f"/v1/jobs/{job_b}", headers=h("review-a"))
    assert r.status_code == 404                                       # the same answer as an unknown job
    assert client.get(f"/v1/jobs/{job_b}", headers=h("review-all")).status_code == 200
    assert client.get(f"/v1/jobs/{job_a}", headers=h("portal-b")).status_code == 404
    refused = [e for e in events(log / "audit.log") if e["event"] == "job_read_refused"]
    assert {e["reason"] for e in refused} == {"other_tenant", "other_owner"}
    assert any(e["event"] == "job_read" and e.get("key_name") == "review-a" for e in events(log / "audit.log"))


def test_s4_tenant_names_in_the_key_file_are_checked(tmp_path, monkeypatch):
    f = tmp_path / "k.json"
    f.write_text(json.dumps([{"sha256": "0" * 64, "role": "reviewer", "tenants": ["../x"]}]))
    monkeypatch.setenv("API_KEYS_FILE", str(f))
    with pytest.raises(RuntimeError, match="tenants"):
        security._keys()


# ---------------------------------------------------------------------------------------------------------- S5


def _correction(client, job, name="review-a", typed="someone else"):
    return client.post(f"/v1/jobs/{job}/corrections", headers=h(name),
                       json={"reviewer": typed, "document": {"surname": "SMITH"}, "lines": []})


def test_s5_the_reviewer_is_the_key_not_a_typed_name(svc, monkeypatch):
    client, tmp = svc
    monkeypatch.setenv("TRAINING_STORE_DIR", str(tmp / "store"))
    job = upload(client, consent=True).json()["jobId"]
    assert _correction(client, job).status_code == 201
    rec = json.loads(next((tmp / "store" / "jobs" / job / "corrections").glob("*.json")).read_text())
    assert rec["reviewer"] == "review-a" and rec["submittedByName"] == "review-a" and rec["reviewerNote"] == "someone else"
    store = main.training
    with pytest.raises(PermissionError):                              # the key's own name cannot approve it
        store.decide(job, "review-a", correction=record_digest(rec))


def test_s5_signed_approvals_bind_a_listed_approver(svc, monkeypatch, tmp_path):
    client, tmp = svc
    monkeypatch.setenv("TRAINING_STORE_DIR", str(tmp / "store"))
    job = upload(client, consent=True).json()["jobId"]
    assert _correction(client, job).status_code == 201
    store = main.training
    rec = json.loads(next((tmp / "store" / "jobs" / job / "corrections").glob("*.json")).read_text())
    digest = record_digest(rec)
    huda, _, huda_pub = signing.new_pair()
    other, _, _ = signing.new_pair()
    keys = tmp_path / "approvers.json"
    keys.write_text(json.dumps([{"name": "Huda", "public_key": signing.public_b64(huda.public_key())}]))
    monkeypatch.setenv("APPROVER_KEYS_FILE", str(keys))
    with pytest.raises(PermissionError, match="not signed"):
        store.decide(job, "Huda", correction=digest)                 # no signature
    bad = signing.sign(other, approval_message(job, digest, "approved", "Huda", []))
    with pytest.raises(PermissionError, match="not signed"):
        store.decide(job, "Huda", correction=digest, signature=bad)  # someone else's key
    with pytest.raises(PermissionError, match="not an approver"):
        store.decide(job, "Mona", correction=digest, signature=bad)
    good = signing.sign(huda, approval_message(job, digest, "approved", "Huda", []))
    store.decide(job, "Huda", correction=digest, signature=good)
    assert approved_correction(tmp / "store" / "jobs" / job)["approvedBy"] == "Huda"
    # an approval edited in the file afterwards (another approver name) no longer counts
    path = next((tmp / "store" / "jobs" / job / "corrections").glob("*.json"))
    data = json.loads(crypto.unseal_text(path.read_text()))
    data["approvedBy"] = "Mona"
    path.write_text(json.dumps(data))
    assert approved_correction(tmp / "store" / "jobs" / job) is None


# ---------------------------------------------------------------------------------------------------------- S6, S7


def _signed_registry(tmp_path, monkeypatch):
    key, priv, pub = signing.new_pair()
    (tmp_path / "sign.key").write_bytes(priv)
    (tmp_path / "manifest.pub").write_bytes(pub)
    reg = Registry(tmp_path / "models")
    (reg.base / "m1").mkdir(parents=True)
    (reg.base / "m1" / "w").write_text("weights")
    from app.model_registry import dir_sha256
    model = ModelInfo(id="m1", task="text_recognition", lang="en", version="v1", path="m1", active=True,
                      sha256=dir_sha256(reg.base / "m1"))
    monkeypatch.setenv("MANIFEST_SIGNING_KEY_FILE", str(tmp_path / "sign.key"))
    reg.save([model])
    monkeypatch.delenv("MANIFEST_SIGNING_KEY_FILE")
    monkeypatch.setenv("MANIFEST_PUBLIC_KEY_FILE", str(tmp_path / "manifest.pub"))
    return reg


def test_s6_ed25519_signed_manifest_is_required_and_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIFEST_STATE_FILE", str(tmp_path / "state.json"))
    reg = _signed_registry(tmp_path, monkeypatch)
    assert [m.id for m in reg.models()] == ["m1"]
    data = json.loads(reg.manifest_path.read_text())
    data["models"][0]["sha256"] = "0" * 64                           # swap a checksum without the private key
    reg.manifest_path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="Ed25519"):
        reg.models()
    data.pop("ed25519")
    reg.manifest_path.write_text(json.dumps(data))
    with pytest.raises(ManifestError):
        reg.models()


def test_s6_checksum_file_needs_its_ed25519_signature(tmp_path, monkeypatch):
    key, priv, pub = signing.new_pair()
    (tmp_path / "k").write_bytes(priv)
    (tmp_path / "p").write_bytes(pub)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("abc  mrz.traineddata\n")
    monkeypatch.setenv("MANIFEST_PUBLIC_KEY_FILE", str(tmp_path / "p"))
    assert not signed_file_ok(sums)
    monkeypatch.setenv("MANIFEST_SIGNING_KEY_FILE", str(tmp_path / "k"))
    from app.model_registry import sign_file_ed25519
    assert sign_file_ed25519(sums) and signed_file_ok(sums)
    sums.write_text("def  mrz.traineddata\n")
    assert not signed_file_ok(sums)


def test_s6_release_signing_step(tmp_path, monkeypatch):
    from app import sign_models
    _, priv, _ = signing.new_pair()
    (tmp_path / "k").write_bytes(priv)
    reg = Registry(tmp_path / "models")
    (reg.base / "m1").mkdir(parents=True)
    (reg.base / "m1" / "w").write_text("x")
    from app.model_registry import dir_sha256
    reg.save([ModelInfo(id="m1", task="text_detection", lang="any", version="p", path="m1", active=True,
                        sha256=dir_sha256(reg.base / "m1"))])
    monkeypatch.setenv("MANIFEST_SIGNING_KEY_FILE", str(tmp_path / "k"))
    assert sign_models.main([str(reg.base), str(tmp_path / "out.pub")]) == 0
    monkeypatch.delenv("MANIFEST_SIGNING_KEY_FILE")
    monkeypatch.setenv("MANIFEST_PUBLIC_KEY_FILE", str(tmp_path / "out.pub"))
    assert reg.models()[0].id == "m1"
    (reg.base / "m1" / "w").write_text("changed")                    # a model that no longer matches is not signed
    monkeypatch.setenv("MANIFEST_SIGNING_KEY_FILE", str(tmp_path / "k"))
    monkeypatch.delenv("MANIFEST_PUBLIC_KEY_FILE")
    assert sign_models.main([str(reg.base), str(tmp_path / "out2.pub")]) == 1


def test_s7_running_readers_do_not_swap_models_in_production(monkeypatch):
    monkeypatch.setenv("PRODUCTION", "1")
    monkeypatch.delenv("MODEL_HOT_SWAP", raising=False)
    assert config.model_hot_swap() is False
    monkeypatch.setenv("PRODUCTION", "0")
    assert config.model_hot_swap() is True
    src = (ROOT / "app" / "engines" / "paddle_ocr.py").read_text()
    assert src.count("config.model_hot_swap()") >= 3


# ---------------------------------------------------------------------------------------------------------- start-up checks


def test_production_refuses_the_settings_the_report_named(tmp_path, monkeypatch):
    for name in ("DATABASE_URL", "DATABASE_URL_FILE", "SINGLE_HOST", "MANIFEST_PUBLIC_KEY_FILE", "MANIFEST_HMAC_KEY",
                 "MANIFEST_HMAC_KEY_FILE", "DATA_CIPHER", "METRICS_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    from cryptography.fernet import Fernet
    (tmp_path / "k").write_text(Fernet.generate_key().decode())
    monkeypatch.setenv("DATA_KEY_FILE", str(tmp_path / "k"))
    text = " | ".join(startup.common_problems())
    for words in ("SINGLE_HOST=1", "not signed", "DATA_CIPHER=aes256gcm"):
        assert words in text, words
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/visa?sslmode=require")
    assert "verify-full" in " | ".join(startup.common_problems())
    (tmp_path / "url").write_text("postgresql://u:p@db/visa?sslmode=verify-full&sslrootcert=/ca.crt\n")
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL_FILE", str(tmp_path / "url"))
    assert config.database_url().endswith("/ca.crt")
    monkeypatch.setenv("DATA_CIPHER", "aes256gcm")
    monkeypatch.setenv("PRODUCTION", "1")
    safe_production(monkeypatch, tmp_path)
    monkeypatch.delenv("SINGLE_HOST")
    assert startup.common_problems() == []
    monkeypatch.setenv("METRICS_ENABLED", "1")
    monkeypatch.setenv("API_KEYS", "k" * 40)
    assert any("METRICS_TOKEN" in p for p in main.production_problems())
    monkeypatch.setenv("MAX_PENDING_JOBS", "19 2")
    assert any("MAX_PENDING_JOBS" in p for p in main.production_problems())


def test_a5_every_setting_must_be_readable():
    os.environ.pop("WORK_MAX_SIDE", None)
    config.validate()
    os.environ["WORK_MAX_SIDE"] = "2000px"
    try:
        with pytest.raises(ValueError, match="WORK_MAX_SIDE"):
            config.validate()
    finally:
        os.environ.pop("WORK_MAX_SIDE")


# ---------------------------------------------------------------------------------------------------------- O1-O10


def test_o1_o2_image_runs_as_any_user_in_group_0_on_8443():
    text = (ROOT / "Dockerfile").read_text()
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    assert "USER 1001" in code and "VOLUME" not in code and "EXPOSE 8443" in code and "EXPOSE 443\n" not in code
    assert "chgrp -R 0 /data" in code and "chmod -R g=u /data" in code
    assert "*@sha256:*" in code                                      # an unpinned base image stops the build
    assert "NOT yet built" not in text
    assert 'PORT="${PORT:-8443}"' in (ROOT / "docker-entrypoint.sh").read_text()


def test_o_openshift_manifests_are_restricted_v2_ready():
    yaml = pytest.importorskip("yaml")
    docs = [d for d in yaml.safe_load_all((ROOT / "deploy" / "openshift" / "visa-ocr.yaml").read_text()) if d]
    kinds = {d["kind"] for d in docs}
    assert {"Deployment", "Service", "Route", "HorizontalPodAutoscaler", "ScaledObject", "PodDisruptionBudget",
            "NetworkPolicy", "ConfigMap"} <= kinds
    deps = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Deployment"}
    for dep in deps.values():
        pod = dep["spec"]["template"]["spec"]
        c = pod["containers"][0]
        assert pod["securityContext"]["runAsNonRoot"] and "runAsUser" not in pod["securityContext"]
        assert c["securityContext"]["readOnlyRootFilesystem"] and c["securityContext"]["capabilities"]["drop"] == ["ALL"]
        assert {"readinessProbe", "livenessProbe", "startupProbe"} <= set(c)
        assert not any("hostPath" in v for v in pod["volumes"])
    worker = deps["visa-ocr-worker"]
    cms = {d["metadata"]["name"]: d["data"] for d in docs if d["kind"] == "ConfigMap"}
    assert worker["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] > int(cms["visa-ocr-worker"]["JOB_MAX_SECONDS"])
    assert cms["visa-ocr-api"]["WORKER_THREADS"] == "0" and cms["visa-ocr-api"]["WARM_UP"] == "0"
    assert cms["visa-ocr-common"]["AUDIT_LOG_FILE"] == "-" and "verify-full" in (ROOT / "deploy/openshift/visa-ocr.yaml").read_text()
    route = next(d for d in docs if d["kind"] == "Route")
    assert route["spec"]["path"] == "/v1" and route["spec"]["tls"]["termination"] == "reencrypt"


def test_o3_api_only_pods_start_no_reader(monkeypatch):
    started = []
    monkeypatch.setattr(main.readers, "start", lambda: started.append(1))

    class Q(jobs.JobStore):
        queue = True

        def requeue_stale(self):
            return 0

        def claim(self):
            return None
    monkeypatch.setattr(main, "store", Q())
    monkeypatch.setenv("WORKER_THREADS", "0")
    with TestClient(main.app):
        pass
    assert started == []
    monkeypatch.setattr(main, "store", jobs.JobStore())
    with TestClient(main.app):
        pass
    assert started == [1]


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_o8_worker_has_health_and_metrics_endpoints(monkeypatch):
    from app import health_server
    monkeypatch.setenv("METRICS_ENABLED", "1")
    monkeypatch.setenv("METRICS_TOKEN", "t" * 20)

    class Store:
        ok = True

        def ping(self):
            if not self.ok:
                raise OSError("db down")
    st = Store()
    port = _free_port()
    httpd = health_server.serve(st, port)
    try:
        health_server.turned()
        get = lambda p, **hd: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{p}", headers=hd), timeout=5)
        assert json.load(get("/healthz"))["status"] == "ok"
        assert get("/readyz").status == 200
        st.ok = False
        with pytest.raises(urllib.error.HTTPError) as exc:
            get("/readyz")
        assert exc.value.code == 503
        with pytest.raises(urllib.error.HTTPError) as exc:
            get("/metrics")
        assert exc.value.code == 401
        metrics.inc("visa_ocr_jobs_total", outcome="done", kind="passport", needs_review="no", code="")
        assert b"visa_ocr_jobs_total" in get("/metrics", Authorization="Bearer " + "t" * 20).read()
        monkeypatch.setattr(health_server, "_last_turn", health_server._last_turn - 10_000)
        with pytest.raises(urllib.error.HTTPError) as exc:
            get("/healthz")
        assert exc.value.code == 503
    finally:
        httpd.shutdown()
    assert health_server.serve(st, 0) is None


def test_o7_a8_metrics_count_requests_and_jobs_without_document_data(svc, monkeypatch):
    client, _ = svc
    metrics.reset()
    monkeypatch.setenv("METRICS_ENABLED", "1")
    monkeypatch.setenv("METRICS_TOKEN", "m" * 20)
    job = upload(client).json()["jobId"]
    client.get(f"/v1/jobs/{job}", headers=h("portal-a"))
    assert client.get("/metrics").status_code == 401
    text = client.get("/metrics", headers={"Authorization": "Bearer " + "m" * 20}).text
    assert 'visa_ocr_http_requests_total{method="POST",route="/v1/documents/extract",status="2xx"}' in text
    assert 'route="/v1/jobs/{job_id}"' in text and job not in text
    assert "visa_ocr_jobs_total{" in text and "visa_ocr_read_seconds_bucket" in text and "visa_ocr_queue_depth" in text
    assert "ERIKSSON" not in text
    monkeypatch.setenv("METRICS_ENABLED", "0")
    assert client.get("/metrics").status_code == 404


def test_o6_audit_events_to_stdout(monkeypatch, capsys):
    monkeypatch.setenv("AUDIT_LOG_FILE", "-")
    audit.event("unit_test", job="j1")
    out = capsys.readouterr().out
    assert json.loads(out.strip().splitlines()[-1])["event"] == "unit_test" and not audit.write_failed


# ---------------------------------------------------------------------------------------------------------- CPU


def test_cpu_rapidocr_threads_are_capped_to_the_readers_share(monkeypatch):
    rutils = pytest.importorskip("rapidocr_onnxruntime.utils")
    from app.engines import rapid_ocr
    before = rutils.SessionOptions
    try:
        rapid_ocr._cap_onnx_threads(3)
        opts = rutils.SessionOptions()
        assert opts.intra_op_num_threads == 3 and opts.inter_op_num_threads == 1
    finally:
        rutils.SessionOptions = before
    monkeypatch.setenv("RAPIDOCR_THREADS", "2")
    assert config.rapidocr_threads() == 2
    monkeypatch.delenv("RAPIDOCR_THREADS")
    monkeypatch.setenv("READER_PROCESSES", "4")
    monkeypatch.setattr(main.readers, "container_cores", lambda: 8.0)
    monkeypatch.setenv("RAPIDOCR_SESSIONS", "1")
    assert config.rapidocr_threads() == 2


def test_cpu_onednn_is_a_switch_off_by_default(monkeypatch):
    monkeypatch.delenv("PADDLE_MKLDNN", raising=False)
    assert config.paddle_mkldnn() is False
    src = (ROOT / "app" / "engines" / "paddle_ocr.py").read_text()
    assert "enable_mkldnn=False" not in src and src.count("enable_mkldnn=config.paddle_mkldnn()") == 3


# ---------------------------------------------------------------------------------------------------------- S10


def test_s10_scan_command_file_is_private_to_the_group(tmp_path, monkeypatch):
    from app import uploads
    seen = tmp_path / "seen"
    script = tmp_path / "scan.sh"
    script.write_text(f"#!/bin/sh\nstat -c %a \"$1\" > {seen}\ndirname \"$1\" >> {seen}\nexit 0\n")
    script.chmod(0o755)
    (tmp_path / "scan").mkdir(mode=0o750)
    monkeypatch.setenv("UPLOAD_SCAN_COMMAND", str(script))
    monkeypatch.setenv("UPLOAD_SCAN_DIR", str(tmp_path / "scan"))
    monkeypatch.delenv("UPLOAD_SCAN_SOCKET", raising=False)
    uploads.scan_for_malware(b"data")
    mode, folder = seen.read_text().split()
    assert mode == "640" and folder == str(tmp_path / "scan") and not list((tmp_path / "scan").iterdir())


@pytest.mark.parametrize("reply,outcome", [(b"stream: OK\0", None), (b"stream: Eicar FOUND\0", "malware_detected"),
                                           (b"INSTREAM size limit exceeded. ERROR\0", "scan_unavailable")])
def test_s10_clamd_stream_needs_no_file(tmp_path, monkeypatch, reply, outcome):
    from app import uploads
    path = str(tmp_path / "clamd.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    got = []

    def serve():
        conn, _ = srv.accept()
        with conn:
            buf = b""
            while not buf.endswith(b"\0\0\0\0"):
                part = conn.recv(65536)
                if not part:
                    break
                buf += part
            got.append(buf)
            conn.sendall(reply)
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    monkeypatch.setenv("UPLOAD_SCAN_SOCKET", path)
    monkeypatch.delenv("UPLOAD_SCAN_COMMAND", raising=False)
    try:
        if outcome is None:
            uploads.scan_for_malware(b"upload bytes")
        else:
            with pytest.raises(uploads.UploadError) as exc:
                uploads.scan_for_malware(b"upload bytes")
            assert exc.value.detail["code"] == outcome
    finally:
        t.join(5)
        srv.close()
    assert got[0].startswith(b"zINSTREAM\0") and b"upload bytes" in got[0]


def test_s10_unreachable_scanner_refuses_the_upload(tmp_path, monkeypatch):
    from app import uploads
    monkeypatch.setenv("UPLOAD_SCAN_SOCKET", str(tmp_path / "missing.sock"))
    with pytest.raises(uploads.UploadError) as exc:
        uploads.scan_for_malware(b"x")
    assert exc.value.status_code == 503


# ---------------------------------------------------------------------------------------------------------- S11


def test_s11_gcm_key_is_derived_not_shared_with_fernet(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    import base64
    (tmp_path / "k").write_text(Fernet.generate_key().decode())
    monkeypatch.setenv("DATA_KEY_FILE", str(tmp_path / "k"))
    monkeypatch.setenv("DATA_CIPHER", "aes256gcm")
    sealed = crypto.seal(b"secret", b"ctx")
    blob = base64.urlsafe_b64decode(sealed[7:])
    raw = crypto._cache[3][0]
    with pytest.raises(Exception):
        AESGCM(raw).decrypt(blob[:12], blob[12:], b"ctx")            # the file's key bytes alone do not open it
    assert crypto.unseal(sealed, b"ctx") == b"secret"


def _keyed(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    (tmp_path / "k").write_text(Fernet.generate_key().decode())
    monkeypatch.setenv("DATA_KEY_FILE", str(tmp_path / "k"))
    monkeypatch.setenv("DATA_CIPHER", "aes256gcm")


def test_s4_tenant_is_sealed_with_the_job_values(tmp_path, monkeypatch):
    """A database writer who moves a job to another tenant (so that tenant's reviewers could open it) gets a value that no
    longer opens, as for the owner column."""
    import sqlite3
    _keyed(tmp_path, monkeypatch)
    st = jobs.SqliteJobStore(str(tmp_path / "j.db"))
    job = st.create_if_room("c", "owner1", 5, 0, "tenant-a")
    st.update(job.id, status="done", result={"surname": "ALPHA"})
    assert st.get(job.id).result == {"surname": "ALPHA"}
    db = sqlite3.connect(str(tmp_path / "j.db"))
    db.execute("UPDATE jobs SET tenant='tenant-b' WHERE id=?", (job.id,))
    db.commit()
    with pytest.raises(crypto.DataKeyError):
        st.get(job.id)
    db.execute("UPDATE jobs SET tenant='default' WHERE id=?", (job.id,))
    db.commit()
    with pytest.raises(crypto.DataKeyError):
        st.get(job.id)


def test_s4_default_tenant_rows_keep_their_earlier_seal(tmp_path, monkeypatch):
    """Rows of the default tenant are sealed as before tenants existed: data written by the previous version still opens."""
    _keyed(tmp_path, monkeypatch)
    assert crypto.row_identity("o1", "default") == crypto.row_identity("o1", None) == "o1"
    assert crypto.row_identity("o1", "a") != "o1"
    st = jobs.SqliteJobStore(str(tmp_path / "j.db"))
    job = st.create("c", "o1")
    old = crypto.seal_text(json.dumps({"surname": "OLD"}), crypto.job_context(job.id, "result", "o1"))
    import sqlite3
    db = sqlite3.connect(str(tmp_path / "j.db"))
    db.execute("UPDATE jobs SET result=?, status='done' WHERE id=?", (old, job.id))
    db.commit()
    assert st.get(job.id).result == {"surname": "OLD"}


def test_run3_25_a_piece_of_the_mrz_split_off_by_the_reader_is_not_a_printed_copy():
    """Run-3 lead 25: MRZ text read without its fillers, in a separate line, must not confirm the document number. Text that
    sits inside an MRZ line's box is part of the MRZ, however it was read."""
    from app.review import _page_values, number_on_page
    mrz = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    boxes = [{"image": 0, "box": [40, 800, 1160, 840]}, {"image": 0, "box": [40, 850, 1160, 890]}]
    split = [{"image": 0, "text": "L898902C3", "box": [[40, 852], [300, 852], [300, 888], [40, 888]]}]
    assert not number_on_page("L898902C3", _page_values(split, mrz, boxes)["tokens"])
    printed = [{"image": 0, "text": "L898902C3", "box": [[700, 200], [960, 200], [960, 236], [700, 236]]}]
    assert number_on_page("L898902C3", _page_values(printed, mrz, boxes)["tokens"])      # the real printed copy still counts
    assert number_on_page("L898902C3", _page_values(split, mrz, None)["tokens"])         # no boxes: as before


def test_run3_26_a_body_that_arrives_too_slowly_is_answered_408(monkeypatch):
    import asyncio
    monkeypatch.setenv("BODY_READ_SECONDS", "1")
    monkeypatch.setenv("API_KEYS", "k" * 40)
    sent = []

    async def app(scope, receive, send):
        while True:
            msg = await receive()
            if not msg.get("more_body"):
                break

    async def receive():
        await asyncio.sleep(5)                      # a client that never finishes its body
        return {"type": "http.request", "body": b"x", "more_body": False}

    async def send(msg):
        sent.append(msg)
    scope = {"type": "http", "path": "/v1/documents/extract", "method": "POST",
             "headers": [(b"x-api-key", b"k" * 40), (b"content-length", b"10")]}
    asyncio.run(security.BodyLimit(app)(scope, receive, send))
    assert sent[0]["status"] == 408


def test_run3_26_s1_connection_limit_and_mtls_options_in_the_start_script(tmp_path):
    import subprocess
    script = (ROOT / "docker-entrypoint.sh").read_text()
    assert "--limit-concurrency" in script and "--ssl-cert-reqs 2" in script and "--timeout-keep-alive 5" in script
    env = {"PATH": os.environ["PATH"], "API_KEYS": "k" * 40, "PRODUCTION": "0", "HOME": str(tmp_path),
           "TLS_CERT": str(tmp_path / "c.crt"), "TLS_KEY": str(tmp_path / "c.key"), "TLS_CLIENT_CA": str(tmp_path / "none.pem")}
    r = subprocess.run(["sh", str(ROOT / "docker-entrypoint.sh")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "TLS_CLIENT_CA" in r.stderr
    env.pop("TLS_CLIENT_CA")
    env["LIMIT_CONCURRENCY"] = "lots"
    r = subprocess.run(["sh", str(ROOT / "docker-entrypoint.sh")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "LIMIT_CONCURRENCY" in r.stderr


def test_run3_28_retraining_refuses_a_models_folder_others_can_write(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT))
    from training.auto_train import unsafe_paths
    models = tmp_path / "models"
    models.mkdir(mode=0o755)
    (models / "manifest.json").write_text("{}")
    os.chmod(tmp_path, 0o700)
    assert unsafe_paths([models, models / "manifest.json"]) == []
    os.chmod(models / "manifest.json", 0o666)
    assert "can be written by group or others" in " ".join(unsafe_paths([models / "manifest.json"]))
    os.chmod(models / "manifest.json", 0o644)
    os.chmod(models, 0o777)
    assert unsafe_paths([models])


def test_run3_34_tools_never_take_a_key_on_the_command_line(tmp_path):
    import argparse
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import keyarg
    for name in ("system_test.py", "perf_test.py", "capacity_test.py", "load_test.py"):
        src = (ROOT / "tools" / name).read_text()
        assert 'add_argument("--key"' not in src and 'add_argument("--api-key"' not in src and "keyarg.add(" in src
    f = tmp_path / "key"
    f.write_text("s" * 40 + "\n")
    os.chmod(f, 0o644)
    with pytest.raises(argparse.ArgumentTypeError, match="other accounts"):
        keyarg.read_file(str(f))
    os.chmod(f, 0o600)
    assert keyarg.read_file(str(f)) == "s" * 40


def test_run3_32_review_page_keeps_values_for_the_tab_only():
    src = (ROOT / "tools" / "read_folder.py").read_text()
    assert "sessionStorage.setItem" in src and "localStorage.setItem" not in src and "localStorage.removeItem(KEY)" in src


def test_s13_rapidocr_adapter_reads_every_result_shape():
    """The adapter takes the result of rapidocr-onnxruntime 1.2 and 1.4 and of rapidocr 3.x, so an upgrade trial needs no
    code change (docs/PERFORMANCE_TRIALS.md)."""
    from app.engines.rapid_ocr import _ocr
    box = [[0, 0], [9, 0], [9, 9], [0, 9]]
    assert _ocr(lambda img, **k: ([[box, "P<UTO", 0.9]], [0.1]), None) == [[box, "P<UTO", 0.9]]        # 1.2
    assert _ocr(lambda img, **k: ([["P<UTO", 0.9]], [0.1]), None, use_det=False) == [[None, "P<UTO", 0.9]]   # 1.4, no detection
    assert _ocr(lambda img, **k: (None, None), None) == []

    class Out:                                                                                         # 3.x
        txts, scores, boxes = ("P<UTO",), (0.9,), [box]
    assert _ocr(lambda img, **k: Out(), None) == [[box, "P<UTO", 0.9]]

    class RecOnly:
        txts, scores = ("P<UTO",), (0.9,)
    assert _ocr(lambda img, **k: RecOnly(), None) == [[None, "P<UTO", 0.9]]


def test_tampered_stored_row_is_refused_cleanly_and_recorded(tmp_path, monkeypatch):
    """A row whose owner or tenant was changed in the database does not open: the caller gets 404 like an unknown job (not
    a 500), and the security log records stored_data_refused."""
    import sqlite3
    _keyed(tmp_path, monkeypatch)
    monkeypatch.setenv("API_KEYS", "k" * 40)
    monkeypatch.setenv("AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    st = jobs.SqliteJobStore(str(tmp_path / "j.db"))
    monkeypatch.setattr(main, "store", st)
    owner = hashlib.sha256(("k" * 40).encode()).hexdigest()[:16]
    job = st.create_if_room("c", owner, 5, 0, "default")
    st.update(job.id, status="done", result={"surname": "A"})
    db = sqlite3.connect(str(tmp_path / "j.db"))
    db.execute("UPDATE jobs SET tenant='other' WHERE id=?", (job.id,))
    db.commit()
    r = TestClient(main.app).get(f"/v1/jobs/{job.id}", headers={"X-API-Key": "k" * 40})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "job_not_found"
    assert any(e["event"] == "stored_data_refused" for e in events(tmp_path / "audit.log"))


def test_run3_26_slow_body_gets_408_through_the_upload_form_parser(monkeypatch):
    """The form parser catches the time-out itself; the answer must still be 408, not its own 400."""
    import asyncio
    monkeypatch.setenv("BODY_READ_SECONDS", "1")
    monkeypatch.setenv("API_KEYS", "k" * 40)
    sent = []
    chunks = [b"--x\r\nContent-Disposition: form-data; name=\"files\"; filename=\"a.png\"\r\n\r\n"]

    async def receive():
        if chunks:
            return {"type": "http.request", "body": chunks.pop(), "more_body": True}
        await asyncio.sleep(5)
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)
    scope = {"type": "http", "path": "/v1/documents/extract", "method": "POST", "query_string": b"", "root_path": "",
             "scheme": "https", "server": ("t", 443), "client": ("127.0.0.1", 1), "http_version": "1.1",
             "headers": [(b"x-api-key", b"k" * 40), (b"content-type", b"multipart/form-data; boundary=x"),
                         (b"content-length", b"100000")]}
    asyncio.run(main.app(scope, receive, send))
    assert sent[0]["status"] == 408


def test_s12_unsafe_database_setting_refused_before_any_connection(monkeypatch, tmp_path):
    """With sslmode=require the service must refuse to start BEFORE it connects: otherwise the database password has already
    gone over a connection that does not check the server."""
    import importlib
    import sys as _sys
    import types
    tried = []
    fake = types.ModuleType("psycopg")
    fake.connect = lambda *a, **k: tried.append(a) or (_ for _ in ()).throw(OSError("would connect"))
    fake.OperationalError = OSError
    monkeypatch.setitem(_sys.modules, "psycopg", fake)
    monkeypatch.setenv("PRODUCTION", "1")
    monkeypatch.setenv("API_KEYS", "k" * 40)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:secret@db/visa?sslmode=require")
    try:
        with pytest.raises(RuntimeError, match="verify-full"):
            importlib.reload(main)
        assert tried == []
    finally:
        for name in ("PRODUCTION", "DATABASE_URL", "API_KEYS"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.delitem(_sys.modules, "psycopg", raising=False)
        importlib.reload(main)


def test_run3_34_short_forms_of_the_key_option_are_refused():
    import subprocess
    import sys as _sys
    r = subprocess.run([_sys.executable, str(ROOT / "tools" / "capacity_test.py"), "--images", "x", "--key", "abc"],
                       capture_output=True, text=True)
    assert r.returncode == 2 and "unrecognized arguments: --key abc" in r.stderr


def test_cpu_tesseract_uses_one_thread_per_call():
    """Tesseract's OpenMP threads per call are limited to one unless the operator sets OMP_THREAD_LIMIT: with a thread per
    visible core, parallel reads oversubscribe a pod's CPU limit (seen as a sixfold slow-down on a CI runner)."""
    import subprocess
    import sys as _sys
    out = subprocess.run([_sys.executable, "-c", "import app, os; print(os.environ['OMP_THREAD_LIMIT'])"], cwd=ROOT,
                         capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "OMP_THREAD_LIMIT"})
    assert out.stdout.strip() == "1"
    out = subprocess.run([_sys.executable, "-c", "import app, os; print(os.environ['OMP_THREAD_LIMIT'])"], cwd=ROOT,
                         capture_output=True, text=True, env={**os.environ, "OMP_THREAD_LIMIT": "4"})
    assert out.stdout.strip() == "4"
