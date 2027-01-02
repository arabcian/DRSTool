# Fedora and openSUSE Tumbleweed. Built by packaging/build-package.sh, which passes
# drstool_version (and, on openSUSE, pyflavor = python313 …).
Name:           drstool
Version:        %{drstool_version}
Release:        1%{?dist}
Summary:        dxvk-nvapi / NVIDIA DRS profile editor for Linux games
License:        MIT
URL:            https://github.com/arabcian/DRSTool
Source0:        %{name}-%{version}.tar.gz
ExclusiveArch:  x86_64

%if 0%{?suse_version}
%global py %{pyflavor}
BuildRequires:  %{py}-devel %{py}-pip %{py}-setuptools %{py}-wheel %{py}-build %{py}-installer
BuildRequires:  cmake gcc-c++ vulkan-devel
Requires:       %{py} %{py}-pyside6 %{py}-PyYAML %{py}-ruamel.yaml
Recommends:     %{py}-setproctitle libvulkan1
%else
BuildRequires:  python3-devel python3-setuptools python3-wheel python3-build python3-installer
BuildRequires:  cmake gcc-c++ vulkan-headers vulkan-loader-devel
Requires:       python3 >= 3.12
Requires:       python3-pyside6 python3-pyyaml python3-ruamel-yaml
Recommends:     python3-setproctitle vulkan-loader
%endif
Suggests:       polkit gamescope mangohud zstd

%global debug_package %{nil}

%description
Qt application that edits dxvk-nvapi DRS settings and Proton, DXVK, VKD3D and
gamescope variables. Includes the vk_flip_meter Vulkan frame-pacing layer.

%prep
%autosetup

%build
/usr/bin/python3 -m build --wheel --no-isolation
# CMake directly: the distributions' cmake macros differ, and the layer needs one fixed path.
CXXFLAGS="%{optflags}" cmake -B build-flm -S vk-flip-meter-main -DCMAKE_BUILD_TYPE=Release \
    -DFLM_NATIVE_BUILD=OFF -DCMAKE_INSTALL_PREFIX=%{_prefix} -DCMAKE_INSTALL_LIBDIR=%{_lib} \
    -DFLM_LIB_PATH=%{_libdir}/libvk_flip_meter.so
cmake --build build-flm

%install
/usr/bin/python3 -m installer --destdir=%{buildroot} dist/*.whl
DESTDIR=%{buildroot} cmake --install build-flm

%files
%license LICENSE
%doc DISCLAIMER.md
%{_bindir}/drstool
/usr/lib/python3*/site-packages/DRSTool.py
/usr/lib/python3*/site-packages/__pycache__/DRSTool.*
/usr/lib/python3*/site-packages/drstool_core/
/usr/lib/python3*/site-packages/drstool_gui/
/usr/lib/python3*/site-packages/drstool-%{version}.dist-info/
%{_libdir}/libvk_flip_meter.so
%{_datadir}/vulkan/implicit_layer.d/VkLayer_cpu_flip_meter.json
%{_datadir}/applications/drstool.desktop
%{_datadir}/icons/hicolor/512x512/apps/drstool.png
%{_datadir}/drstool/
