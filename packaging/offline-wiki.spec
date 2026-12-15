Name:           offline-wiki
Version:        %{?app_version}%{!?app_version:0.1.0}
Release:        1%{?dist}
Summary:        Read all of English Wikipedia with no internet
License:        GPL-3.0-or-later
URL:            https://github.com/MCOperatingSystem/OfflineWIki
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  desktop-file-utils
Requires:       python3
Requires:       python3-pyqt6
Requires:       python3-pyqt6-webengine
Requires:       python3-zstandard
Recommends:     python3-xapian

%description
Downloads English Wikipedia (Kiwix's packed .zim file, no pictures) once, then
opens any article instantly with no internet: search by title or by words
inside articles, follow links, random article. Checks for newer copies.

%prep
%autosetup

%build

%install
packaging/install.sh %{buildroot} %{version}

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/offline-wiki.desktop

%files
%license LICENSE
%doc README.md
%{_bindir}/offline-wiki
%{_prefix}/lib/offline-wiki/
%{_datadir}/applications/offline-wiki.desktop
%{_datadir}/mime/packages/offline-wiki.xml
%{_datadir}/offline-wiki/
