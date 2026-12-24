#!/usr/bin/env bash
# Reproduce all available checks on a Gentoo/other Linux build machine.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
echo '== Dependency check =='
python - <<'PY'
import importlib.util
import shutil
missing = []
for name in ('PySide6', 'yaml', 'ruamel', 'pytest', 'hypothesis'):
    ok = importlib.util.find_spec(name) is not None
    print(f'{name}: {"available" if ok else "MISSING"}')
    if not ok: missing.append(name)
for name in ('cmake', 'vulkaninfo'):
    print(f'{name}: {"available" if shutil.which(name) else "unavailable"}')
if missing:
    raise SystemExit('Missing Python dependencies (GUI, YAML round-trip, test runner): '
                     + ', '.join(missing))
PY
if [[ ! -f /usr/include/vulkan/vulkan.h && ! -f /usr/local/include/vulkan/vulkan.h ]]; then
    echo 'Vulkan SDK headers missing; full verification CANNOT pass' >&2
    exit 2
fi
echo '== Qt-free reproducible checks =='
bash scripts/verify-core.sh
echo '== Complete offscreen GUI and core suite (same command as CI) =='
# pytest, not unittest discover: it also collects the module-level test functions.
QT_QPA_PLATFORM=offscreen python -m pytest tests -q
echo '== Native FLM checks =='
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
c++ -std=c++20 -pthread tests/native/flm_timing.cpp -o "$work/flm-timing-test"
"$work/flm-timing-test"
bash scripts/test-flm-sanitizers.sh
echo 'Full build checks passed. GPU runtime validation is still a separate step.'
