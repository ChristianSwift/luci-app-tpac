#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 -B tests/test_regressions.py
sh tests/test_dhcp_sync_unit.sh
for f in tests/test_*.js; do node "$f"; done
for f in luci-app-tpac/htdocs/luci-static/resources/view/tpac/*.js luci-app-tpac/htdocs/luci-static/resources/tpac_*.js; do node --check "$f"; done
for f in luci-app-tpac/root/usr/libexec/rpcd/*; do sh -n "$f"; done
python3 - <<'PY'
import json
from pathlib import Path
for path in Path('luci-app-tpac/root/usr/share').rglob('*.json'):
    json.loads(path.read_bytes())
PY

# Build the exact same language sources on both forges. Local mirrors are
# checked by tree ID because their private and public histories differ.
revision=fbd398f63f913cbda79ddd68e9d18f60272a02e9
tree=1c38d9f9e7fb397ee9d406acf96fd260f6688888
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if [ -n "${TPAC_LANG_SRC:-}" ]; then
    src=$TPAC_LANG_SRC
else
    src=$tmp/src
    git init -q "$src"
    git -C "$src" fetch -q --depth=1 https://github.com/ChristianSwift/luci-i18n-tpac-zh-cn.git "$revision"
    git -C "$src" checkout -q --detach FETCH_HEAD
fi
test "$(git -C "$src" rev-parse 'HEAD^{tree}')" = "$tree"
git -C "$src" archive HEAD >"$tmp/source.tar"
mkdir "$tmp/lang"
tar -xf "$tmp/source.tar" -C "$tmp/lang"
sh "$tmp/lang/ci/build.sh"
mkdir -p artifacts
rm -f artifacts/*.ipk artifacts/*.zip artifacts/SHA256SUMS
cp "$tmp"/lang/artifacts/*.ipk artifacts/
python3 ci/package.py
cat artifacts/SHA256SUMS
