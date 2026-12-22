"""Package the architecture-independent OpenWrt 24.10 scripts and LuCI assets."""
import gzip
import hashlib
import io
import re
import stat
import tarfile
import zipfile
from pathlib import Path

OUT = Path('artifacts')
makefile = Path('tpac/Makefile').read_text()


def field(key, source=makefile):
    return re.search(rf'^{key}:=(\S+)$', source, re.M)[1]


VERSION = field('PKG_VERSION') + '-' + field('PKG_RELEASE')
luci = Path('luci-app-tpac/Makefile').read_text()
LUCI_VERSION = field('PKG_VERSION', luci) + '-' + field('PKG_RELEASE', luci)
dashboard = Path('luci-app-tpac-vantage-dashboard/Makefile').read_text()
assert field('PKG_VERSION', dashboard) + '-' + field('PKG_RELEASE', dashboard) == VERSION
HOOK = """#!/bin/sh
[ "$IPKG_NO_SCRIPT" = 1 ] && exit 0
[ -s "$IPKG_INSTROOT/lib/functions.sh" ] || exit 0
. "$IPKG_INSTROOT/lib/functions.sh"
default_METHOD "$0" "$@"
"""
LUCI_INSTALL = """#!/bin/sh
[ -z "$IPKG_INSTROOT" ] || exit 0
rm -f /tmp/luci-indexcache.*
/etc/init.d/rpcd reload
"""


def archive(entries):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode='wb', mtime=0, compresslevel=9) as stream:
        with tarfile.open(fileobj=stream, mode='w', format=tarfile.GNU_FORMAT) as tar:
            # opkg needs explicit directories on a clean installation.
            parents = {d.as_posix() for key in entries for d in Path(key).parents if d != Path('.')}
            for directory in sorted(parents):
                info = tarfile.TarInfo('./' + directory + '/')
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            for path, (raw, mode) in sorted(entries.items()):
                info = tarfile.TarInfo('./' + path)
                info.size, info.mode = len(raw), mode
                tar.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def package(name, depends, roots):
    version = LUCI_VERSION if name == "luci-app-tpac" else VERSION
    data = {}
    for root, prefix in roots:
        for path in Path(root).rglob('*'):
            if path.is_symlink():
                raise ValueError(f'Unexpected symlink {path}')
            if not path.is_file() or path.name == '.DS_Store' or '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            dest = prefix + path.relative_to(root).as_posix()
            executable = path.stat().st_mode & stat.S_IXUSR
            data[dest] = (path.read_bytes(), 0o600 if dest == 'etc/config/tpac' else 0o755 if executable else 0o644)
    metadata = f"""Package: {name}
Version: {version}
Architecture: all
Depends: {depends}
License: GPL-3.0-only
Installed-Size: {sum(len(raw) for raw, _ in data.values())}
Description: TPAC {name} for OpenWrt 24.10
"""
    if name == 'luci-app-tpac-vantage-dashboard':
        metadata += "Conflicts: luci-app-tpac-dashboard\nReplaces: luci-app-tpac-dashboard\n"
    ctrl = {'control': (metadata.encode(), 0o644)}
    for method in ('postinst', 'prerm'):
        ctrl[method] = (HOOK.replace('METHOD', method).encode(), 0o755)
    if name == 'tpac':
        ctrl['conffiles'] = (b'/etc/config/tpac\n', 0o644)
    elif name != 'tpac-device-identification':
        ctrl['postinst-pkg'] = (LUCI_INSTALL.encode(), 0o755)
    blob = archive({'debian-binary': (b'2.0\n', 0o644), 'control.tar.gz': (archive(ctrl), 0o644),
                    'data.tar.gz': (archive(data), 0o644)})
    (OUT/f'{name}_{version}_all.ipk').write_bytes(blob)


