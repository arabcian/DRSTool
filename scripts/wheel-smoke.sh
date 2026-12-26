#!/usr/bin/env bash
# Installs the wheel into a clean environment and starts it: scripts/wheel-smoke.sh dist/drstool-*.whl
set -euo pipefail
[[ $# -eq 1 && -f "$1" ]] || { echo "usage: $0 WHEEL" >&2; exit 64; }
wheel=$(realpath -- "$1")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python3 -m venv "$work/venv"
"$work/venv/bin/pip" install --quiet "$wheel"
cd "$work"                                      # never import the source tree next to us
export HOME="$work/home" QT_QPA_PLATFORM=offscreen
unset XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME PYTHONPATH
mkdir -p "$HOME/.config/drstool"
echo '{"Smoke": {"env_vars": {"DXVK_HUD": "fps"}}}' > "$HOME/.config/drstool/profiles.json"
version=$("$work/venv/bin/drstool" --version)
echo "$version"
wheel_name=$(basename -- "$wheel")
[[ "$wheel_name" == "drstool-${version#DRSTool }-"* ]] \
    || { echo "wheel $wheel_name reports: $version" >&2; exit 1; }
"$work/venv/bin/drstool" --list-profiles | grep '^Smoke' >/dev/null || { echo 'profile not listed' >&2; exit 1; }
[[ "$("$work/venv/bin/drstool" --run Smoke -- printenv DXVK_HUD)" == fps ]] || { echo '--run failed' >&2; exit 1; }
echo 'wheel starts in a clean environment'
