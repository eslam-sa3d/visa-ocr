# Versioning

## Product version

TrueZone uses semantic versions, `MAJOR.MINOR.PATCH`, kept in the `VERSION` file at the root of the repository.

| Part | Raise it when | Example |
|---|---|---|
| MAJOR | A change breaks callers: an endpoint, field or code is removed or changes meaning; the API path moves to `/v2` | 2.0.0 |
| MINOR | New behaviour or features that callers can use without breaking: new endpoint, field, flag, setting; a changed default with a setting to keep the old one | 1.1.0 |
| PATCH | Fixes only: no new behaviour, no change to the API | 1.1.1 |

A model change (a retrained reader) is at least a PATCH; a model that changes accuracy noticeably is a MINOR.

## API version

The API path carries the API's own major version: `/v1`. It changes only with a breaking API change, together with a new
product MAJOR version. Within `/v1`, fields and codes are only added, never removed or renamed.

## What carries the version

| Where | Shows |
|---|---|
| `VERSION` | The product version |
| `CHANGELOG.md` | What changed in each version, with its release build and date |
| Git tag `v<version>` | The commit the release was built from (set after the release proofs pass) |
| Image tag | `visa-ocr:<version>-<commit>`, for example `visa-ocr:1.1.0-<commit>` |
| Release folder | `release/BUILD_INFO.txt` (version, build, image id, proofs) |
| Handover package | `TrueZone-<version>-<commit>-handover.zip` |
| Running service | `GET /` and `GET /openapi.json` (`info.version`); the `service_started` audit event |
| Documents | Each PDF's cover: document version and the TrueZone version it describes |

## Releasing a version

1. Raise `VERSION` and move the changes from "unreleased" to the new version in `CHANGELOG.md`; commit.
2. On the build Mac: `sh tools/make_handover.sh <commit>`. It builds, proves and packages the release.
3. When both proofs pass: tag the commit and push the tag
   `git tag -a v<version> <commit> -m "TrueZone <version>" && git push origin v<version>`.
4. Record the build in `docs/GO_LIVE_RECORD.md` and the compliance report; send the package and, by a separate route, the
   checksums and the image id.

A build whose proofs fail is not a release: fix, commit, build again. The version stays the same until a build passes.

## Exception for 2.0.0

2.0.0 removed the job id, `GET /v1/jobs/{id}` and the corrections call: a breaking change, so the product MAJOR version
went to 2. The API path stayed `/v1` because no portal had been integrated with 1.x when the change was made, so no
caller depended on the removed calls. From 2.0.0 on, the rule above applies without exception: the next breaking API
change moves the path to `/v2`.

