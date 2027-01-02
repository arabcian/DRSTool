#!/usr/bin/env bash
# Installs a built package in a clean container and starts what it installed. Runs as root:
#
#   packaging/smoke-package.sh PACKAGE-FILE VERSION
#
# The package manager has to pull every dependency itself: nothing is installed by hand except
# the virtual X server for the window check.
set -euo pipefail
[[ $# -eq 2 && -f "$1" ]] || { echo "usage: $0 PACKAGE VERSION" >&2; exit 64; }
package=$(realpath -- "$1")
version=$2
fail() { echo "FAILED: $*" >&2; exit 1; }

case "$package" in
*.deb)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q "$package"          # with Recommends, as a user gets it
    apt-get install -y -q --no-install-recommends xvfb xauth
    remove=(apt-get remove -y -q drstool) ;;
*.rpm)
    . /etc/os-release
    if [[ "$ID" == fedora ]]; then
        dnf install -y -q "$package"
        dnf install -y -q xorg-x11-server-Xvfb xauth findutils
        remove=(dnf remove -y -q drstool)
    else
        zypper --non-interactive --gpg-auto-import-keys refresh
        zypper --non-interactive --no-gpg-checks install "$package"
        zypper --non-interactive install xvfb-run xauth
        remove=(zypper --non-interactive remove drstool)
    fi ;;
*.pkg.tar.zst)
    pacman -Syu --noconfirm --noprogressbar
    pacman -U --noconfirm --noprogressbar "$package"
    pacman -S --noconfirm --noprogressbar --needed xorg-server-xvfb xorg-xauth
    remove=(pacman -R --noconfirm drstool) ;;
*) fail "unknown package: $package" ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export HOME="$work/home"
unset XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME PYTHONPATH
mkdir -p "$HOME/.config/drstool"
echo '{"Smoke": {"env_vars": {"DXVK_HUD": "fps"}}}' > "$HOME/.config/drstool/profiles.json"

# /usr/sbin is a link to /usr/bin on Arch and Fedora and may come first in PATH.
[[ "$(realpath -- "$(command -v drstool)")" == /usr/bin/drstool ]] || fail 'drstool is not /usr/bin/drstool'
head -n1 /usr/bin/drstool | grep -q '^#!/usr/bin/python' || fail "interpreter: $(head -n1 /usr/bin/drstool)"
reported=$(drstool --version)
echo "$reported"
[[ "$reported" == "DRSTool $version" ]] || fail "expected DRSTool $version"
drstool --list-profiles | grep '^Smoke' >/dev/null || fail 'profile not listed'
[[ "$(drstool --run Smoke -- printenv DXVK_HUD)" == fps ]] || fail '--run'

# The window has to stay open and print no error.
window() {   # PLATFORM COMMAND...
    local platform=$1 status=0; shift
    QT_QPA_PLATFORM=$platform timeout --kill-after=10 12 "$@" drstool > "$work/log" 2>&1 || status=$?
    if [[ $status -ne 124 ]] || grep -qE 'Traceback|could not be loaded|error while loading' "$work/log"; then
        cat "$work/log" >&2
        fail "window on $platform (exit status $status)"
    fi
    echo "window stays open: $platform"
}
window offscreen
window xcb xvfb-run -a

# What the package put in place for the GUI and for Vulkan.
[[ -f /usr/share/applications/drstool.desktop ]] || fail 'no desktop entry'
[[ -f /usr/share/icons/hicolor/512x512/apps/drstool.png ]] || fail 'no icon'
[[ -f /usr/share/drstool/lutris-game-tune-main/install.sh ]] || fail 'no lutris-game-tune sources'
[[ -f /usr/share/drstool/vk-flip-meter-main/CMakeLists.txt ]] || fail 'no vk_flip_meter sources'
python3 - <<'PY'
import ctypes, json
path = "/usr/share/vulkan/implicit_layer.d/VkLayer_cpu_flip_meter.json"
library = json.load(open(path))["layer"]["library_path"]
ctypes.CDLL(library)          # the manifest points at a library that loads
print("vulkan layer loads:", library)
PY

"${remove[@]}" >/dev/null
[[ ! -e /usr/bin/drstool ]] || fail 'removal left /usr/bin/drstool'
echo "package works: $(basename -- "$package")"
