# Offline operation: proof

The service, its tests, its accuracy gate and its model training all run with no network. Each was run on 2 Dec 2026 inside
a network namespace that has only the loopback interface, with every proxy variable removed, so any attempt to reach
another host fails at once:

    unshare -n sh -c 'ip link set lo up; env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy \
                      -u ALL_PROXY -u all_proxy <command>'

| What | Command | Result with no network |
|---|---|---|
| Full test suite | `python -m pytest -q` | 604 passed, 21 skipped (skips need PostgreSQL or optional packages, not the network) |
| Accuracy gate | `python tools/accuracy_gate.py` | 90.0% of generated documents fully correct, 0 silent wrong reads, median 2.8 s |
| Model training | `BASE=... FONT=... training/mrz_tesseract/train.sh <work> 400` | Character error on 300 held-out OCR-B lines: 56.2% for the base model, 1.37% after a short 400-iteration fine-tune |

The training run is a proof that training works offline, not the release model: the shipped `ocrb_int` model was trained
the same way with a longer run and has 0.32% character error on held-out lines. Training needs only two files on the
host, the float base model (`eng.traineddata` from tessdata_best, Apache-2.0) and the OCR-B font; the training lines are
generated (`training/mrz_tesseract/make_lines.py`) and the held-out lines use a different seed, so they are never trained on.

## Why nothing needs the network

- Every model is in the image or the models folder, listed with its SHA-256 in a signed manifest; a missing or changed
  model makes `/readyz` fail instead of being downloaded.
- The face models are pinned by SHA-256 in `app/face_models.py` and fetched once on a connected machine
  (`tools/fetch_models.py --face`), then shipped with the release.
- Python packages are installed into the image at build time; the offline install folder carries the image and its
  checksums (`docs/OFFLINE_INSTALL.md`).
- The service makes no outbound connection at run time; on OpenShift the egress NetworkPolicy allows only DNS and the database.

Repeat the proof after any change to the readers or the training scripts.
