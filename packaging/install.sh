#!/usr/bin/bash
# Puts OpenDex's files under DESTDIR (shared by the .rpm, .deb and Arch builds).
#   install.sh DESTDIR VERSION
set -euo pipefail
dest=$1 version=$2
src=$(cd "$(dirname "$0")/.." && pwd)
lib=$dest/usr/lib/opendex
install -Dm755 "$src/src/opendex-app" "$dest/usr/bin/opendex"
install -dm755 "$lib/opendex/look" "$lib/blender/opendex_drop"
install -m644 "$src"/src/opendex/*.py "$lib/opendex/"
install -m644 "$src"/src/opendex/look/*.{py,json} "$lib/opendex/look/"
(cd "$src/src/opendex" && find web -type f -exec install -Dm644 {} "$lib/opendex/{}" \;)
install -m644 "$src"/blender/opendex_drop/{__init__.py,blender_manifest.toml} "$lib/blender/opendex_drop/"
install -Dm644 "$src/data/opendex.desktop" "$dest/usr/share/applications/opendex.desktop"
install -dm755 "$dest/usr/share/opendex"
echo "$version" > "$dest/usr/share/opendex/version"
