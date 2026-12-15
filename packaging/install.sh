#!/usr/bin/bash
# Puts Offline Wikipedia's files under DESTDIR (shared by the .rpm, .deb and Arch builds).
#   install.sh DESTDIR VERSION
set -euo pipefail
dest=$1 version=$2
src=$(cd "$(dirname "$0")/.." && pwd)
install -Dm755 "$src/src/offline-wiki" "$dest/usr/bin/offline-wiki"
install -dm755 "$dest/usr/lib/offline-wiki/offline_wiki"
install -m644 "$src"/src/offline_wiki/*.py "$dest/usr/lib/offline-wiki/offline_wiki/"
install -Dm644 "$src/data/offline-wiki.desktop" "$dest/usr/share/applications/offline-wiki.desktop"
install -Dm644 "$src/data/offline-wiki-mime.xml" "$dest/usr/share/mime/packages/offline-wiki.xml"
install -dm755 "$dest/usr/share/offline-wiki"
echo "$version" > "$dest/usr/share/offline-wiki/version"
