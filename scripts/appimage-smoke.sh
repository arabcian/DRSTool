#!/usr/bin/env bash
# Starts an AppImage and checks what it hands to other programs: scripts/appimage-smoke.sh FILE.AppImage
# Without FUSE (containers) the image unpacks itself for every start.
set -euo pipefail
[[ $# -eq 1 && -f "$1" ]] || { echo "usage: $0 FILE.AppImage" >&2; exit 64; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAILED: $*" >&2; exit 1; }
mkdir -p "$work/my apps"
image="$work/my apps/$(basename -- "$1")"             # a path with a space, as users have
cp -- "$1" "$image"
chmod +x "$image"
{ [[ -e /dev/fuse ]] && command -v fusermount3 fusermount >/dev/null; } || export APPIMAGE_EXTRACT_AND_RUN=1
echo "start: $([[ -n "${APPIMAGE_EXTRACT_AND_RUN:-}" ]] && echo unpacked || echo mounted with FUSE)"
export HOME="$work/home"
unset XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME
mkdir -p "$HOME/.config/drstool"
echo '{"Smoke": {"env_vars": {"DXVK_HUD": "fps"}}}' > "$HOME/.config/drstool/profiles.json"
echo '{"version": 1, "games": {"steam:42": {"profile": "Smoke"}}}' > "$HOME/.config/drstool/game_links.json"

"$image" --version
"$image" --list-profiles | grep '^Smoke' >/dev/null || fail 'profile not listed'

# What the game sees: the caller's environment, the profile, and nothing of the image.
env -i HOME="$HOME" PATH="$PATH" LD_LIBRARY_PATH=/opt/mine PYTHONPATH=/opt/py SteamAppId=42 \
    ${APPIMAGE_EXTRACT_AND_RUN:+APPIMAGE_EXTRACT_AND_RUN=1} "$image" --run @game -- env > "$work/env"
grep -qx 'DXVK_HUD=fps' "$work/env" || fail 'profile not applied'
grep -qx 'LD_LIBRARY_PATH=/opt/mine' "$work/env" || fail "the caller's LD_LIBRARY_PATH was lost"
grep -qx 'PYTHONPATH=/opt/py' "$work/env" || fail "the caller's PYTHONPATH was lost"
if grep -E '^(APPIMAGE|APPDIR|ARGV0|OWD|QT_|PYTHONHOME|SSL_CERT)|\.mount_|appimage_extracted' "$work/env"; then
    fail 'the game inherits the lines above'
fi

# The window: it has to stay open and print no error.
window() {   # PLATFORM COMMAND...
    local platform=$1 status=0; shift
    QT_QPA_PLATFORM=$platform timeout --kill-after=10 12 "$@" "$image" > "$work/log" 2>&1 || status=$?
    if [[ $status -ne 124 ]] || grep -qE 'Traceback|could not be loaded|error while loading' "$work/log"; then
        cat "$work/log" >&2
        fail "window on $platform (exit status $status)"
    fi
    echo "window stays open: $platform"
}
window offscreen
if command -v xvfb-run >/dev/null; then window xcb xvfb-run -a; fi
if command -v weston >/dev/null; then
    export XDG_RUNTIME_DIR="$work/run"
    mkdir -m 700 "$XDG_RUNTIME_DIR"
    # The headless weston of Ubuntu 26.04 sometimes crashes by itself. Only then the check starts again
    # with a new one; a window that fails while weston lives is a failure at once.
    for try in 1 2 3 4 5; do
        weston --backend=headless --socket="smoke$try" > "$work/weston.log" 2>&1 &
        weston=$!
        for _ in $(seq 50); do [[ -S "$XDG_RUNTIME_DIR/smoke$try" ]] && break; sleep 0.1; done
        result=0
        (WAYLAND_DISPLAY="smoke$try" window wayland) || result=$?
        sleep 1                                      # a crash that writes a core file takes a moment
        if kill "$weston" 2>/dev/null; then break; fi
        wait "$weston" || echo "weston ended by itself (exit status $?), attempt $try"
        result=1
    done
    [[ $result -eq 0 ]] || fail 'no window on wayland'
fi
# The sources that are built or installed as root are there, outside the image.
[[ -f "$HOME/.cache/drstool/appimage/vk-flip-meter-main/CMakeLists.txt" ]] || fail 'vk_flip_meter sources'
[[ -f "$HOME/.cache/drstool/appimage/lutris-game-tune-main/install.sh" ]] || fail 'lutris-game-tune sources'
echo 'the AppImage works here'
