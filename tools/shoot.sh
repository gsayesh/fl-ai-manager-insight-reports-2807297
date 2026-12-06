#!/usr/bin/env bash
# usage: tools/shoot.sh <html> <out.png> <width> <height> [scale]   (CHROME_PATH overrides the browser)
set -e
CH="${CHROME_PATH:-$(ls -d ~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | tail -1)}"
CH="${CH:-chromium}"
prof=$(mktemp -d)
"$CH" --headless=new --no-sandbox --hide-scrollbars --no-first-run --disable-extensions --allow-file-access-from-files \
  --run-all-compositor-stages-before-draw --virtual-time-budget=6000 --user-data-dir="$prof" \
  --window-size="$3,$4" --force-device-scale-factor="${5:-1}" --screenshot="$2" "file://$(realpath "$1")" >/dev/null 2>&1
rm -rf "$prof"
