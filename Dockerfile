# Build on a connected host, push to the internal registry, run air-gapped. Release builds go through tools/build_release.sh,
# which pins the base image by digest, signs the models (deploy/release/Containerfile.sign) and proves the image offline and
# in the production set-up, including a run under an arbitrary user id as OpenShift's restricted-v2 policy does
# (docs/GO_LIVE_RECORD.md lists the builds). Runs on Docker and on OpenShift alike: any user id in group 0, port 8443,
# read-only root file system, no capabilities.
# BASE_IMAGE must be pinned by digest: an approved internal base (for example UBI 9 Python 3.12 from the internal registry)
#   docker build --build-arg BASE_IMAGE=registry.internal/ubi9/python-312@sha256:<digest> ...
# A Debian-based base is assumed by the apt-get line below; with a UBI base, install the same packages with dnf/microdnf.
ARG BASE_IMAGE=set-base-image-to-an-approved-image-pinned-by-digest
FROM ${BASE_IMAGE}
ARG BASE_IMAGE
ARG ALLOW_UNPINNED_BASE=0
RUN case "$BASE_IMAGE" in *@sha256:*) ;; *) [ "$ALLOW_UNPINNED_BASE" = "1" ] || { \
      echo "BASE_IMAGE must be pinned by digest (name@sha256:...); ALLOW_UNPINNED_BASE=1 for a throw-away local build" >&2; exit 1; };; esac

# Security updates the base image does not have yet are installed first (an image scan on 29 Nov 2026 found one in libzstd1
# of python:3.12-slim), so every build carries the fixes published up to its own day.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng openssl libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Two sizes. The default "full" image has PaddleOCR (needed for fine-tuned models). The "lite" image leaves it out and is
# several times smaller:   docker build --build-arg VARIANT=lite -t visa-ocr:lite .
# PaddlePaddle 3.3.1 has no wheel for Linux on ARM. On an Apple-chip Mac build the full image for the servers' architecture:
#   docker build --platform linux/amd64 -t visa-ocr:latest .
# or build the lite image natively (--build-arg VARIANT=lite).
ARG VARIANT=full
WORKDIR /srv
# LOCKED=1 (default) installs from the .lock file: every package, direct and indirect, must match its recorded SHA-256, so a
# changed or swapped package stops the build. LOCKED=0 installs from the plain pinned list (use it only to regenerate a lock).
ARG LOCKED=1
COPY requirements.txt requirements-lite.txt requirements.lock requirements-lite.lock ./
RUN if [ "$VARIANT" = "lite" ]; then REQ=requirements-lite; else REQ=requirements; fi \
    && if [ "$LOCKED" = "1" ]; then pip install --no-cache-dir --no-compile --require-hashes -r "$REQ.lock"; \
       else pip install --no-cache-dir --no-compile -r "$REQ.txt"; fi \
    && rm -f requirements*.txt requirements*.lock

COPY app ./app
COPY config ./config
COPY VERSION ./VERSION
COPY docker-entrypoint.sh ./docker-entrypoint.sh
# Models are fetched on the build host (python tools/fetch_models.py) and copied in; never downloaded at run time.
COPY models ./models

# "auto" uses PaddleOCR when it is installed and its models are present, and the Tesseract + RapidOCR pair otherwise.
# This is a production image: it starts in production mode and refuses to start in any unsafe set-up (no key file, no
# certificate, stored data not encrypted). PRODUCTION=0 gives the test mode, for a workstation only.
ENV PRODUCTION=1 \
    OCR_ENGINE=auto \
    MODELS_DIR=/srv/models \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    HOME=/data/home \
    PADDLE_PDX_CACHE_HOME=/data/home/.paddlex \
    JOB_DB_PATH=/data/jobs.db

# The copied files keep the permissions they had on the build host. A checkout with owner-only files (umask 077) would leave
# the service user unable to read its own code, so make everything under /srv readable here, whatever the host had.
# OpenShift runs the container as an arbitrary user id that belongs to group 0: /data is owned by group 0 and group-writable,
# so that user can write it, and the image works the same under Docker as user 1001. No VOLUME: the platform mounts /data
# (a PersistentVolume or emptyDir on OpenShift, a named volume with Docker) and /tmp.
RUN useradd --system --uid 1001 --gid 0 --no-create-home ocr \
    && mkdir -p /data/home \
    && chgrp -R 0 /data && chmod -R g=u /data \
    && chmod -R a+rX /srv && chmod 755 docker-entrypoint.sh
USER 1001
# 8443: a port above 1024 needs no capability (restricted-v2 drops NET_BIND_SERVICE). Map 443 to it on the host if wanted.
ENV PORT=8443
EXPOSE 8443
# Used by Docker only. OpenShift ignores it and uses the startup/readiness/liveness probes in deploy/openshift/visa-ocr.yaml.
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD python -c "import os,ssl,urllib.request as u;u.urlopen('https://127.0.0.1:%s/readyz' % os.environ.get('PORT','8443'),context=ssl._create_unverified_context())" || exit 1
CMD ["./docker-entrypoint.sh"]
