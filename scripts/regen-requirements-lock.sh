#!/bin/sh
# Regenerate src/backend/requirements.lock (all transitives, pinned with
# hashes) from requirements.txt, on the production Python (3.11) in the
# pinned base image (issue #112). Run after every requirements.txt edit
# and commit both files together.
set -eu
cd "$(dirname "$0")/../src/backend"
docker run --rm -v "$PWD:/w" -w /w \
  python:3.11.18-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 \
  sh -c "pip install -q pip-tools==7.5.3 && pip-compile --generate-hashes --allow-unsafe --output-file=requirements.lock requirements.txt"
echo "requirements.lock regenerated; review the diff before committing."
