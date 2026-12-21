#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
OUT="$PWD/artifacts"
mkdir -p "$OUT"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
msgfmt --check-format -o /dev/null po/zh_Hans/tpac.po
cc -O2 tools/po2lmo/po2lmo.c tools/po2lmo/lib/hash.c -o "$tmp/po2lmo"
rm -f "$OUT"/*.ipk "$OUT/SHA256SUMS"
PO2LMO="$tmp/po2lmo" python3 build.py "$OUT"
python3 ci/verify.py
