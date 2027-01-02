#!/usr/bin/env bash
# Builds one distribution package. Runs as root inside a clean container of that distribution
# (it installs the build tools):
#
#   packaging/build-package.sh deb|rpm|arch drstool-VERSION.tar.gz OUTDIR
#
# The tarball is the release's source tree (git archive --prefix=drstool-VERSION/ TAG); the
# packaging files are the ones next to this script.
set -euo pipefail
[[ $# -eq 3 && -f "$2" ]] || { echo "usage: $0 deb|rpm|arch SOURCE.tar.gz OUTDIR" >&2; exit 64; }
format=$1
source_tar=$(realpath -- "$2")
mkdir -p -- "$3"
out=$(realpath -- "$3")
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
version=$(basename -- "$source_tar" .tar.gz)
version=${version#drstool-}
[[ "$version" =~ ^[0-9]+(\.[0-9]+)+$ ]] || { echo "not a version: $version" >&2; exit 64; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

case "$format" in
deb)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q --no-install-recommends build-essential fakeroot
    tar -xzf "$source_tar" -C "$work"
    cd "$work/drstool-$version"
    rm -rf debian
    cp -r "$here/deb/debian" debian
    printf 'drstool (%s) unstable; urgency=medium\n\n  * Release %s.\n\n -- arabcian <51883378+arabcian@users.noreply.github.com>  %s\n' \
        "$version" "$version" "$(date -R)" > debian/changelog
    apt-get build-dep -y -q --no-install-recommends ./
    dpkg-buildpackage -us -uc -b
    cp ../*.deb "$out/"
    dpkg-deb -c ../*.deb | awk '{print $6}' | grep -E 'DRSTool\.py|bin/|\.so'   # where things landed
    ;;
rpm)
    . /etc/os-release
    define=(--define "drstool_version $version" --define "_topdir $work/rpm")
    if [[ "$ID" == fedora ]]; then
        dnf install -y -q rpm-build 'dnf-command(builddep)'
    else
        zypper --non-interactive --gpg-auto-import-keys refresh
        zypper --non-interactive install rpm-build python3-base
        flavor=python$(python3 -c 'import sys; print("%d%d" % sys.version_info[:2])')
        define+=(--define "pyflavor $flavor" --define "dist .opensuse.tumbleweed")
    fi
    mkdir -p "$work/rpm/SOURCES"
    cp -- "$source_tar" "$work/rpm/SOURCES/"
    if [[ "$ID" == fedora ]]; then
        dnf builddep -y -q "${define[@]}" "$here/rpm/drstool.spec"
    else
        mapfile -t needs < <(rpmspec -q --buildrequires "${define[@]}" "$here/rpm/drstool.spec")
        zypper --non-interactive install "${needs[@]}"
    fi
    rpmbuild -bb "${define[@]}" "$here/rpm/drstool.spec"
    cp "$work"/rpm/RPMS/*/*.rpm "$out/"
    ;;
arch)
    pacman -Syu --noconfirm --noprogressbar --needed base-devel
    sed "s/@VERSION@/$version/" "$here/arch-release/PKGBUILD" > "$work/PKGBUILD"
    cp -- "$source_tar" "$work/"
    # shellcheck disable=SC1091
    ( . "$work/PKGBUILD"; pacman -S --noconfirm --noprogressbar --needed "${depends[@]}" "${makedepends[@]}" )
    id builder >/dev/null 2>&1 || useradd -m builder          # makepkg refuses to run as root
    chown -R builder "$work"
    su builder -c "cd '$work' && makepkg --noconfirm"
    cp "$work"/*.pkg.tar.zst "$out/"
    ;;
*)
    echo "unknown format: $format" >&2; exit 64 ;;
esac
ls -l "$out"
