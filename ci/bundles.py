"""Build reproducible bundles and deny incomplete tag releases."""
from pathlib import Path
import hashlib
import json
import zipfile
from components import LANG, DASH, ID, MAP, LOCK

LITE = ('tpac', 'luci-app-tpac', LANG)
STANDARD = LITE + (ID, DASH)
FULL = STANDARD + (MAP,)


def bundle(out, version, packages, tag):
    if tag and tag != 'v' + version.rsplit('-', 1)[0]:
        raise ValueError('Tag and main package version differ')
    tiers = {'Lite': LITE, 'Standard': STANDARD}
    if MAP in packages:
        tiers['Full'] = FULL
    elif tag:
        raise ValueError('Full release requires a pinned, installable floorplan IPK')
    else:
        print('Development only: Full pending floorplan IPK')
    if set(packages) != set(FULL if MAP in packages else STANDARD):
        raise ValueError('Incomplete or unexpected package set')
    assets = list(packages.values())
    for tier, names in tiers.items():
        path = out / f'TPAC-{version}-{tier}.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            for name in names:
                ipk = packages[name]
                archive.writestr(zipfile.ZipInfo(ipk.name), ipk.read_bytes())
        with zipfile.ZipFile(path) as archive:
            if archive.namelist() != [packages[n].name for n in names] or any(
                    archive.read(packages[n].name) != packages[n].read_bytes() for n in names):
                raise ValueError('Archive verification failed ' + tier)
        assets.append(path)
    manifest = out / 'components.json'
    manifest.write_text(json.dumps(dict(core=version, components=json.loads(LOCK.read_text()),
        bundles={tier:[packages[key].name for key in names] for tier,names in tiers.items()}),
        indent=2, sort_keys=True) + '\n')
    assets.append(manifest)
    (out / 'SHA256SUMS').write_text(''.join(
        hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.name + '\n' for path in sorted(assets)))
