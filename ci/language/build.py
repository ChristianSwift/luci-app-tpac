"""Build an architecture-independent OpenWrt 24.10 language package."""
import gzip
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

NAME = 'luci-i18n-tpac-zh-cn'
VERSION = '0.1.0-20'
SOURCE = Path(__file__).resolve().parent / 'po/zh_Hans/tpac.po'


def archive(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.GNU_FORMAT) as tar:
        for path, data in files.items():
            entry = tarfile.TarInfo('./' + path)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    compressed = io.BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode="wb", mtime=0, compresslevel=9) as stream:
        stream.write(buf.getvalue())
    return compressed.getvalue()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / 'tpac.zh-cn.lmo'
        subprocess.run([os.getenv('PO2LMO', 'po2lmo'), SOURCE, target], check=True)
        catalog = target.read_bytes()
    control = f"""Package: {NAME}
Version: {VERSION}
Architecture: all
Depends: luci-app-tpac, luci-i18n-base-zh-cn
Description: Simplified Chinese translations for TPAC
Installed-Size: {len(catalog)}
"""
    ipk = archive({
        'debian-binary': b'2.0\n',
        'data.tar.gz': archive({'usr/lib/lua/luci/i18n/tpac.zh-cn.lmo': catalog}),
        'control.tar.gz': archive({'control': control.encode()}),
    })
    output = Path(sys.argv[1] if len(sys.argv) > 1 else '.') / f'{NAME}_{VERSION}_all.ipk'
    output.write_bytes(ipk)
    print(output)


if __name__ == '__main__':
    main()
