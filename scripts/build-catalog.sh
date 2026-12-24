#!/bin/bash
# Writes drstool-catalog.json and its signature to a folder. The private key comes from
# $CATALOG_SIGNING_KEY; without it nothing is written. Used by .github/workflows/release.yml.
# How to make the key: docs/CATALOG_SIGNING.md
set -euo pipefail
out=${1:?usage: scripts/build-catalog.sh FOLDER}
out=$(cd "$out" && pwd)
cd "$(dirname "$0")/.."
if [ -z "${CATALOG_SIGNING_KEY:-}" ]; then
    echo "CATALOG_SIGNING_KEY is not set: no catalog package"
    exit 0
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
(umask 077; printf '%s\n' "$CATALOG_SIGNING_KEY" > "$tmp/key")
unset CATALOG_SIGNING_KEY
file=$out/drstool-catalog.json
python - "$file" <<'PY'
import sys
from pathlib import Path
from drstool_core import catalog_package
Path(sys.argv[1]).write_bytes(catalog_package.build())
PY
ssh-keygen -q -Y sign -f "$tmp/key" -n drstool-catalog "$file"
# A key that this source does not list would make a package that nobody can use.
python - "$file" <<'PY'
import sys
from pathlib import Path
from drstool_core import catalog_package
file = Path(sys.argv[1])
catalog_package.verify(file.read_bytes(), Path(f"{file}.sig").read_bytes())
print(f"{file.name}: signed, {file.stat().st_size // 1024} KiB")
PY
