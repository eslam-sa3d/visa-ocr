#!/bin/sh
# Build the production image and the complete release folder in one go, on a machine with Docker and internet access.
#   sh tools/build_release.sh <build id>          e.g.  sh tools/build_release.sh 1ea376e
# The build id is the source commit the folder was copied from; the image is tagged visa-ocr:<VERSION>-<build id>.
# Steps: pin the base image by digest, build with every package checked by hash, sign the models inside the image, prove the
# image offline in test mode and in the production set-up (also under an arbitrary user id, as OpenShift runs it), save it,
# and write release/ with the production pack, the OpenShift manifests, docs, tools, build record and checksums.
# Model signing key: VISA_OCR_SIGNING_KEY (default ~/.visa-ocr/release-signing.key). The first build makes one; keep it on
# this machine only, back it up offline, and never copy it to a server. Servers get only the public key, inside the image.
# It stops at the first failure and leaves release/ untouched until both proofs have passed.
set -eu
BUILD="${1:?build id (the source commit), e.g. 1ea376e}"
cd "$(dirname "$0")/.."
VERSION="$(cat VERSION)"; TAG="$VERSION-$BUILD"; IMAGE="visa-ocr:$TAG"
SAMPLE="scenarios/images/passport_deu__clean.png"
BASE="${BASE_IMAGE_NAME:-python:3.12-slim}"; PLATFORM="linux/amd64"
SIGNING_KEY="${VISA_OCR_SIGNING_KEY:-$HOME/.visa-ocr/release-signing.key}"

echo "== 1/7 base image, pinned by digest"
docker pull --quiet --platform "$PLATFORM" "$BASE" >/dev/null
DIGEST="$(docker image inspect "$BASE" --format '{{index .RepoDigests 0}}' 2>/dev/null || true)"
case "$DIGEST" in *@sha256:*) ;; *)     # some Docker set-ups do not list a digest for an image of another platform
  DIGEST="python@$(docker buildx imagetools inspect "$BASE" --format '{{.Manifest.Digest}}' 2>/dev/null || true)";; esac
case "$DIGEST" in *@sha256:*) ;; *) echo "could not read the digest of $BASE" >&2; exit 1;; esac
echo "   $DIGEST"

echo "== 2/7 build $IMAGE (packages installed by hash)"
python3 tools/fetch_models.py               # PaddleOCR (into models/, against models/manifest.json) and the face models
python3 tools/fetch_models.py --check || { echo "ERROR: the PaddleOCR models are not all in models/" >&2; exit 1; }
docker build --quiet --platform "$PLATFORM" --build-arg BASE_IMAGE="$DIGEST" --build-arg LOCKED=1 -t "$IMAGE-unsigned" . >/dev/null

echo "== 3/7 sign the models inside the image"
if [ ! -s "$SIGNING_KEY" ]; then
  # Never make a new key quietly: every server trusts the public key of the existing one, so a release signed with a new
  # key would be refused everywhere. A first key is made only when asked for, once.
  if [ "${VISA_OCR_NEW_SIGNING_KEY:-0}" != "1" ]; then
    echo "release signing key not found: $SIGNING_KEY" >&2
    echo "Restore it from its escrow copy (or point VISA_OCR_SIGNING_KEY at it)." >&2
    echo "Only for the very first release: VISA_OCR_NEW_SIGNING_KEY=1 makes a new key; every server then needs its public key." >&2
    exit 1
  fi
  mkdir -p "$(dirname "$SIGNING_KEY")"; chmod 700 "$(dirname "$SIGNING_KEY")"
  ( umask 077; docker run --rm --network none --entrypoint python "$IMAGE-unsigned" -m app.sign_models --new-key > "$SIGNING_KEY" )
  echo "   NEW release signing key: $SIGNING_KEY. Put two copies in escrow (offline, separate places) before you release."
fi
chmod 600 "$SIGNING_KEY"
DOCKER_BUILDKIT=1 docker build --quiet --platform "$PLATFORM" --secret id=signing_key,src="$SIGNING_KEY" \
  --build-arg FROM_IMAGE="$IMAGE-unsigned" -t "$IMAGE" - < deploy/release/Containerfile.sign >/dev/null
docker rmi "$IMAGE-unsigned" >/dev/null 2>&1 || true
PUBKEY="$(docker run --rm --network none --entrypoint cat "$IMAGE" /srv/config/manifest.pub)"
echo "   model signing public key: $PUBKEY"

echo "== 4/7 offline proof (test mode, no network)"
OFFLINE="$(sh tools/offline_smoke.sh "$IMAGE" "$SAMPLE" 2>&1)" || { echo "$OFFLINE"; exit 1; }
echo "$OFFLINE" | tail -2

echo "== 5/7 production proof (production mode, no network, read-only image, arbitrary user id in group 0)"
PROD="$(sh tools/production_smoke.sh "$IMAGE" "$SAMPLE" 2>&1)" || { echo "$PROD"; exit 1; }
echo "$PROD" | tail -2

echo "== 6/7 save the image"
OUT="release.new"; rm -rf "$OUT"; mkdir -p "$OUT/production"
docker save "$IMAGE" | gzip > "$OUT/visa-ocr-$TAG-amd64.tar.gz"
gzip -t "$OUT/visa-ocr-$TAG-amd64.tar.gz"

