#!/usr/bin/env bash
# Builds DRSTool-VERSION-x86_64.AppImage from a wheel: scripts/build-appimage.sh dist/drstool-*.whl [OUTDIR]
# Needs curl, objdump (binutils), mksquashfs (squashfs-tools) and the libxcb-* libraries below, from a system
# no newer than glibc 2.34/2.35: the release builds in an Ubuntu 22.04 container.
set -euo pipefail
[[ $# -ge 1 && -f "$1" ]] || { echo "usage: $0 WHEEL [OUTDIR]" >&2; exit 64; }
wheel=$(realpath -- "$1")
out=$(realpath -m -- "${2:-$(dirname -- "$wheel")}")
root=$(realpath -- "$(dirname -- "$0")/..")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# Pinned: a changed download stops the build.
python_url="https://github.com/astral-sh/python-build-standalone/releases/download/20260718/cpython-3.12.13%2B20260718-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
python_sha=5854aa6ec71cad00334d5065633c210b2e7feb40956767a59a91791cadcf0b79
runtime_url="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
runtime_sha=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
fetch() {   # URL SHA256 FILE
    curl -sSfL --retry 3 -o "$3" "$1"
    echo "$2  $3" | sha256sum -c --quiet -
}
fetch "$python_url" "$python_sha" "$work/python.tar.gz"
fetch "$runtime_url" "$runtime_sha" "$work/runtime"

app="$work/AppDir"
mkdir -p "$app"
tar -xzf "$work/python.tar.gz" -C "$work"
mv "$work/python" "$app/usr"                    # relocatable: finds its library from its own place
py="$app/usr/bin/python3"
"$py" -I -m pip install --quiet --no-compile --disable-pip-version-check -r "$root/packaging/appimage/requirements.txt"
"$py" -I -m pip install --quiet --no-compile --disable-pip-version-check --no-deps "$wheel"
version=$("$py" -I -c 'from drstool_core.version import VERSION; print(VERSION)')
cp "$root/drstool_launch.py" "$app/usr/bin/"
site=$("$py" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')

# DRSTool uses QtCore, QtGui and QtWidgets. Everything that only serves other modules goes.
qt="$site/PySide6"
find "$qt" -maxdepth 1 -type f \( -name '*.pyi' -o -name 'Qt*.so' -o ! -name '*.*' \) \
    ! -name 'QtCore.*' ! -name 'QtGui.*' ! -name 'QtWidgets.*' -delete
rm -rf "$qt"/{Qt/qml,Qt/metatypes,Qt/libexec,Qt/resources,Qt/lib/objects*,typesystems,include,glue,scripts,doc,QtAsyncio}
find "$qt/Qt/plugins" -mindepth 1 -maxdepth 1 -type d \
    ! -name platforms ! -name 'wayland-*' ! -name imageformats ! -name iconengines ! -name platformthemes \
    ! -name platforminputcontexts ! -name xcbglintegrations -exec rm -rf {} +
rm -rf "$qt"/Qt/plugins/wayland-graphics-integration-server
rm -f "$qt"/Qt/plugins/{platforms/libq{eglfs,linuxfb,minimalegl,vkkhrdisplay,vnc}.so,imageformats/libqpdf.so} \
    "$qt"/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so
find "$qt/Qt/translations" -type f ! -name 'qtbase_*' -delete

# Qt needs these for X11 and not every desktop has them. libxkbcommon and its X11 half must be one version.
for lib in libxcb-cursor.so.0 libxcb-icccm.so.4 libxcb-image.so.0 libxcb-keysyms.so.1 libxcb-render-util.so.0 \
           libxcb-util.so.1 libxcb-xkb.so.1 libxkbcommon.so.0 libxkbcommon-x11.so.0; do
    found=${XCB_LIBS:+$XCB_LIBS/$lib}             # folder with older copies than this system has
    [[ -n "$found" ]] || found=$(ldconfig -p | awk -v l="$lib" '$1 == l && /x86-64/ && !n++ { print $NF }')   # reads to the end: no SIGPIPE
    [[ -f "$found" ]] || { echo "missing on the build machine: $lib" >&2; exit 1; }
    cp -L "$found" "$qt/Qt/lib/$lib"
done
"$py" -I "$root/scripts/appimage_prune.py" "$qt"

rm -rf "$app"/usr/{include,share/man,lib/pkgconfig,lib/tcl*,lib/tk*,lib/itcl*,lib/thread*,lib/libtcl*,lib/libtk*} \
    "$app"/usr/lib/python3.*/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,config-*} "$site"/{pip,pip-*}
rm -f "$app"/usr/bin/{pip*,wheel*,idle*,pydoc*,2to3*,python*-config,pyside6-*,drstool} "$app"/usr/lib/python3.*/lib-dynload/{_tkinter,_crypt}*
"$py" -I -m compileall -q --invalidation-mode unchecked-hash -s "$app" "$app/usr/lib" >/dev/null || true   # the mount is read-only

install -m 755 "$root/packaging/appimage/AppRun" "$app/AppRun"
cp "$root/data/drstool.desktop" "$app/drstool.desktop"
cp "$root/assets/drstool.png" "$app/drstool.png"
ln -s drstool.png "$app/.DirIcon"
echo "X-AppImage-Version=$version" >> "$app/drstool.desktop"

mkdir -p "$out"
target="$out/DRSTool-$version-x86_64.AppImage"
mksquashfs "$app" "$work/image.squashfs" -root-owned -noappend -comp zstd -Xcompression-level 19 -no-progress -quiet
cat "$work/runtime" "$work/image.squashfs" > "$target"
chmod +x "$target"
du -h "$target"
