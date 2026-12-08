#!/bin/sh
# Proves the built image starts and reads a document with NO network at all (in test mode; tools/production_smoke.sh proves
# the production set-up). Run it on the build host after `docker build`.
#   tools/offline_smoke.sh visa-ocr:latest path/to/a_passport.jpg
# The container gets no network interface (--network none), so any download, licence check or telemetry call fails here
# instead of on the air-gapped server. The request is made from inside the container for the same reason.
set -eu
IMAGE="${1:?image name}"; SAMPLE="${2:?a JPEG or PNG of a document}"
NAME="visa-ocr-offline-smoke-$$"
# On any failure the container's own output is printed first: it says why the service stopped.
trap 'code=$?; if [ $code -ne 0 ]; then echo "--- container output ---"; docker logs "$NAME" 2>&1 | tail -40; echo "--- container state: $(docker inspect -f "{{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}" "$NAME" 2>/dev/null) ---"; fi; docker rm -f "$NAME" >/dev/null 2>&1 || true; exit $code' EXIT
# RESPONSE_DEADLINE_SECONDS=85: this proof shows the image works, not how fast; on a build Mac the amd64 image runs under
# emulation several times slower than on a server, and the shipped 20 s answer limit would make the result depend on timing.
docker run -d --name "$NAME" --network none -e PRODUCTION=0 -e ALLOW_ANONYMOUS=1 -e READER_PROCESSES=1 -e RESPONSE_DEADLINE_SECONDS=85 -v "$(cd "$(dirname "$SAMPLE")" && pwd)/$(basename "$SAMPLE"):/tmp/sample:ro" "$IMAGE" >/dev/null
# -i passes the script below to Python inside the container; without it Python gets no input, does nothing and exits 0.
OUT="$(docker exec -i "$NAME" python - <<'PY'
import json, ssl, time, urllib.request, uuid
ctx = ssl._create_unverified_context()
base = "https://127.0.0.1:8443"
for _ in range(240):
    try:
        urllib.request.urlopen(base + "/readyz", context=ctx, timeout=3); break
    except Exception:
        time.sleep(1)
else:
    raise SystemExit("FAIL: the service did not become ready with the network disabled")
data = open("/tmp/sample", "rb").read()
b = uuid.uuid4().hex
body = (f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"s.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
req = urllib.request.Request(base + "/v1/documents/extract", data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
j = json.load(urllib.request.urlopen(req, context=ctx, timeout=130))    # the upload answers with the result
assert "jobId" not in j, "the upload answered with a job id"
t = (j.get("result") or {}).get("timings") or {}
slow = sorted(((v, k) for k, v in t.items() if isinstance(v, (int, float)) and k != "total" and v >= 0.5), reverse=True)[:8]
print("status:", j["status"], "| engine:", (j.get("result") or {}).get("engine"), "| error:", (j.get("error") or {}).get("code"),
      "| seconds:", t.get("total"), "|", ", ".join(f"{k} {v:.1f}" for v, k in slow))
raise SystemExit(0 if j["status"] == "done" else "FAIL: the document was not read offline")
PY
)" || { echo "$OUT"; exit 1; }
echo "$OUT"
# A pass needs the proof line from inside the container, not just a clean exit.
echo "$OUT" | grep -q "^status: done" || { echo "FAIL: no finished read was reported from inside the container" >&2; exit 1; }
echo "PASS: started and read a document with the network disabled"
