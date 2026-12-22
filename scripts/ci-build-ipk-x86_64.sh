#!/bin/sh
# Build controller, optional identification and LuCI IPKs with the OpenWrt SDK without compiling
# heavy runtime dependencies (python3-cryptography -> rust, etc.).
set -eu

ROOT="${CI_PROJECT_DIR:-$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)}"
OPENWRT_VERSION="${OPENWRT_VERSION:-24.10.3}"
SDK_ARCHIVE="${SDK_ARCHIVE:-openwrt-sdk-24.10.3-x86-64_gcc-13.3.0_musl.Linux-x86_64.tar.zst}"
SDK_SHA256="${SDK_SHA256:-5e189d938c2320c4c86a9565133970436a7ddf684ef8d01ee1c18c561c4ed643}"
SDK_URL="${SDK_URL:-https://downloads.openwrt.org/releases/24.10.3/targets/x86/64/openwrt-sdk-24.10.3-x86-64_gcc-13.3.0_musl.Linux-x86_64.tar.zst}"
SDK_DIR="${SDK_DIR:-/tmp/openwrt-sdk-${OPENWRT_VERSION}-x86-64}"
TPAC_FEED_DIR="${TPAC_FEED_DIR:-/tmp/tpac-feed}"
CACHE_DIR="${ROOT}/.cache"
ARTIFACTS_DIR="${ROOT}/artifacts"

TPAC_DEPENDS='python3, python3-cryptography, dnsmasq'
LUCI_DEPENDS='luci-base, tpac, rpcd, curl'

mkdir -p "${CACHE_DIR}" "${ARTIFACTS_DIR}"

if [ ! -f "${CACHE_DIR}/${SDK_ARCHIVE}" ]; then
	curl --fail --location --retry 3 --output "${CACHE_DIR}/${SDK_ARCHIVE}" "${SDK_URL}"
fi

echo "${SDK_SHA256}  ${CACHE_DIR}/${SDK_ARCHIVE}" | sha256sum --check --status

rm -rf "${SDK_DIR}" "${TPAC_FEED_DIR}"
mkdir -p "${SDK_DIR}" "${TPAC_FEED_DIR}"
tar --zstd --extract --file "${CACHE_DIR}/${SDK_ARCHIVE}" --directory "${SDK_DIR}" --strip-components=1

# Copy packages (not symlink) so we can strip build-time DEPENDS safely.
cp -a "${ROOT}/tpac" "${TPAC_FEED_DIR}/tpac"
ID_TMP=$(mktemp -d)
trap 'rm -rf "$ID_TMP"' EXIT
python3 "${ROOT}/ci/unpack-identification.py" "$ID_TMP/src"
cp -a "$ID_TMP/src/tpac-device-identification" "${TPAC_FEED_DIR}/tpac-device-identification"
cp -a "${ROOT}/luci-app-tpac" "${TPAC_FEED_DIR}/luci-app-tpac"
# Satisfy PKG_LICENSE_FILES:=../LICENSE for the tpac package.
if [ -f "${ROOT}/LICENSE" ]; then
	cp -a "${ROOT}/LICENSE" "${TPAC_FEED_DIR}/LICENSE"
fi

# These packages only install files; runtime deps come from the device opkg repos.
# Compiling python3-cryptography in SDK pulls host rust and is unnecessary here.
sed -i 's/^  DEPENDS:=.*/  DEPENDS:=/' "${TPAC_FEED_DIR}/tpac/Makefile" "${TPAC_FEED_DIR}/tpac-device-identification/Makefile"
sed -i 's/^LUCI_DEPENDS:=.*/LUCI_DEPENDS:=/' "${TPAC_FEED_DIR}/luci-app-tpac/Makefile"

cd "${SDK_DIR}"
echo "src-link tpac ${TPAC_FEED_DIR}" >> feeds.conf.default
./scripts/feeds update base packages luci tpac
./scripts/feeds install tpac luci-app-tpac tpac-device-identification

