"""An admin turns face comparison on and off through the API, with no restart (PUT /v1/settings/face-compare)."""

import pytest

from app import jobs, settings
from tests.test_model_and_training import png_bytes
from tests.test_openshift_review import events, h, svc as svc_fixture  # noqa: F401

svc = svc_fixture


@pytest.fixture
def client(svc, monkeypatch):
    monkeypatch.setenv("SETTINGS_CACHE_SECONDS", "0")
    monkeypatch.setenv("FACE_COMPARE", "0")
    settings.bind(None)
    return svc


def compare(client):
    files = [("document", ("p.png", png_bytes(), "image/png")), ("photo", ("f.png", png_bytes(), "image/png"))]
    return client.post("/v1/faces/compare", files=files, headers=h("portal-a"))


def test_the_environment_decides_until_an_admin_sets_it(client):
    c, _ = client
    state = c.get("/v1/settings/face-compare", headers=h("ops")).json()
    assert state == {"enabled": False, "source": "environment", "environmentDefault": False}
    assert compare(c).json()["detail"]["code"] == "face_compare_disabled"


def test_an_admin_turns_it_on_and_off_with_no_restart(client):
    c, tmp = client
    on = c.put("/v1/settings/face-compare", json={"enabled": True}, headers=h("ops")).json()
    assert on["enabled"] is True and on["source"] == "api" and on["changedBy"] and on["changedAt"]
    assert compare(c).status_code != 404                       # on: the comparison runs (or reports its models missing)
    off = c.put("/v1/settings/face-compare", json={"enabled": False}, headers=h("ops")).json()
    assert off["enabled"] is False and off["source"] == "api"
    assert compare(c).json()["detail"]["code"] == "face_compare_disabled"
    changes = [e for e in events(tmp / "audit.log") if e.get("event") == "setting_changed"]
    assert [e["value"] for e in changes] == ["on", "off"]


@pytest.mark.parametrize("key", ["portal-a", "review-a"])
def test_only_admin_keys_may_read_or_change_it(client, key):
    c, _ = client
    assert c.put("/v1/settings/face-compare", json={"enabled": True}, headers=h(key)).status_code == 403
    assert c.get("/v1/settings/face-compare", headers=h(key)).status_code == 403
    assert c.get("/v1/settings/face-compare", headers=h("ops")).json()["enabled"] is False


def test_a_bad_value_is_refused(client):
    c, _ = client
    assert c.put("/v1/settings/face-compare", json={"enabled": "maybe"}, headers=h("ops")).status_code == 422


def test_the_value_survives_a_restart_and_is_shared_by_every_instance(tmp_path, monkeypatch):
    monkeypatch.setenv("SETTINGS_CACHE_SECONDS", "0")
    first = jobs.SqliteJobStore(str(tmp_path / "jobs.db"))
    first.set_setting("face_compare", "on", "ops")
    second = jobs.SqliteJobStore(str(tmp_path / "jobs.db"))          # another pod, or the same one after a restart
    settings.bind(second)
    try:
        assert settings.flag("face_compare", False) == (True, "api")
    finally:
        settings.bind(None)


def test_an_unreachable_store_falls_back_to_the_environment(monkeypatch):
    class Broken:
        def get_setting(self, name):
            raise OSError("database down")
    monkeypatch.setenv("SETTINGS_CACHE_SECONDS", "0")
    settings.bind(Broken())
    try:
        assert settings.flag("face_compare", True) == (True, "environment")
    finally:
        settings.bind(None)
