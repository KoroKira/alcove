#!/bin/sh
# Build the store zips for the Alcove web clipper (#66). Same content for
# Chrome and Firefox (single MV3 codebase); tests and docs stay out.
# Nothing is submitted anywhere: see STORE_SUBMISSION.md.
set -eu
cd "$(dirname "$0")"
version=$(python3 -c "import json; print(json.load(open('manifest.json'))['version'])")
mkdir -p dist
for store in chrome firefox; do
  zip="dist/alcove-capture-${version}-${store}.zip"
  rm -f "$zip"
  python3 - "$zip" <<'PY'
import sys, zipfile
files = [
    "manifest.json",
    "popup.html",
    "popup.css",
    "popup.js",
    "clipper-core.js",
    "browsing.js",
    "browsing-popup.js",
    "icons/icon-16.png",
    "icons/icon-48.png",
    "icons/icon-128.png",
]
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(name)
print(sys.argv[1])
PY
done
