# Go-live record for release 1.0.0

This is `docs/RELEASE_CHECKLIST.md` filled in for the go-live candidate. "Done" means it was run and passed on the date
shown, with where to find the proof. "Open" names who has to do it. The image is fit for go-live only when every Open line
is closed or has a written exception from the system owner.

Image tag: `visa-ocr:1.0.0-<commit>`. The image starts in production mode by default.
The build does not finish unless both proofs pass, so a release folder that exists has passed them.

## Done by the build (2026-11-24)

| Check | Result | Proof |
|---|---|---|
| Automated tests | 415 pass, 9 skipped (the 9 need PostgreSQL) | `pytest` |
| Static check | clean | `python -m pyflakes app training tools tests deploy` |
| System test, production reader, training on | 34 of 34 | `tools/system_test.py --training` |
| System test, production set-up (`PRODUCTION=1`, key file, AES-256-GCM, TLS, audit log) | 33 of 33, 1 skipped (training is off) | `tools/system_test.py --insecure` against the entrypoint |
| Known vulnerabilities in the 90 locked packages | none | `tools/dependency_audit.py --check`, `docs/sbom.json` |
| Packages installed by hash | yes, `LOCKED=1` is the build default | `Dockerfile` |
| Offline start and read, test mode | PASS at build | `BUILD_INFO.txt` (`tools/offline_smoke.sh`) |
| Production set-up in the real image, offline: keys with roles from a file, a request with no key refused, the portal key barred from listing models, a blank photo turned back with a retake message, stored result encrypted, audit log written, read-only image | PASS at build | `BUILD_INFO.txt` (`tools/production_smoke.sh`) |
| Base image pinned by digest | recorded at build | `BUILD_INFO.txt` |
| Real images, production reader | 432 images on a laptop, 25 Nov, build a5bb10d (after the security fixes): 258 of 286 passports and visas pass every check digit, 75 accepted without review (79 on 24 Nov before the fixes: 5 readings whose names only the readers' agreement had confirmed now go to review, 1 now accepted; no status or check-digit result changed; with the form names sent, as the portal will, names can still be confirmed); 64 of 75 residence-card fronts and 67 of 71 Gulf cards read from printed text (all sent to review); 25 not read and turned back with a retake message (16 no MRZ found or cut off, 8 unclear, 1 unreadable file). Median 6.3 s a document, 95% within 19.3 s. The values read have not yet been confirmed by a person (item 3 below) | `tools/read_folder.py`, `tools/accuracy_real.py` |
| Readers sized to the container | One reader process per core the container is given, each counted at 1.6 GB (measured peak) plus 0.6 GB for the service; no fixed limit in the image. 2 CPU / 4 GB runs 2 readers, 4 CPU / 8 GB runs 4 (8 Dec 2026, 2.1.1: 4 clients, 24 of 24 within 20 s, CPU about 400%) | `tests/test_readers.py`, `docs/SERVER_SIZING.md` |
| Load, generated documents, 2-core test machine | About 17 documents a minute for each core; uploads beyond capacity wait, then are turned back with "busy" (HTTP 429), none lost | `tools/capacity_test.py`, `docs/SERVER_SIZING.md` |
| Two instances on one PostgreSQL queue | 32 of 32 uploads read once each | `docs/SERVER_SIZING.md` |
| Unclear photo refused at upload | HTTP 422 `image_unclear` with the retake message, in under 2 seconds | `tests/test_image_clarity.py`, `tools/production_smoke.sh` |
| Passport-only endpoint, card-only endpoint and personal-photo check | `POST /v1/passports/extract`, `POST /v1/cards/extract`, `POST /v1/photos/check` | `tests/test_photo_and_passport.py`, `docs/API_EXAMPLES.md` |

Document types read: passports, visas and ID cards from the MRZ side; Saudi, UAE, Kuwait, Qatar, Bahrain and Oman cards
and the front of European, UK and US residence cards from printed text (always reviewed; built against about 85 sample
images, values not yet checked by a person). The personal-photo check has been tried on very few photos and its limits
(`PHOTO_*`) are not yet set to a MOFA photo standard.

Found and fixed while preparing this record:
- The container refused to start when keys came only from `API_KEYS_FILE` (the production set-up).
- An upload of two images was turned back when one of them was blank.
- PaddleOCR did not report where the MRZ lines are, which the correction panel needed (the panel was removed in 2.0.0).

## Release builds

Each line is a `tools/build_release.sh` run that passed both proofs. The checksum and image id were sent to the server team
by a separate route (`~/visa-ocr-release-records.txt` on the build host).

| Build | Image id | SHA-256 of `SHA256SUMS.txt` | Proofs |
|---|---|---|---|
| dc61aba | `sha256:a47bb445…` (full value in the build host's record) | `5a2fe387…` | offline PASS, production PASS |
| a5bb10d | `sha256:4b23341dd2b5f3d9c55195b0039096b42c49ce807feeb7add65b71819043761b` | `59846edb2a5e1de91d9290524e0acd31d865fc1fe4d3b227ad8bdedfbd3c493e` | offline PASS, production PASS (with a PDF upload) |
| 2bd3b93 | `sha256:8a669a2270ef7810a09ed4898470031bd59e9b462ca21613af28faa8e0335c8b` | `cb23f96d792bee3164abd2a8f5ea10cc111cf2dc5db2f6ecbb470f05d13c52fb` | offline PASS, production PASS (2 Dec 2026, linux/amd64 built on the Apple-silicon build Mac; PDF upload, photo check, retake message, encrypted storage, audit, uid 1000770000, HSTS, Idempotency-Key, signed models). New release signing key; public key `rECgT7RywAS9zwrO5kPmCYKbsh1KhE+VjdR3q1RzDls=`, SHA-256 of `release-signing.pub` `4d1bb005a1038cff6e6cf361a7e93d9f5dc49af06a72a6e7b1e04c5175b64514` |
| d6744b7 | `sha256:ba43abe137532bbd24c0f58c7fda16c8a4a3e1f12a71b4ade1f997b7cff8c493` | `8b90ab2d88eb5fbe1bcb173d47e6f4654a47d9a1f7dc756148d43f1634a2898f` | offline PASS, production PASS (3 Dec 2026; same signing key as 2bd3b93). Handover package `TrueZone-1.0.0-d6744b7-handover.zip`, SHA-256 `f22761f29f8b73e2ef57e887236043d990f4b65f339590fab10639d7d038daec` |
| 91b283c (2.0.0) | `sha256:b6d31cd97f27486fbbd602112123fe1f3765706b67357745f6be7b43a7f71aaa` | `001eb8d546a07a4b0369046df8553b69ecd6f892045ad6034d53223279b47df1` | offline PASS, production PASS (6 Dec 2026; same signing key; direct answer: True, idempotency, PDF upload, photo check, encrypted storage, uid 1000770000, signed models). Handover package `TrueZone-2.0.0-91b283c-handover.zip` (665 MB), SHA-256 `156df953965622fcdf21f87e735c35aa168c9a5484ec423abdf9086854e2756a` |
| a4e167b (2.1.0) | `sha256:e3ac2315fb49ab3dcbae4e0abe9c2fe2052713643b839bd3056988d832a577a9` | `da44101048160f003a428087d1f4f32f0246ff3f88b533cb8b494bcca9ba8e15` | offline PASS, production PASS (8 Dec 2026; same signing key; readers: 2, passport endpoint, PDF upload, photo check, blank photo turned back with retake message, encrypted storage, audit, uid 1000770000, HSTS, idempotency, signed models, direct answer). Both proofs run with RESPONSE_DEADLINE_SECONDS=85 (emulation on the build Mac: the offline read took 31.6 s); speed on server hardware still to be measured. Handover package `TrueZone-2.1.0-a4e167b-handover.zip` (660 MB), SHA-256 `0c05dd911dfbef1c72640854dbe3c746c51ea1546381fa6416f8484e722d0046` |

From the build after the OpenShift verification, the production proof also runs the image as an arbitrary user id in
group 0 on port 8443, and checks HSTS, validation errors without the sent value, Idempotency-Key, and signed models.

## OpenShift verification (29 Nov 2026)

The report's findings and their fixes are in `docs/OPENSHIFT_REVIEW_FIXES.md`. What code could not close is in the list
below (items 11 to 15).

## Open before go-live

| # | Check | Who | Why it cannot be done by the build |
|---|---|---|---|
| 1 | Tests with PostgreSQL attached (`TEST_DATABASE_URL`) | Server team | Only if PostgreSQL will be used; one container needs none |
| 2 | Time limit and capacity: `tools/suggest_deadline.py` and `tools/capacity_test.py` on the production servers with real photos (`DEPLOYMENT.txt`, step 6); set `OCR_DEADLINE_SECONDS`; size the servers from the measured documents a minute | Server team | Every timing so far is from a laptop or a 2-core test machine; real photos read at about half the speed of generated ones |
| 3 | Accuracy against answers a person confirmed (`review.html`, then `tools/accuracy_real.py --with-form`); fill `docs/ACCEPTANCE_SIGNOFF.md` | Business owner | The answers so far are the service's own readings |
| 4 | Portal shows `retake.message` to the applicant: on the upload call (HTTP 422, `image_unclear`), for failed readings (HTTP 200, status `failed`: `image_unclear`, `mrz_not_found`, `multiple_documents`, `not_a_passport`, `not_a_card`, `card_not_found`), and `result.retake` on a reading (failing check digit, or passport page cut off) | Portal team | Portal change |
| 5 | Organisation certificate mounted; keys made with `deploy/production/make_keys.py` and stored in the key management system; `data.key` on a different volume from the data | Server team | Site secrets |
| 6 | Audit log arriving in the SIEM; a malware scanner chosen (`UPLOAD_SCAN_COMMAND`) or a written exception | Cybersecurity | Site systems |
| 7 | Second-person code review against `docs/SECURE_CODING.md`: date ______ by ______ | Someone other than the author | Independence |
| 8 | Penetration test of the portal including this service: date ______ by ______; findings closed | Outside party | Independence |
| 9 | ~~Data owner approves keeping consented images for training~~ Not needed since 2.0.0: the API keeps no upload for training | n/a | Closed by 2.0.0 |
| 10 | Pilot on real traffic with every result reviewed, then the acceptance numbers signed | Business owner | `docs/GO_LIVE_PLAN.md` |
| 11 | Who may call the API: only the portal backend, or clients through a gateway with Red Hat SSO (OIDC) and mTLS (verification S1) | Security team, programme | A decision |
| 12 | OpenShift POC: internal registry build, approved base image by digest, PaddleOCR models mirrored internally, PostgreSQL primary and standby, KEDA, monitoring, `deploy/openshift/visa-ocr.yaml` validated on the cluster | Platform team | Cluster services |
| 13 | Response-time target (p95) and approved peak; Paddle path benchmarked with real photos on the target CPU; `OCR_DEADLINE_SECONDS` set | Programme, developer on target hardware | Needs the decision and the hardware |
| 14 | Cluster tests: several pods, KEDA, 10× and 20× peak, spikes, 12–24 h soak, pod and node loss, database failover, rolling deploy | Platform team | Needs the cluster |
| 15 | Gateway quotas and spike arrest in front of the Route; `/healthz`, `/readyz`, `/metrics` not reachable from outside | Platform team | Outside the service |

Since 2.0.0 the API keeps no upload for training (no `consent_training`, no corrections call); `/data/training` holds
only what an earlier version saved, deleted after 30 days. No model changes by itself: retraining runs on the training
machine from labelled lines prepared there, and a candidate replaces the model in use only when it beats it on a golden
set that a person has confirmed. Until that golden set exists, candidates are built but never activated.
The portal reads every result from the upload's own answer (HTTP 200), or sends the document again after a 504 `timed_out`.

Approved by (system owner): ____________   Cybersecurity: ____________   Date: ____________
