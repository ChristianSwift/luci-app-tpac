#!/bin/sh
# Import a reviewed, immutable source snapshot for offline CI.
set -eu
repo=${1:?provide the identification repository path}
rev=$(git -C "$repo" rev-parse --verify "${2:?provide a revision}^{commit}")
out=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git -C "$repo" archive --format=zip "$rev" > "$tmp/identification.zip"
python3 - "$tmp" "$rev" <<'PY'
import hashlib, json, sys, zipfile
from pathlib import Path
root = Path(sys.argv[1])
archive = root / 'identification.zip'
with zipfile.ZipFile(archive) as z:
    assert z.comment.decode() == sys.argv[2]
    for name in ('ci/build.sh', 'tpac-device-identification/Makefile', 'LICENSE'):
        z.getinfo(name)
pin = dict(repository='https://github.com/ChristianSwift/tpac-device-identification',
           commit=sys.argv[2], sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
(root / 'identification.json').write_text(json.dumps(pin, indent=2) + '\n')
PY
mv "$tmp"/identification.* "$out/"
