# Changelog

TrueZone (technical name visa-ocr). Versions follow docs/VERSIONING.md: MAJOR.MINOR.PATCH. Each released version has a git
tag `v<version>` on the commit it was built from, and an image `visa-ocr:<version>-<commit>`. The API path version (`/v1`)
changes only with a breaking API change.

## 1.1.0 (unreleased until its release build passes; built from the commit tagged v1.1.0)

### Changed
- Uploads answer with the result in the same call. `POST /v1/documents/extract`, `/v1/passports/extract` and
  `/v1/cards/extract` wait for their own reading (up to `EXTRACT_WAIT_SECONDS`, 45 s, or `?wait=`) and answer 200 with the
  finished job and its result. Only a reading that takes longer answers 202 `processing`. `?wait=0` keeps the 1.0 behaviour.
- `GET /v1/jobs/{id}` without `?wait=` waits up to `JOB_READ_WAIT_SECONDS` (30 s) for a running job.
- OpenShift Route timeout raised from 60 s to 90 s.
- Test tools (`load_test`, `capacity_test`, `perf_test`, `run_scenarios`, `system_test`) and the test page accept both answers.
- The release proofs (`offline_smoke.sh`, `production_smoke.sh`) accept the direct answer, and the production proof now
  requires it ("direct answer: True"). DEPLOYMENT.txt describes it.

### Added
- `tools/make_handover.sh`: builds the release and the handover package in one step.
- `tools/make_test_pack.py`: fictional example documents and request bodies for the Test Guide.
- Documents: Test Guide, Passport Test Data, API Reference, Swagger page (offline), passport examples and Postman collection.
- Version policy (docs/VERSIONING.md) and this changelog.

### Fixed
- `read_folder.py --review-page` reads the folder first when there is no sheet yet; `--make-labels` says when nothing is
  confirmed. `calibrate_photos.py` stops clearly when there are no photos. The sample generator uses Mac fonts when DejaVu
  is missing.

### Upgrade notes
- Clients that expect 202 from the upload: accept 200 too (the body is the job, as from `GET /v1/jobs/{id}`), or send
  `?wait=0`, or set `EXTRACT_WAIT_SECONDS=0`.

## 1.0.0 (3 December 2026, build d6744b7, tag v1.0.0)

First release handed over. Offline and production proofs passed.
- Reading of ICAO Doc 9303 MRZ documents (TD1, TD2, TD3, MRV-A, MRV-B) and Gulf residence cards; check digits; ICAO 9303
  conformance on every result (`mrz.icao9303`); printed fields outside the MRZ; acceptance rules and review flags.
- Photo checks; face comparison (off by default); Arabic and English messages (approved 2 Dec 2026).
- Asynchronous jobs (upload answers 202, result read with `GET /v1/jobs/{id}?wait=`).
- Offline operation and offline training proven; signed models; encrypted storage; OpenShift manifests.
- Earlier proven builds of 1.0.0: 2bd3b93 (2 Dec 2026), a5bb10d (18 Nov 2026).
