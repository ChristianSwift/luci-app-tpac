#!/bin/sh
set -eu
src=${1:?Provide the local language repository path}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git -C "$src" archive HEAD build.py LICENSE ci/build.sh ci/verify.py po/zh_Hans/tpac.po tools/po2lmo >"$tmp/lang.tar"
mkdir "$tmp/src"
tar -xf "$tmp/lang.tar" -C "$tmp/src"
sh "$tmp/src/ci/build.sh"
cd "$(dirname "$0")"
if [ -n "$(git status --porcelain -- language)" ]; then
    echo "Please save changes under ci/language before syncing." >&2
    exit 1
fi
mkdir "$tmp/clean"
tar -xf "$tmp/lang.tar" -C "$tmp/clean"
if [ -e language ]; then mv language "$tmp/old"; fi
mv "$tmp/clean" language
