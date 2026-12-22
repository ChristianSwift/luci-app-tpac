"""Validate the compiled catalogue and the OpenWrt package structure."""
import hashlib
import io
from pathlib import Path
import tarfile

out = Path('artifacts')
ipk, = out.glob('*.ipk')
with tarfile.open(ipk) as package:
    assert package.extractfile('./debian-binary').read() == b'2.0\n'
    with tarfile.open(fileobj=io.BytesIO(package.extractfile('./data.tar.gz').read())) as data:
        catalog = data.extractfile('./usr/lib/lua/luci/i18n/tpac.zh-cn.lmo').read()
        offset = int.from_bytes(catalog[-4:], 'big')
        assert 0 < offset < len(catalog)-4 and (len(catalog)-4-offset) % 16 == 0
        assert all(s.encode() in catalog[:offset] for s in ('无线控制器', '在线 AP', '待收养', '设备识别', '能力档案', '设备分布', '恢复自动识别', '为什么 MAC 地址会变化？'))
    with tarfile.open(fileobj=io.BytesIO(package.extractfile('./control.tar.gz').read())) as archive:
        control = archive.extractfile('./control').read().decode().splitlines()
        assert 'Package: luci-i18n-tpac-zh-cn' in control and 'Architecture: all' in control
digest = hashlib.sha256(ipk.read_bytes()).hexdigest()
(out/'SHA256SUMS').write_text(f'{digest}  {ipk.name}\n')
print(ipk.name, digest)
