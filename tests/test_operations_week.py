"""Operations changes: the degraded-step counter, the alert rules and the worker's one loop per reader."""
import inspect
import re
from pathlib import Path

import yaml

from app import metrics, worker

ROOT = Path(__file__).resolve().parent.parent


def test_a_skipped_optional_step_is_counted_without_personal_data():
    metrics.degraded("arabic_second_reader", ValueError("SMITH JOHN 123456"))
    text = metrics.render()
    assert 'visa_ocr_degraded_total{error="ValueError",step="arabic_second_reader"}' in text
    assert "SMITH" not in text


def test_alert_rules_only_use_metrics_the_service_exports():
    docs = [d for d in yaml.safe_load_all((ROOT / "deploy/openshift/visa-ocr.yaml").read_text(encoding="utf-8")) if d]
    rules = [r for d in docs if d["kind"] == "PrometheusRule" for g in d["spec"]["groups"] for r in g["rules"]]
    assert len(rules) >= 6
    ours = {m for r in rules for m in re.findall(r"visa_ocr_[a-z_]+", r["expr"])}
    known = {re.sub(r"_bucket$", "", m) for m in ours}
    assert known <= set(metrics._HELP), known - set(metrics._HELP)


def test_the_worker_pod_has_memory_for_both_readers_and_runs_a_loop_for_each():
    docs = [d for d in yaml.safe_load_all((ROOT / "deploy/openshift/visa-ocr.yaml").read_text(encoding="utf-8")) if d]
    dep = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "visa-ocr-worker")
    res = dep["spec"]["template"]["spec"]["containers"][0]["resources"]
    assert res["limits"]["memory"] == "4Gi"
    assert "readers.count()" in inspect.getsource(worker.main)
