#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 -B tests/test_regressions.py
python3 -B tests/test_radio.py
python3 -B tests/test_operations.py
python3 -B tests/verify_upgrade.py
python3 -B tests/test_diagnostics.py
python3 -B tests/test_roam_probe.py
python3 -B tests/test_rf.py
python3 -B tests/test_maintenance.py
python3 -B tests/test_wireless_services.py
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export TPAC_ID_SOURCE="$tmp/tpac-device-identification"
export TPAC_COMPONENTS="$tmp"
python3 -B ci/components.py prepare "$tmp"
unset CI_JOB_TOKEN
mkdir -p artifacts
rm -f artifacts/*.ipk artifacts/*.zip artifacts/SHA256SUMS artifacts/components.json
for component in "$tmp"/*; do
    sh "$component/ci/build.sh"
    (cd "$component/artifacts" && sha256sum -c SHA256SUMS)
    set -- "$component"/artifacts/*.ipk
    [ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
    case "${1##*/}" in
        "${component##*/}"_*.ipk) cp "$1" artifacts/ ;;
        *) echo "Component produced unexpected package" >&2; exit 1 ;;
    esac
done
python3 -B tests/test_components.py
python3 -B tests/test_bundles.py
python3 -B tests/test_identification.py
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

python3 -B ci/package.py
cat artifacts/SHA256SUMS
