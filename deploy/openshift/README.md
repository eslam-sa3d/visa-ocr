# visa-ocr on Red Hat OpenShift

`visa-ocr.yaml` deploys the service under the `restricted-v2` security context constraint, with no exception:

- **API pods** (`visa-ocr-api`, 3 to 10, HPA on CPU): take uploads, check them, put them on the PostgreSQL queue, answer
  job reads. `WORKER_THREADS=0` and `WARM_UP=0`: no reader process, no model in memory (512 MiB request).
- **Worker pods** (`visa-ocr-worker`, scaled by KEDA on the queue): `python -m app.worker`, two readers on two cores,
  Guaranteed QoS (2 CPU, 3 GiB). Probes and metrics on port 8081.
- **PostgreSQL** (not in this file): the queue and the short-lived encrypted results. Primary and standby, run by the
  database team. Connection with `sslmode=verify-full`.

The image runs as whatever user id OpenShift gives it (group 0 owns and can write `/data`), listens on 8443, has a
read-only root file system and drops every capability. The models are inside the image and signed; pods never switch
models (`MODEL_HOT_SWAP=0`): a new model is a new image and a rolling update.

## Before applying

1. **Image.** Build with `tools/build_release.sh <commit>` (it signs the models and proves the image, including a run as
   an arbitrary user id), push the image to the internal registry, and put its digest in both Deployments
   (`REPLACE_WITH_DIGEST`). Use an approved base image pinned by digest (`BASE_IMAGE_NAME=<registry>/<ubi9-python-312>`).
2. **PaddleOCR models.** Fetched on the build host (`tools/fetch_models.py`) from public hosts. Mirror them to an approved
   internal store and fetch from there; `models/manifest.json` records each model's SHA-256 and the build signs it.
3. **Secrets** (namespace `visa-ocr`):

   ```bash
   python3 deploy/production/make_keys.py ./secrets          # prints the API keys once; writes keys.json and data.key
   oc create secret generic visa-ocr-keys --from-file=keys.json=./secrets/keys.json
   oc create secret generic visa-ocr-data-key --from-file=data.key=./secrets/data.key
   printf '%s' 'postgresql://visaocr:<password>@<db-host>:5432/visaocr?sslmode=verify-full&sslrootcert=/etc/visa-ocr/db/ca.crt' > url
   # KEDA counts waiting jobs with its own read-only role: GRANT SELECT (status) ON jobs TO visaocr_keda;
   printf '%s' 'postgresql://visaocr_keda:<password>@<db-host>:5432/visaocr?sslmode=verify-full' > keda-url
   oc create secret generic visa-ocr-db --from-file=database-url=url --from-file=ca.crt=<database CA file> \
     --from-file=keda-url=keda-url
   openssl rand -hex 32 > token; oc create secret generic visa-ocr-metrics --from-file=token=token
   rm -rf ./secrets url keda-url token
   ```

   The serving certificate (`visa-ocr-tls`) is made by OpenShift from the Service annotation.
4. **Every line marked `DECIDE`** in `visa-ocr.yaml`: host name, queue size, per-key share, deadline, worker floor and
   ceiling, node pool, database address range.
5. **Gateway.** Put the API gateway (with Red Hat SSO / OIDC, per-client quotas and spike arrest) in front of the Route, or
   let only the portal backend call it. `RATE_LIMIT_PER_MIN` in the pods is a second line only.

## Apply and check

```bash
oc apply -n visa-ocr -f deploy/openshift/visa-ocr.yaml
oc -n visa-ocr rollout status deploy/visa-ocr-api deploy/visa-ocr-worker
oc -n visa-ocr logs deploy/visa-ocr-api | grep service_started        # production=true, encrypted=true
```

A pod that refuses to start prints exactly which setting is unsafe (`PRODUCTION=1` start-up check). Security events go
to stdout (`AUDIT_LOG_FILE=-`), so cluster logging carries them to the SIEM. The Route serves `/v1` only: `/healthz`,
`/readyz` and `/metrics` are reached by the kubelet and the cluster's monitoring, never from outside.

## Not validated here

This file parses and its security settings are checked by `tests/test_openshift_review.py`, but it has not been applied
to a cluster. Validate it against the cluster version and the entity's policies (network-policy labels, monitoring stack,
KEDA availability) during the POC.