def verify(path):
    with tarfile.open(path) as outer:
        assert outer.extractfile('./debian-binary').read() == b'2.0\n'
        with tarfile.open(fileobj=io.BytesIO(outer.extractfile('./control.tar.gz').read())) as inner:
            control = inner.extractfile('./control').read().decode()
            name = control.splitlines()[0].split()[1]
            assert 'Architecture: all' in control and 'Depends:' in control
            version, = (line.split()[1] for line in control.splitlines() if line.startswith('Version: '))
            # Both pinned repositories use independent releases.
            assert name in ('luci-i18n-tpac-zh-cn', 'tpac-device-identification') or version == (LUCI_VERSION if name == 'luci-app-tpac' else VERSION)
            assert path.name == f'{name}_{version}_all.ipk'
        with tarfile.open(fileobj=io.BytesIO(outer.extractfile('./data.tar.gz').read())) as data:
            assert all((i.isfile() or i.isdir()) and i.name.startswith('./') and '..' not in i.name for i in data)
            if name != 'tpac-device-identification':
                assert 'tpac-device-identification' not in control
                assert not any('/tpac_identification/' in key or '/tpac-identification/' in key
                               or key.endswith('/90-tpac-identification') for key in data.getnames())
            if name == 'tpac-device-identification':
                assert 'Depends: tpac (>= 0.2.0-1), ca-bundle' in control
                assert sum(i.size for i in data if i.isfile()) <= 5_000_000
                data.getmember('./usr/lib/tpac_identification/devices.db')
                data.getmember('./usr/lib/tpac_identification/NOTICE')
                for module in ('__init__', 'database', 'engine', 'history', 'sources'):
                    data.getmember('./usr/lib/tpac_identification/' + module + '.py')
                data.getmember('./etc/hotplug.d/dhcp/90-tpac-identification')
                for icon in ('phone','tablet','computer','network','nas','media','iot','printer','other'):
                    data.getmember('./www/luci-static/resources/tpac-identification/' + icon + '.svg')
                for brand in ('apple','huawei','xiaomi','samsung','lenovo','tp-link','synology','qnap','aqara','tuya'):
                    data.getmember('./www/luci-static/resources/tpac-identification/brand-' + brand + '.svg')
                assert not any('/usr/lib/tpac/' in key for key in data.getnames())
            elif name == 'tpac':
                data.getmember('./usr/lib/tpac/identification.py')
                data.getmember("./usr/lib/tpac/radio.py")
                data.getmember("./usr/lib/tpac/radio_manager.py")
                assert data.getmember('./etc/config/tpac').mode == 0o600
                assert data.getmember('./usr/sbin/tpacd').mode == 0o755
                data.getmember('./usr/lib/tpac/product.py')
            elif name == 'luci-app-tpac':
                assert data.getmember('./usr/libexec/rpcd/vantage.tile.tpac').mode == 0o755
                data.getmember('./www/luci-static/resources/tpac_advanced.js')
                for asset in ('tpac_radio.js', 'tpac_dhcp.js', 'tpac_counts.js', 'tpac_topology.js', 'tpac_topology.css', 'view/tpac/overview.js'):
                    data.getmember('./www/luci-static/resources/' + asset)
            elif name == 'luci-app-tpac-vantage-dashboard':
                data.getmember('./www/luci-static/resources/preload/tpacdash.js')
                assert not any('/menu.d/' in path or '/view/tpac/' in path for path in data.getnames())
            else:
                data.getmember('./usr/lib/lua/luci/i18n/tpac.zh-cn.lmo')
    return name


package('tpac', 'python3, python3-cryptography, dnsmasq', [('tpac/files', '')])
package('luci-app-tpac', 'luci-base, tpac, rpcd, curl',
        [('luci-app-tpac/root', ''), ('luci-app-tpac/htdocs', 'www/')])
package('luci-app-tpac-vantage-dashboard', 'luci-app-tpac',
        [('luci-app-tpac-vantage-dashboard/htdocs', 'www/')])
packages = sorted(OUT.glob('*.ipk'))
assert len(packages) == 5 and {verify(p) for p in packages} == {'tpac', 'tpac-device-identification', 'luci-app-tpac', 'luci-app-tpac-vantage-dashboard', 'luci-i18n-tpac-zh-cn'}
bundle = OUT/f'TPAC-{LUCI_VERSION}-zh-cn.zip'
with zipfile.ZipFile(bundle, 'w') as z:
    for path in packages:
        z.writestr(zipfile.ZipInfo(path.name), path.read_bytes())
with zipfile.ZipFile(bundle) as z:
    assert z.testzip() is None
    assert z.namelist() == [path.name for path in packages]
    assert all(z.read(path.name) == path.read_bytes() for path in packages)
with (OUT/'SHA256SUMS').open('w') as sums:
    for path in [*packages, bundle]:
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name, sep='  ', file=sums)
