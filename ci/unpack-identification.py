"""Verify and extract the pinned source archive without network access."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

root = Path(__file__).resolve().parent
pin = json.loads((root / 'identification.json').read_text())
archive = root / 'identification.zip'
if hashlib.sha256(archive.read_bytes()).hexdigest() != pin['sha256']:
    raise SystemExit('Identification archive checksum mismatch')
with zipfile.ZipFile(archive) as z:
    if z.comment.decode() != pin['commit']:
        raise SystemExit('Unexpected identification revision')
    dest = Path(sys.argv[1])
    dest.mkdir()
    for member in z.infolist():
        path = Path(z.extract(member, dest))
        if path.is_file():
            path.chmod(0o755 if (member.external_attr >> 16) & 0o111 else 0o644)