echo "== 7/7 release folder"
cp deploy/production/visa-ocr.env deploy/production/docker-compose.yml deploy/production/make_keys.py "$OUT/production/"
mkdir -p "$OUT/openshift"; cp deploy/openshift/visa-ocr.yaml deploy/openshift/README.md "$OUT/openshift/"
cp docs/openapi.json "$OUT/openapi.json"          # the API contract (the service does not serve it in production)
for f in README.txt DEPLOYMENT.txt; do sed -e "s/@TAG@/$TAG/g" -e "s/@VERSION@/$VERSION/g" "deploy/release/$f" > "$OUT/$f"; done
sed -e "s/<commit>/$BUILD/g" docs/GO_LIVE_RECORD.md > "$OUT/GO_LIVE_RECORD.md"
tar czf "$OUT/docs.tar.gz" --exclude='.DS_Store' docs
find app -type f \( -name '*.py' -o -path 'app/static/*' \) -not -path '*/__pycache__/*' > "$OUT/.list"
ls config/* tools/system_test.py tools/perf_test.py tools/load_test.py tools/suggest_deadline.py tools/accuracy_matrix.py \
   tools/accuracy_real.py tools/capacity_test.py tools/read_folder.py tools/make_scenarios.py tools/make_checksums.py tools/specimens.py \
   requirements-lite.txt requirements-dev.txt VERSION 2>/dev/null >> "$OUT/.list"
tar czf "$OUT/tools.tar.gz" -T "$OUT/.list"; rm -f "$OUT/.list"
{
  echo "visa-ocr $VERSION, build $BUILD"
  echo "built:        $(date -u '+%Y-%m-%d %H:%M UTC')"
  echo "image:        $IMAGE"
  echo "image id:     $(docker image inspect "$IMAGE" --format '{{.Id}}')"
  echo "platform:     $PLATFORM"
  echo "base image:   $DIGEST"
  echo "model key:    $PUBKEY (Ed25519 public key in the image; models are accepted only with its signature)"
  echo "packages:     installed from requirements.lock, every package checked by SHA-256 (LOCKED=1)"
  echo "offline proof:     $(echo "$OFFLINE" | tail -1)"
  echo "production proof:  $(echo "$PROD" | tail -1)"
  echo "                   $(echo "$PROD" | grep '^status:' | tail -1)"
} > "$OUT/BUILD_INFO.txt"
( cd "$OUT" && { if command -v sha256sum >/dev/null 2>&1; then sha256sum visa-ocr-*.tar.gz docs.tar.gz tools.tar.gz *.txt *.md production/* openshift/*; \
    else shasum -a 256 visa-ocr-*.tar.gz docs.tar.gz tools.tar.gz *.txt *.md production/* openshift/*; fi; } > ../SHA256SUMS.tmp && mv ../SHA256SUMS.tmp SHA256SUMS.txt )
# Sign the checksum file with the release key, so the server team can check the folder against a public key they were given
# once, by another route, instead of a new value for every release. The key goes in through stdin and never reaches a file
# in the container or in the release folder.
SIGN_PY='import sys,base64
from cryptography.hazmat.primitives import serialization as s
raw=sys.stdin.buffer.read(); end=b"-----END PRIVATE KEY-----"; i=raw.index(end)+len(end)
key=s.load_pem_private_key(raw[:i],None); data=raw[i+1:]
if sys.argv[1]=="pub": sys.stdout.write(key.public_key().public_bytes(s.Encoding.PEM,s.PublicFormat.SubjectPublicKeyInfo).decode())
else: sys.stdout.write(base64.b64encode(key.sign(data)).decode()+"\n")'
cat "$SIGNING_KEY" "$OUT/SHA256SUMS.txt" | docker run -i --rm --network none --entrypoint python "$IMAGE" -c "$SIGN_PY" sig > "$OUT/SHA256SUMS.txt.sig"
cat "$SIGNING_KEY" | docker run -i --rm --network none --entrypoint python "$IMAGE" -c "$SIGN_PY" pub > "$OUT/release-signing.pub"
PUB_SHA="$( (command -v sha256sum >/dev/null 2>&1 && sha256sum "$OUT/release-signing.pub" || shasum -a 256 "$OUT/release-signing.pub") | cut -d' ' -f1)"
rm -rf release.previous; [ -d release ] && mv release release.previous; mv "$OUT" release
echo
cat release/BUILD_INFO.txt
echo
SUMS_SHA="$( (command -v sha256sum >/dev/null 2>&1 && sha256sum release/SHA256SUMS.txt || shasum -a 256 release/SHA256SUMS.txt) | cut -d' ' -f1)"
# The checksum file travels with the release, so it proves nothing about the transfer on its own. Its own SHA-256 and the
# image id are recorded here, outside the folder: send them to the server team by a different route (e-mail, ticket, phone)
# from the release folder itself, and they compare before loading (DEPLOYMENT.txt step 1).
{ echo "$(date -u +%Y-%m-%dT%H:%MZ)  visa-ocr $TAG  SHA256SUMS.txt=$SUMS_SHA  image=$(docker image inspect "$IMAGE" --format '{{.Id}}')  release-signing.pub=$PUB_SHA"; } >> "$HOME/visa-ocr-release-records.txt"
echo "SHA-256 of release/SHA256SUMS.txt: $SUMS_SHA"
echo "SHA-256 of release/release-signing.pub: $PUB_SHA (the same for every release signed with this key)"
echo "Send these values and the image id to the server team by a different route from the release folder (kept in ~/visa-ocr-release-records.txt)."
echo "With the public key checked once, they verify each release with: openssl pkeyutl -verify (DEPLOYMENT.txt step 1)."
echo "DONE: release/ is ready to hand over. The folder from before is in release.previous/ (delete it when you are happy)."
