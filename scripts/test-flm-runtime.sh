#!/usr/bin/env bash
# Runs the FLM layer under the real Vulkan loader: lavapipe (software Vulkan), Xvfb and vkcube.
#
#   scripts/test-flm-runtime.sh [OUTPUT_DIR]
#
# Checks that the loader finds the layer, that FLM_MODE=off leaves the frame rate alone and that
# FLM_TARGET_FPS=60 limits it. Logs, captures and result.json stay in OUTPUT_DIR (default: a new
# temporary folder). VRR and frame generation cannot be tested here.
#
# Needs: cmake, a C++20 compiler, Vulkan headers, vulkan-tools, a lavapipe ICD, xvfb and python3.
set -euo pipefail
project="$(cd -- "$(dirname -- "$0")/.." && pwd)"
out="${1:-$(mktemp -d)}"
mkdir -p "${out}"
work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT

for tool in cmake vkcube xvfb-run python3; do
  command -v "${tool}" >/dev/null || { echo "missing: ${tool}" >&2; exit 2; }
done
icd="${FLM_TEST_ICD:-$(find /usr/share/vulkan/icd.d /etc/vulkan/icd.d -name 'lvp_icd*.json' 2>/dev/null | sort | head -n 1)}"
[ -n "${icd}" ] || { echo 'no lavapipe ICD found (package mesa-vulkan-drivers)' >&2; exit 2; }

cmake -S "${project}/vk-flip-meter-main" -B "${work}/build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${work}/prefix" -DCMAKE_INSTALL_LIBDIR=lib -DFLM_NATIVE_BUILD=OFF >"${out}/build.log"
cmake --build "${work}/build" --parallel 2 >>"${out}/build.log"
cmake --install "${work}/build" >>"${out}/build.log"

# VK_DRIVER_FILES is the current name, VK_ICD_FILENAMES the one older loaders know.
export VK_DRIVER_FILES="${icd}" VK_ICD_FILENAMES="${icd}" XDG_DATA_HOME="${work}/prefix/share" XDG_CONFIG_HOME="${work}/config"
mkdir -p "${XDG_CONFIG_HOME}"
PYTHONPATH="${project}" xvfb-run -a -s '-screen 0 1280x800x24' python3 - "${out}" <<'PY'
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from drstool_core.frametime_csv import load_frametime_metrics

out = Path(sys.argv[1])
# FLM ignores swapchains smaller than 640x480; present mode 0 (IMMEDIATE) is not tied to a refresh rate.
CUBE = ['vkcube', '--width', '1000', '--height', '600', '--present_mode', '0', '--c']
SHORT, LONG = 60, 360
CAP_RANGE = (50.0, 62.0)
FREE_MIN = 90.0                 # an unlimited run must be clearly faster than the cap


def cube(name, frames, extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith('FLM_') and 'LAYER_cpu_flip_meter' not in k}
    env.update(extra)
    if 'FLM_LOG_LEVEL' in extra:
        env['FLM_CSV'] = str(out / f'{name}.csv')
    start = time.monotonic()
    run = subprocess.run([*CUBE, str(frames)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, timeout=60)
    seconds = time.monotonic() - start
    (out / f'{name}.log').write_text(run.stdout)
    if run.returncode:
        sys.exit(f'{name}: vkcube exited with {run.returncode}\n{run.stdout}')
    return seconds, run.stdout


def rate(name, extra):
    """Frame rate from two run lengths, so start-up and shutdown time cancel out."""
    short, _ = cube(f'{name}-short', SHORT, extra)
    long, log = cube(name, LONG, extra)
    return (LONG - SHORT) / max(long - short, 1e-6), log


on = {'ENABLE_LAYER_cpu_flip_meter': '1', 'FLM_LOG_LEVEL': 'INFO'}
failures = []
result = {}
for name, extra in (('no-layer', {}), ('off', {**on, 'FLM_MODE': 'off'}), ('cap60', {**on, 'FLM_TARGET_FPS': '60'})):
    fps, log = rate(name, extra)
    result[name] = {'fps': round(fps, 1), 'layer_loaded': '[FLM]' in log}
    if result[name]['layer_loaded'] != bool(extra):
        failures.append(f'{name}: layer loaded = {"[FLM]" in log}, expected {bool(extra)}')
    if name != 'cap60' and fps < FREE_MIN:
        failures.append(f'{name}: {fps:.1f} FPS without a cap, too slow to prove anything (needs {FREE_MIN:.0f})')
    capture = out / f'{name}.csv'
    if capture.is_file():       # only when the driver supports presentation timing; lavapipe on X11 may not
        try:
            median = load_frametime_metrics(str(capture))[1]['median_ms']
        except ValueError as ex:
            result[name]['capture'] = str(ex)
        else:
            result[name]['median_fps'] = round(1000 / median, 1)
fps = result['cap60'].get('median_fps', result['cap60']['fps'])
if not CAP_RANGE[0] <= fps <= CAP_RANGE[1]:
    failures.append(f'cap60: {fps:.1f} FPS, expected {CAP_RANGE[0]:.0f}-{CAP_RANGE[1]:.0f}')
result['failures'] = failures
(out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2))
sys.exit(1 if failures else 0)
PY
echo "FLM runtime check passed. Output: ${out}"
