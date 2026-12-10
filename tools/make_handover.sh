#!/bin/sh
# Build a release and the handover package for the server and portal teams, in one step.
#
#   sh tools/make_handover.sh <commit>        for example: sh tools/make_handover.sh 961afdb
#
# Runs tools/build_release.sh (Docker Desktop must be running; it builds, signs and proves the image), then puts the release
# folder, the documents and the test pack (fictional examples only) into ../TrueZone-handover/TrueZone-<version>-<commit>/ and
# zips it next to that folder with its SHA-256. Nothing personal goes in: no test documents of real people, no keys.
set -eu
BUILD="${1:?usage: sh tools/make_handover.sh <commit>}"
cd "$(dirname "$0")/.."
VERSION="$(cat VERSION)"
NAME="TrueZone-$VERSION-$BUILD"
OUT="$(cd .. && pwd)/TrueZone-handover"
PKG="$OUT/$NAME"

# The project's own Python (it has numpy and the other packages); the system python3 only as a last resort
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python

# release/ already holds this build with both proofs passed (for example a run that stopped while packaging): no rebuild
if [ -f release/BUILD_INFO.txt ] && grep -q "build $BUILD" release/BUILD_INFO.txt \
   && grep -q "offline proof:     PASS" release/BUILD_INFO.txt && grep -q "production proof:  PASS" release/BUILD_INFO.txt; then
  echo "== release/ already holds build $BUILD with both proofs passed: packaging it without a rebuild"
else
  sh tools/build_release.sh "$BUILD"
fi
grep -q "build $BUILD" release/BUILD_INFO.txt || { echo "ERROR: release/ is not build $BUILD" >&2; exit 1; }
grep -q "offline proof:     PASS" release/BUILD_INFO.txt || { echo "ERROR: offline proof did not pass" >&2; exit 1; }
grep -q "production proof:  PASS" release/BUILD_INFO.txt || { echo "ERROR: production proof did not pass" >&2; exit 1; }

if [ -e "$OUT/$NAME-handover.zip" ]; then
  echo "ERROR: $OUT/$NAME-handover.zip already exists; move it away first" >&2; exit 1
fi
[ -e "$PKG" ] && rm -rf "$PKG"          # an unfinished package from a run that stopped before its zip
mkdir -p "$PKG/release" "$PKG/docs" "$PKG/test-data"
# the release folder, without macOS folder files
(cd release && find . -name .DS_Store -prune -o -type f -print | while read -r f; do
   mkdir -p "$PKG/release/$(dirname "$f")"; cp -p "$f" "$PKG/release/$f"; done)
# the PDFs carry the version in their name; one built for another version stops the package
for n in Integration-Guide Architecture-Document API-Reference Test-Guide Passport-Test-Data; do
  f="docs/v$VERSION/TrueZone-$n-v$VERSION.pdf"
  [ -f "$f" ] || { echo "ERROR: $f is missing: rebuild the documents for $VERSION (tools/docs_build/README.txt)" >&2; exit 1; }
  cp "$f" "$PKG/docs/"
done
for f in TrueZone-API.html openapi.json; do
  cp "docs/$f" "$PKG/docs/"
done
"$PY" tools/make_test_pack.py "$PKG/test-data/test-pack" >/dev/null
cp docs/examples/passport_examples.json docs/examples/TrueZone-Passport.postman_collection.json "$PKG/test-data/"

cat > "$PKG/README.txt" <<EOF
TrueZone $VERSION, build $BUILD (technical name visa-ocr) - handover package

release/     the release folder: container image (visa-ocr-$VERSION-$BUILD-amd64.tar.gz), checksums and their signature,
             deployment guide (DEPLOYMENT.txt), OpenShift and production configuration, tools, openapi.json
docs/        Integration Guide, Architecture Document, API Reference, Test Guide, Passport Test Data (PDF);
             TrueZone-API.html (Swagger page, opens from disk with no internet); openapi.json
test-data/   test-pack/ (fictional example documents and request bodies for the Test Guide), passport_examples.json
             (real responses), TrueZone-Passport.postman_collection.json

Start with release/README.txt, then release/DEPLOYMENT.txt step 1: verify SHA256SUMS.txt against its signature with
release-signing.pub before loading the image. The image id, the checksum of SHA256SUMS.txt and the public key are sent
separately, by a different route from this package.

Uploads answer with the result in the same call (HTTP 200); see the API Reference, section 1.
Proofs for this build: see release/BUILD_INFO.txt.
EOF

cd "$OUT"
# written through stdout: some synced folders refuse the rename zip makes when it writes a file itself
zip -q -r -1 - "$NAME" -x '*.DS_Store' > "$NAME-handover.zip"
unzip -tq "$NAME-handover.zip" >/dev/null
SUM="$(shasum -a 256 "$NAME-handover.zip" 2>/dev/null || sha256sum "$NAME-handover.zip")"
echo "$SUM" > "$NAME-handover.zip.sha256"

echo
echo "DONE: $OUT/$NAME-handover.zip ($(du -h "$NAME-handover.zip" | cut -f1))"
echo "SHA-256 of the package:            $(echo "$SUM" | cut -d' ' -f1)"
sed -n 's/^image id: *//p' "$PKG/release/BUILD_INFO.txt" | sed 's/^/image id:                          /'
echo "SHA-256 of release/SHA256SUMS.txt:  $( (shasum -a 256 "$PKG/release/SHA256SUMS.txt" 2>/dev/null || sha256sum "$PKG/release/SHA256SUMS.txt") | cut -d' ' -f1)"
echo "SHA-256 of release-signing.pub:     $( (shasum -a 256 "$PKG/release/release-signing.pub" 2>/dev/null || sha256sum "$PKG/release/release-signing.pub") | cut -d' ' -f1)"
echo "Send the last three values to the server team by a different route from the package."
echo "The unzipped folder $PKG can be deleted once the zip is sent."
