#!/usr/bin/bash
# Builds Offline Wikipedia's .deb (Debian, Ubuntu) into out/.  Usage: build-deb.sh VERSION
set -euo pipefail
version=$1
root=$(mktemp -d)
chmod 755 "$root"
packaging/install.sh "$root" "$version"
install -Dm644 LICENSE "$root/usr/share/doc/offline-wiki/copyright"
mkdir -p "$root/DEBIAN"
cat > "$root/DEBIAN/control" <<CONTROL
Package: offline-wiki
Version: $version-1
Architecture: all
Maintainer: MC OS <noreply@github.com>
Depends: python3, python3-pyqt6, python3-pyqt6.qtwebengine, python3-zstandard
Recommends: python3-xapian
Section: education
Priority: optional
Homepage: https://github.com/MCOperatingSystem/OfflineWIki
Description: Read all of English Wikipedia with no internet
 Downloads English Wikipedia (Kiwix's packed .zim file, no pictures) once,
 then opens any article instantly with no internet: search by title or by
 words inside articles, follow links, random article.
CONTROL
mkdir -p out
dpkg-deb --root-owner-group --build "$root" "out/offline-wiki_${version}-1_all.deb"
rm -rf "$root"
