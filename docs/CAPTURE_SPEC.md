# Document capture in the portal: what the upload screen must check

For the portal team. TrueZone reads what it is sent; most passports it cannot accept without a person are photos that are
blurred, too small, reflecting light or cut off. On 230 real passports, 213 MRZs passed every check digit, but only 68 were
accepted without review. A capture screen that refuses a poor photo before it is sent, while the applicant still holds the
passport, is the largest single step towards 99%.

Everything here runs on the applicant's device. No image goes to any service other than TrueZone.

## 1. Framing

- Show a frame in the shape of a passport data page (125 x 88 mm, so 1.42 : 1) with a band marked along its bottom edge
  for the MRZ (the two lines of `<<<`). Text: "Place the photo page inside the frame, with the two lines at the bottom
  inside the band." / "ضع صفحة البيانات داخل الإطار، والسطرين في أسفلها داخل الشريط."
- The page must fill at least 80% of the frame's width.
- Use the rear camera, at the highest resolution the browser allows (ask for 1920 x 1080 or more; on phones 3840 x 2160
  when offered).

## 2. Checks on the live picture (5 to 10 times a second)

Measured on a copy of the frame reduced to 1000 pixels on its long side (the same way TrueZone measures it, so the numbers
agree).

| Check | How | Pass | TrueZone refuses below |
| --- | --- | --- | --- |
| Size | width of the page in the full-size picture | 1,300 px or more (MRZ letters about 25 px high) | 400 px long side |
| Sharpness | variance of the Laplacian of the grey picture, on the MRZ band | 60 or more | 15 |
| Brightness | mean grey level | 70 to 235 | under 40 or over 245 |
| Contrast | standard deviation of the grey levels | 25 or more | 12 |
| Glare | share of the MRZ band and the details area in solid white patches (grey 250 or more, each patch at least 0.4% of the picture) | under 1% | not refused: the reading shows it |
| Straight | angle of the MRZ band | within 10 degrees of level | (read, but less well) |
| Steady | change between consecutive frames | small for 0.5 s | |

Tell the applicant what to change, one thing at a time: "Hold still", "Move closer", "Tilt the passport slightly to
remove the reflection", "More light, please". Use the Arabic and English texts TrueZone already returns for the same
reasons (`retake.messages.en`, `retake.messages.ar`), so the two never disagree.

## 3. Capture automatically

When every check passes for half a second, take the picture without a button press, with a short sound or vibration.
Keep a manual button for devices where the checks cannot run.

## 4. Read the MRZ on the device (recommended)

A native app can read the MRZ on the device before sending: Apple Vision (`VNRecognizeTextRequest`) on iOS, ML Kit Text
Recognition on Android, both on-device and offline. When the two MRZ lines are found, check their check digits (ICAO
9303: weights 7, 3, 1). If one fails, ask for another picture at once. In a web page this is optional (an on-device OCR
library adds several megabytes); the checks in section 2 are the minimum.

The device's reading is never used as the result. TrueZone reads the photo itself; the device's reading only decides
whether the photo is worth sending.

## 5. Sending

- JPEG (or PNG, WebP), quality 90 or more; do not shrink below 1,600 px on the long side; 10 MB at most (`MAX_UPLOAD_BYTES`).
- Upright: apply the EXIF orientation, or send it unchanged (TrueZone applies it).
- One data page per upload (`POST /v1/passports/extract`). A scan: PDF or image at 300 dpi.
- Send what the applicant typed on the form, so TrueZone can confirm what no check digit covers: `expected_surname`,
  `expected_given_names`, `expected_nationality`, `expected_document_number`, `expected_birth_date`,
  `expected_expiry_date`, `expected_sex` and, for passports with Arabic print, `expected_name_arabic`. On 230 real
  passports, the form's names, nationality, number and sex would have let 174 of the 213 with every check digit passing
  through without a person, against 68 without the form (71 of the 174 are expired test passports: read correctly,
  refused by policy).

## 6. Answers to act on

| Answer | Do |
| --- | --- |
| HTTP 415 `bad_type` or `type_mismatch` | Show `detail.messages.ar` or `.en` ("the file type is not accepted"); let the applicant choose a photo or PDF |
| HTTP 422 `image_unclear` | Show `detail.retake.messages.ar` or `.en`, reopen the camera |
| 200 with `result.retake` | Show `result.retake.messages.ar` or `.en`, reopen the camera |
| 200, `needsReview: true`, no `retake` | Nothing for the applicant: the application goes to a reviewer |
| 200, `needsReview: false` | Accepted |
| 504 `timed_out` | Send the same picture again once |

## 7. What to measure in the portal

Per day: pictures taken, pictures refused on the device and why, uploads, `retake` answers, accepted without review. The
share of `retake` answers should fall below 5% once this screen is live; if it does not, the thresholds above are too
loose for the devices in use.

## 8. Acceptance tests for the screen

1. A sharp, well-lit data page filling the frame is captured automatically within 2 seconds.
2. A blurred picture (camera moving) is not captured; "Hold still" is shown.
3. A page at arm's length (page under 1,300 px wide) is not captured; "Move closer" is shown.
4. A strong reflection across the MRZ is not captured; the tilt message is shown.
5. A dark room: "More light" is shown.
6. On a phone with an on-device reader, a picture whose MRZ check digit fails is retaken before upload.
7. The messages appear in Arabic when the portal is in Arabic.
