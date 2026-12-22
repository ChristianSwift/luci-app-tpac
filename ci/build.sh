#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 -B tests/test_regressions.py
python3 -B tests/test_identification.py
sh -n tpac-device-identification/files/etc/hotplug.d/dhcp/90-tpac-identification
sh tests/test_dhcp_sync_unit.sh
for f in tests/test_*.js; do node "$f"; done
find luci-app-tpac*/htdocs -name "*.js" -type f -print | while IFS= read -r f; do node --check "$f"; done
for f in luci-app-tpac/root/usr/libexec/rpcd/*; do sh -n "$f"; done
python3 - <<'PY'
import json
from pathlib import Path
for path in Path('.').glob('luci-app-tpac*/root/usr/share/**/*.json'):
    json.loads(path.read_bytes())
PY

# The pinned language sources travel with this checkout. Neither CI needs
# network access or cross-project credentials for the other repository.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -R ci/language "$tmp/lang"
sh "$tmp/lang/ci/build.sh"
mkdir -p artifacts
rm -f artifacts/*.ipk artifacts/*.zip artifacts/SHA256SUMS
cp "$tmp"/lang/artifacts/*.ipk artifacts/
python3 ci/package.py
cat artifacts/SHA256SUMS
