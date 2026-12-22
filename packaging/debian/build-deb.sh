#!/usr/bin/bash
# Builds OpenDex's .deb (Debian, Ubuntu) into out/.  Usage: build-deb.sh VERSION
set -euo pipefail
version=$1
root=$(mktemp -d)
chmod 755 "$root"
packaging/install.sh "$root" "$version"
install -Dm644 LICENSE "$root/usr/share/doc/opendex/copyright"
mkdir -p "$root/DEBIAN"
cat > "$root/DEBIAN/control" <<CONTROL
Package: opendex
Version: $version-1
Architecture: all
Maintainer: MC OS <noreply@github.com>
Depends: python3, python3-pyqt6, python3-pyqt6.qtwebengine, qt6-image-formats-plugins, python3-zstandard
Section: graphics
Priority: optional
Homepage: https://github.com/MCOperatingSystem/opendex
Description: Find, preview and search all your 3D assets
 Point it at any messy folder. It puts texture maps that belong together into
 one asset, draws previews of materials, models and HDRIs, searches instantly
 and drags them into Blender with the material set up. Nothing gets moved.
CONTROL
mkdir -p out
dpkg-deb --root-owner-group --build "$root" "out/opendex_${version}-1_all.deb"
rm -rf "$root"