# 24.10 SDK does not ship a top-level .config.
make defconfig
sed --in-place --regexp-extended \
	's/^CONFIG_ALL=y/# CONFIG_ALL is not set/;
	 s/^CONFIG_ALL_KMODS=y/# CONFIG_ALL_KMODS is not set/;
	 s/^CONFIG_ALL_NONSHARED=y/# CONFIG_ALL_NONSHARED is not set/;
	 s/^CONFIG_BUILDBOT=y/# CONFIG_BUILDBOT is not set/;
	 /^CONFIG_PACKAGE_tpac[= ]/d;
	 /^# CONFIG_PACKAGE_tpac is not set/d;
	 /^CONFIG_PACKAGE_tpac-device-identification[= ]/d;
	 /^# CONFIG_PACKAGE_tpac-device-identification is not set/d;
	 /^CONFIG_PACKAGE_luci-app-tpac[= ]/d;
	 /^# CONFIG_PACKAGE_luci-app-tpac is not set/d' \
	.config
cat >> .config <<'EOF'
# CONFIG_ALL is not set
# CONFIG_ALL_KMODS is not set
# CONFIG_ALL_NONSHARED is not set
# CONFIG_BUILDBOT is not set
CONFIG_PACKAGE_tpac=m
CONFIG_PACKAGE_tpac-device-identification=m
CONFIG_PACKAGE_luci-app-tpac=m
EOF
make defconfig

make -j"$(nproc)" package/tpac/compile package/tpac-device-identification/compile package/luci-app-tpac/compile

set_ipk_depends() {
	# OpenWrt 24.x ipk is a gzip-compressed tar (not Debian ar).
	ipk_path=$1
	depends=$2
	tmp=$(mktemp -d)
	(
		cd "${tmp}"
		gzip -dc "${ipk_path}" | tar -xf -
		mkdir control_dir
		gzip -dc control.tar.gz | tar -xf - -C control_dir
		if grep -q '^Depends:' control_dir/control; then
			sed -i "s|^Depends:.*|Depends: ${depends}|" control_dir/control
		else
			printf 'Depends: %s\n' "${depends}" >> control_dir/control
		fi
		tar --format=gnu --numeric-owner --sort=name -cf - -C control_dir . | gzip -n > control.tar.gz
		rm -rf control_dir
		tar --format=gnu --numeric-owner --sort=name -cf - ./debian-binary ./data.tar.gz ./control.tar.gz | gzip -n > "${ipk_path}.new"
		mv "${ipk_path}.new" "${ipk_path}"
	)
	rm -rf "${tmp}"
}

rm -f "${ARTIFACTS_DIR}"/*.ipk "${ARTIFACTS_DIR}/SHA256SUMS"
find "${SDK_DIR}/bin" -type f \( -name 'tpac_*.ipk' -o -name 'tpac-device-identification_*.ipk' -o -name 'luci-app-tpac_*.ipk' \) \
	-exec cp -v '{}' "${ARTIFACTS_DIR}/" \;

tpac_ipk=$(find "${ARTIFACTS_DIR}" -maxdepth 1 -type f -name 'tpac_*.ipk' | head -n 1)
luci_ipk=$(find "${ARTIFACTS_DIR}" -maxdepth 1 -type f -name 'luci-app-tpac_*.ipk' | head -n 1)
id_ipk=$(find "${ARTIFACTS_DIR}" -maxdepth 1 -type f -name 'tpac-device-identification_*.ipk' | head -n 1)
test -n "${id_ipk}"
set_ipk_depends "${id_ipk}" "tpac (>= 0.2.0-1), ca-bundle"
test -n "${tpac_ipk}"
test -n "${luci_ipk}"

set_ipk_depends "${tpac_ipk}" "${TPAC_DEPENDS}"
set_ipk_depends "${luci_ipk}" "${LUCI_DEPENDS}"

show_ipk_depends() {
	gzip -dc "$1" | tar -xO ./control.tar.gz | gzip -dc | tar -xO ./control | grep -E '^(Package|Version|Architecture|Depends):'
}

echo "Package metadata:"
show_ipk_depends "${tpac_ipk}"
show_ipk_depends "${id_ipk}"
show_ipk_depends "${luci_ipk}"

(
	cd "${ARTIFACTS_DIR}"
	sha256sum ./*.ipk > SHA256SUMS
	echo "Built artifacts:"
	cat SHA256SUMS
)
