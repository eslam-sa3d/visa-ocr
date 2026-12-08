# Face comparison

`POST /v1/faces/compare` answers whether the personal photo shows the person on the passport's data page (compliance
review 4.1 to 4.3). It is built and tested, and it is **off** until the programme has settled the four points below.

## How it works

| Step | What happens | Code |
|---|---|---|
| 1 | The passport page is decoded at up to 1600 pixels on the long side (`FACE_DOCUMENT_SIDE`) and the largest face on it is taken as the portrait. A smaller second portrait (ghost image) is not taken. | `app/face_match.py` |
| 2 | The personal photo must show one face; a second face at least a third as large stops the comparison. | `app/face_match.py` |
| 3 | Each face is found with five points (eyes, nose tip, mouth corners) by YuNet, aligned on them, and turned into 128 numbers by SFace. | `app/face_models.py` |
| 4 | The similarity is the cosine of the two sets of numbers, from -1 to 1. At or above `FACE_MATCH_ACCEPT` the decision is `match`, below `FACE_MATCH_REJECT` it is `no_match`, between them `review`. When no comparison was possible the decision is `review` and `reasons` says why (`no_face_on_document`, `no_face_in_photo`, `several_faces_in_photo`, `image_unreadable`). | `app/face_match.py` |

Nothing is stored: the images and the numbers live only for the call. The security log records the decision and the
reasons, not the similarity. On the development machine one detection took about 50 ms and one feature about 20 ms on
one core; the full call is timed by the benchmark and the load test.

## The models

| File | From | Licence of the code and weights | SHA-256 (pinned in `app/face_models.py`) |
|---|---|---|---|
| `face_detection_yunet_2023mar.onnx` | OpenCV model zoo, `models/face_detection_yunet` | MIT | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| `face_recognition_sface_2021dec.onnx` | OpenCV model zoo, `models/face_recognition_sface` | Apache 2.0 | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` |

The build host fetches them with `python tools/fetch_models.py --face` (the release build does this); a file whose
SHA-256 differs is deleted at once, and the service refuses to load one at run time. They run in OpenCV's own DNN module:
no extra package, nothing fetched at run time. The landmark model is also used by the personal-photo check.

## Before switching it on

1. **Personal data (PDPL).** Face images and face features are sensitive personal data. The programme decides consent,
   retention (the service keeps nothing; the portal's own storage is the question) and who may call the endpoint.
2. **Licences.** The code and weights are under MIT and Apache 2.0. The data the weights were trained on carries its own
   terms (YuNet: WIDER FACE; SFace: public face-recognition sets). Legal or procurement confirms they allow this use, or
   the programme chooses a model trained on licensed data; the endpoint and the benchmark work with any model that gives
   a feature vector.
3. **Thresholds.** The defaults (0.363, the publisher's figure, and 0.25) are not measured for this programme. Run the
   benchmark below and set `FACE_MATCH_ACCEPT` and `FACE_MATCH_REJECT`. Until both are set, production answers every
   comparison `review` with `decisionHeld: true` (the score is still given): a person decides.
4. **Switch.** The code's default is on, but the shipped production settings (`deploy/openshift/visa-ocr.yaml`,
   `deploy/production/visa-ocr.env`) set `FACE_COMPARE=0`, so it stays off until points 1 to 3 are settled. Remove that
   line to switch it on. While it is on, `/readyz` fails if either model is missing or not the pinned file.
   An admin key can also turn it on or off at run time, with no restart:

       curl -X PUT https://<host>/v1/settings/face-compare -H "X-API-Key: <admin key>" \
            -H "Content-Type: application/json" -d '{"enabled": true}'

   `GET /v1/settings/face-compare` shows the current state, whether it was set through the API or by `FACE_COMPARE`,
   and who changed it last. The value is kept in the job store: with PostgreSQL every pod follows it within
   `SETTINGS_CACHE_SECONDS` (5) and it survives restarts; with no database it lasts until the service restarts. Every
   change is written to the audit log (`setting_changed`). Only `admin` keys may read or change it.

## Measuring it: FMR, FNMR and the method (4.4 to 4.6)

```
python tools/face_benchmark.py --pairs pairs.csv --target-fmr 0.001 --target-fnmr 0.05 \
    --out face-benchmark.json --report FACE_MATCH_BENCHMARK.md
```

`pairs.csv` lists `document,photo,same`. The labelled set comes from the programme, with consent, and stays on the
machine that holds it. The method follows ISO/IEC 19795-1:

- each pair is compared once with the service's own code;
- a pair where no face is found is a failure to acquire, counted apart and left out of the two rates;
- FMR(t) is the share of different-person pairs scoring at or above t, FNMR(t) the share of same-person pairs below t,
  each with a 95% Wilson interval;
- the match threshold is the lowest t whose FMR is at most the target, the no-match threshold the highest t whose FNMR is
  at most its target; scores between them go to a person;
- with no false match in n different-person pairs the upper bound of the FMR is about 3/n, so a claim of 0.1% needs at
  least 3,000 such pairs.

The report gives the rates at every 0.05 of threshold, the suggested thresholds, the equal error rate, and the average
and 95th percentile time per comparison (5.6). It holds counts and rates only.
