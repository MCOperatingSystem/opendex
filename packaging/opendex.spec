Name:           opendex
Version:        %{?app_version}%{!?app_version:0.1.0}
Release:        1%{?dist}
Summary:        Find, preview and search all your 3D assets
License:        GPL-3.0-or-later
URL:            https://github.com/MCOperatingSystem/opendex
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  desktop-file-utils
Requires:       python3
Requires:       python3-pyqt6
Requires:       python3-pyqt6-webengine
Requires:       qt6-qtimageformats

%description
Point it at any messy folder. It puts texture maps that belong together into
one asset, draws previews of materials, models and HDRIs, searches instantly
and drags them into Blender with the material set up. Nothing gets moved.

%prep
%autosetup

%build

%install
packaging/install.sh %{buildroot} %{version}

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/opendex.desktop

%files
%license LICENSE
%doc README.md
%{_bindir}/opendex
%{_prefix}/lib/opendex/
%{_datadir}/applications/opendex.desktop
%{_datadir}/opendex/
