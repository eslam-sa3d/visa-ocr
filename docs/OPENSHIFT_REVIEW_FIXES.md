# Fixes for the CPU-only OpenShift solution verification (29 Nov 2026, commit 8ac3ec4)

Each finding of the report, what changed, and the test that proves it. Tests are in `tests/test_openshift_review.py`
unless named otherwise. Items that need the platform, security or business owners are listed at the end; code cannot
close them.

## Corrections to the report

| Report | Fact |
|---|---|
| "Image never built or tested" (OpenShift #11) | Built and proven at dc61aba and a5bb10d with `tools/build_release.sh` (offline proof and production proof). The Dockerfile's first line still said otherwise; it is corrected and the builds are listed in `GO_LIVE_RECORD.md`. |
| `JOB_MAX_SECONDS` is 90 s | The default is 600 s. The OpenShift worker settings now set 120 s with a 150 s grace period. |
| 211 cores at 10× peak, 10 CPU-s | 212 (12.7 × 10 ÷ 0.6 = 211.7). |

## OpenShift compatibility

| # | Finding | Fix | Proof |
|---|---|---|---|
| O1 | Fails under an arbitrary user id | Image user 1001 in group 0; `/data` owned by group 0 and group-writable; no `VOLUME` | `test_o1_o2_...`; production proof runs as uid 1000770000, gid 0 |
| O2 | Port 443 needs a capability | Listens on 8443; Docker maps host 443 to it | `test_o1_o2_...`, production proof |
| O3 | SQLite per pod | Production refuses jobs on one host unless `SINGLE_HOST=1`; OpenShift manifests use PostgreSQL (`DATABASE_URL_FILE`) | `test_production_refuses_...` |
| O4 | API pods load models | With the PostgreSQL queue and `WORKER_THREADS=0` no reader is started | `test_o3_api_only_pods_start_no_reader` |
| O5 | TLS in the pod | Serving-certificate Secret and a reencrypt Route in `deploy/openshift/visa-ocr.yaml` | `test_o_openshift_manifests_...` |
| O6 | Audit log to a host folder | `AUDIT_LOG_FILE=-` writes events to stdout | `test_o6_audit_events_to_stdout` |
| O7 | No metrics | `/metrics` (Prometheus text, no document data in labels, bearer token) on the API and the worker; PodMonitor in the manifests | `test_o7_a8_metrics_...` |
| O8 | Worker has no health endpoint | Worker serves `/healthz`, `/readyz`, `/metrics` on 8081 | `test_o8_worker_has_health_...` |
| O9 | Base image not pinned | The build refuses a base image that is not pinned by digest; any approved base can be passed | `test_o1_o2_...` |
| O10 | Docker HEALTHCHECK ignored | Startup, readiness and liveness probes for both Deployments | `test_o_openshift_manifests_...` |
| §10 | Grace period shorter than the job limit | Worker `JOB_MAX_SECONDS=120`, `terminationGracePeriodSeconds: 150`; on SIGTERM the worker takes no new job and finishes the one in hand | `test_o_openshift_manifests_...` |

## Security

| # | Finding | Fix | Proof |
|---|---|---|---|
| S1 | Static API keys only | **Decision for the security team** (below). The service supports both: API keys behind the portal backend, or a gateway with OIDC in front and mTLS to the service (`TLS_CLIENT_CA`: only clients with a certificate from that CA connect) | `test_run3_26_s1_...` |
| S2 | No fairness between callers | Per-key share of the queue (`MAX_PENDING_PER_KEY`, `max_pending` per key; half the queue by default with several uploading keys), counted in the same locked transaction as the global cap, in all three stores; `429 key_busy` | `test_s2_...`, `tests/test_pgstore.py` |
| S3 | Rate limit off in production | `RATE_LIMIT_PER_MIN=600` in the production settings as a second line; the gateway quota is the first | `deploy/production/visa-ocr.env` |
| S4 | Reviewers read every tenant (job reads removed in 2.0.0) | Each key has a `tenant`; reviewer and admin keys open only their `tenants` (`["*"]` for all); refusals are recorded. The tenant is sealed with each stored value like the owner, so a job moved to another tenant in the database no longer opens (default-tenant rows keep their earlier seal) | `test_s4_...`, `tests/test_pgstore.py` |
| S5 | Two-person rule not tied to identities (corrections call removed in 2.0.0; applies to data saved before) | The reviewer is the key that sent the correction (its name), not a typed field; with `APPROVER_KEYS_FILE`, an approval needs the approver's Ed25519 signature over exactly what was approved, and an edited approval stops counting | `test_s5_...` |
| S6 | Optional shared-key model signing | Ed25519 signatures on the manifest and on the Tesseract checksums; servers hold only the public key; production requires a verification key; the release build signs the models inside the image (`deploy/release/Containerfile.sign`) | `test_s6_...` |
| S7 | Models hot-swapped from a shared folder | Off in production (`MODEL_HOT_SWAP`); a new model is a new image | `test_s7_...` |
| S8 | No HSTS | `Strict-Transport-Security` on every answer; also on the Route | `test_s8_...`, production proof |
| S9 | 422 echoes input; role checked after parsing | 422 answers carry location and type only; a key's role is checked before its body is read | `test_s9_...`, production proof |
| S10 | Scan file in /tmp, mode 0644 | clamd stream (`UPLOAD_SCAN_SOCKET`, no file), or a private folder and mode 0640 | `test_s10_...` |
| S11 | One key for two ciphers | AES-256-GCM key derived with HKDF; production requires `DATA_CIPHER=aes256gcm`; older data still opens; yearly rotation documented | `test_s11_...`, `tests/test_nca_controls.py` |
| S12 | Database URL in the environment, `sslmode=require` | `DATABASE_URL_FILE`; production requires `sslmode=verify-full` | `test_production_refuses_...` |
| S13 | Old RapidOCR; PDFium | Adapter now runs RapidOCR 1.2, 1.4 and 3.x. Trial on the generated set: 1.4.4 worse (87.5%, slower), 3.10 equal to 1.2.3 (90.0%, 3.2 s). 3.10 is taken after the real-photo comparison on the Mac (`docs/PERFORMANCE_TRIALS.md`); monthly rebuild; `pip-audit` in CI | `test_s13_...` |
| S14 | Health routes without a key | Kept (probes need them); the Route serves `/v1` only | `test_o_openshift_manifests_...` |

## Architecture and code quality

| # | Finding | Fix | Proof |
|---|---|---|---|
| A1 | Accept logic in very complex functions | `app/acceptance.py`: an explicit rule table has the last word on accepting without review, with property-based tests. The three accept-decision functions are split into named steps with no change of behaviour: `pipeline._run` 102 → at most 19 per step, `EnsembleEngine._decide` 64 → 6 (rules at most 25), `review.apply_mrz_policy` 47 → 19. 110 of 111 scenario results identical before and after (the other differs only in timing-dependent reader diagnostics) | `tests/test_acceptance.py`; accuracy gate unchanged |
| A2 | Built for one trusted caller | Tenant on every job and per-key queue share (S2, S4) | as S2, S4 |
| A3 | No idempotency; polling only | `Idempotency-Key` header (digest bound to the key, stored with the job); long poll `?wait=`. Since 2.0.0 the upload answers with the result itself: no polling, a retry gets the stored answer | `test_a3_...`, production proof |
| A4 | `main.py` builds stores and pools at import | API pods no longer start readers (O4). The app-factory refactor is left for after the cluster tests (below) | |
| A5 | Settings without a schema | Production refuses any setting that cannot be read as its type (`config.validate`) | `test_a5_...` |
| A6 | Three reader stacks per document | `tools/reader_contribution.py` measures what the second reader decides on a real-photo run | |
| A7 | Models in a shared folder | as S6, S7 | |
| A8 | No metrics | as O7 | |
| A9 | CI lacks gates | CI: mypy on the security modules, Bandit (medium and high stop the build), pip-audit, coverage at least 85%, lite image built and scanned (Trivy), SBOM | `.github/workflows/ci.yml` |
| A10 | Retraining expects a GPU | `USE_GPU` defaults to false | `training/finetune.sh` |
| CPU | RapidOCR's ONNX Runtime has no thread cap | Each session gets the reader's share of the cores (`RAPIDOCR_THREADS`) | `test_cpu_rapidocr_threads_...` |
| CPU | oneDNN off | Trial switch `PADDLE_MKLDNN=1`; procedure in `docs/PERFORMANCE_TRIALS.md` | `test_cpu_onednn_...` |

## Left for others, or for later on purpose

| Item | Owner | Why |
|---|---|---|
| S1: who may call the API (portal backend only, or gateway with Red Hat SSO and mTLS) | Security team, programme | A decision; the code supports both |
| Gateway quotas and spike arrest, WAF | Platform team | Outside the service |
| Internal registry build, approved base image, model mirror, PostgreSQL primary and standby, KEDA, monitoring | Platform team | Cluster services |
| Response-time target (p95) and approved peak | Programme | Decides whether the latency trials are needed |
| Cluster tests: several pods, KEDA, 10× and 20×, spikes, 12–24 h soak, pod and node loss, database failover, rolling deploy | Platform team with the developer | Needs the cluster |
| Paddle path with real photos on the target CPU; `OCR_DEADLINE_SECONDS` | Developer on the target hardware | Needs the hardware |
| App factory (A4); splitting the card parsers (`permits._by_layout` 82) and RapidOCR's page stage (50) | Developer, later | No security or decision effect: API pods already start no readers, and these functions read documents rather than decide acceptance |
| RapidOCR 3.10 on real photos | Engineering, on the development Mac | Generated documents do not show the real error rate (`docs/PERFORMANCE_TRIALS.md`) |
| Second-reader contribution (A6) | Engineering, on the development Mac | `tools/reader_contribution.py` on the next real-photo run's `results.jsonl` |
| Accuracy sign-off from the pilot; independent code review and penetration test | Business owner, outside party | Independence |

## Verification, 29 Nov 2026

Every item marked fixed was checked twice: by its own tests (548 pass, PostgreSQL 16 attached) and by probes against a
running service, started in production mode through `docker-entrypoint.sh` as user 1000770000 in group 0, with keys and
tenants from a file, AES-256-GCM, a signed manifest, metrics, a stream malware scanner and the audit log on stdout. 51 live
probes pass, and an API-only pod and a stand-alone worker were run against PostgreSQL. The probes found three gaps, fixed in the same change:

| Gap found | Fix |
|---|---|
| With `sslmode=require` the service connected to the database, password included, before refusing to start | The settings that need no connection are checked before anything connects |
| A slow upload was cut off at `BODY_READ_SECONDS` but answered 400 (the form parser's answer), not 408 | 408 `body_too_slow` also through the form parser |
| `--key VALUE` was still taken as a short form of `--key-file` by the tools that have only that key option | Short forms of options are off in those tools |

Also changed: a stored row that does not open (owner or tenant changed in the database) is answered 404 like an unknown job,
with the security event `stored_data_refused`, instead of an internal error.

CI on GitHub: it had failed on every commit since 22 Nov (unused imports in the tests, then the accuracy gate timing out on
the runner). The cause of the time-outs was Tesseract starting a thread per visible core on every call; with one thread per
call (`OMP_THREAD_LIMIT=1`, the same oversubscription the report found for RapidOCR) the test job takes 4.5 minutes instead
of 13. The image scan found one fixable HIGH (libzstd1 in the base system); the image now installs the base system's
security updates at build time. Since commit 3592225 every gate passes on GitHub (run 46264287874): lint, types, Bandit,
pip-audit, tests with PostgreSQL, coverage, the accuracy gate, the lite image built from a pinned base, Trivy, SBOM.

Not run here: the full image's production proof (`tools/build_release.sh`, on the build Mac) and the OpenShift manifests on
a cluster.
