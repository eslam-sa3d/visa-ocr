"""Concurrent load test against a running server: crashes, wrong answers, and the average and 95th percentile response
time of each call the compliance matrix asks about (5.3 OCR, 5.4 MRZ, 5.5 photo check, 5.6 face comparison).

  # one call
  python tools/load_test.py --url https://ocr.internal --call ocr --image page.png --expect-surname ERIKSSON -n 200 -c 16
  # a mix, the share of each call by weight
  python tools/load_test.py --url https://ocr.internal --mix ocr=6,passport=2,photo=3,face=1 \\
      --image page.png --photo me.jpg --expect-surname ERIKSSON -n 1000 -c 64 --json load.json

Calls:
  ocr       POST /v1/documents/extract, then the job is followed with long poll (?wait=) until it is done
  passport  POST /v1/passports/extract (MRZ only), followed the same way
  mrz       POST /v1/mrz/parse with the MRZ lines of --mrz-file (text only, no image)
  photo     POST /v1/photos/check with --photo
  face      POST /v1/faces/compare with --image (the passport page) and --photo
Response time is from the upload to the final answer, waiting in the queue included.
Set VISA_OCR_API_KEY (or --key-file PATH) when the server has API keys. Use generated or specimen documents only.
"""
import keyarg  # noqa: E402 - tools/keyarg.py, beside this file
import argparse
import concurrent.futures as cf
import json
import random
import statistics
import time
from collections import Counter, defaultdict

import requests

CALLS = ("ocr", "passport", "mrz", "photo", "face")


def _follow(a, h, r, t, endpoint_ok=202):
    if r.status_code != endpoint_ok:
        return "http_%d" % r.status_code
    jid = r.json()["jobId"]
    while time.time() - t < a.timeout:
        j = requests.get(f"{a.url}/v1/jobs/{jid}", params={"wait": 20}, headers=h, timeout=40).json()
        if j["status"] == "done":
            if not a.expect_surname:
                return "ok"
            return "ok" if j["result"]["document"].get("surname") == a.expect_surname else "WRONG"
        if j["status"] == "failed":
            return "failed:" + j["error"]["code"]
    return "timeout"


def one(a, call, data):
    h = {"X-API-Key": a.api_key} if a.api_key else {}
    t = time.time()
    try:
        if call in ("ocr", "passport"):
            path = "/v1/documents/extract" if call == "ocr" else "/v1/passports/extract"
            r = requests.post(a.url + path, files=[("files", ("x.png", data["image"], "image/png"))], headers=h, timeout=60)
            outcome = _follow(a, h, r, t)
        elif call == "mrz":
            r = requests.post(a.url + "/v1/mrz/parse", json={"lines": data["mrz"]}, headers=h, timeout=60)
            outcome = "ok" if r.status_code == 200 else "http_%d" % r.status_code
        elif call == "photo":
            r = requests.post(a.url + "/v1/photos/check", files={"file": ("me.jpg", data["photo"], "image/jpeg")},
                              headers=h, timeout=60)
            outcome = "ok" if r.status_code == 200 else "http_%d" % r.status_code
        else:
            r = requests.post(a.url + "/v1/faces/compare", files={"document": ("p.png", data["image"], "image/png"),
                                                                  "photo": ("me.jpg", data["photo"], "image/jpeg")},
                              headers=h, timeout=60)
            outcome = "ok" if r.status_code == 200 else "http_%d" % r.status_code
    except requests.RequestException as exc:
        outcome = "error:" + type(exc).__name__
    return call, outcome, time.time() - t


def summary(results):
    """Per call: count, outcomes, average, median, 95th percentile and slowest, in seconds."""
    by = defaultdict(list)
    for call, outcome, secs in results:
        by[call].append((outcome, secs))
    out = {}
    for call, rows in by.items():
        lat = sorted(s for _, s in rows)
        p95 = lat[max(0, -(-len(lat) * 95 // 100) - 1)]
        out[call] = {"count": len(rows), "outcomes": dict(Counter(o for o, _ in rows)),
                     "average": round(statistics.fmean(lat), 3), "median": round(statistics.median(lat), 3),
                     "p95": round(p95, 3), "max": round(lat[-1], 3)}
    return out


def parse_mix(text):
    mix = {}
    for part in (text or "").split(","):
        if part.strip():
            name, _, weight = part.partition("=")
            if name.strip() not in CALLS:
                raise SystemExit(f"unknown call {name!r}; choose from {', '.join(CALLS)}")
            mix[name.strip()] = float(weight or 1)
    return mix


def main(argv=None):
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--call", choices=CALLS, default="ocr")
    p.add_argument("--mix", help="several calls by weight, for example ocr=6,photo=3,face=1")
    p.add_argument("--image", help="a document page (ocr, passport, face)")
    p.add_argument("--photo", help="a personal photo (photo, face)")
    p.add_argument("--mrz-file", help="a text file with the MRZ lines (mrz)")
    p.add_argument("--expect-surname", default="")
    p.add_argument("-n", type=int, default=40)
    p.add_argument("-c", type=int, default=8)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--json", help="also write the summary to this file")
    keyarg.add(p, dest="api_key")
    a = p.parse_args(argv)
    mix = parse_mix(a.mix) or {a.call: 1.0}
    data = {"image": open(a.image, "rb").read() if a.image else b"",
            "photo": open(a.photo, "rb").read() if a.photo else b"",
            "mrz": [ln.strip() for ln in open(a.mrz_file, encoding="utf-8") if ln.strip()] if a.mrz_file else []}
    need = {"ocr": "image", "passport": "image", "face": "image", "photo": "photo", "mrz": "mrz"}
    for call in mix:
        if not data[need[call]] or (call == "face" and not data["photo"]):
            raise SystemExit(f"--{need[call].replace('mrz', 'mrz-file')} is needed for the {call} call")
    rng = random.Random(7)
    plan = rng.choices(list(mix), weights=list(mix.values()), k=a.n)
    started = time.time()
    with cf.ThreadPoolExecutor(a.c) as ex:
        results = list(ex.map(lambda call: one(a, call, data), plan))
    report = {"clients": a.c, "requests": a.n, "seconds": round(time.time() - started, 1), "calls": summary(results)}
    for call, s in report["calls"].items():
        print(f"{call:9s} n={s['count']:<5d} avg {s['average']:.2f}s  p50 {s['median']:.2f}s  p95 {s['p95']:.2f}s  "
              f"max {s['max']:.2f}s  {s['outcomes']}")
    print(f"{a.n} requests in {report['seconds']} s with {a.c} clients")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
    return report


if __name__ == "__main__":
    main()
