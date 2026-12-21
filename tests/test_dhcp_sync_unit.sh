#!/bin/sh
# Lightweight shell assertions for tpac-dhcp-sync ownership helpers.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
HELPER="$ROOT/tpac/files/usr/libexec/tpac-dhcp-sync"

# Syntax only (full UCI simulation needs OpenWrt).
sh -n "$HELPER"

grep -q '/usr/lib/tpac/dhcp_sync.py' "$HELPER"
sh -n "$ROOT/tpac/files/etc/init.d/tpac"
python3 -B "$ROOT/tests/test_regressions.py" DhcpScriptTests

# rpcd body expansion regression
RPCD="$ROOT/luci-app-tpac/root/usr/libexec/rpcd/tpac"
sh -n "$RPCD"
! grep -F '"${input:-{}}"' "$RPCD"
grep -q 'read_input' "$RPCD"
grep -q 'curl -sS' "$RPCD"

echo "dhcp/rpcd shell checks ok"
