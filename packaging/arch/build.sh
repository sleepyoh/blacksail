#!/bin/sh
# Pack the source tree into the tarball the PKGBUILD expects, update pkgver and the
# checksum, then run makepkg with any arguments given (e.g. ./build.sh -s).
# With no arguments it stops after the tarball, so you can run makepkg yourself.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
name=blacksail
ver=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$root/pyproject.toml" | head -n1)
[ -n "$ver" ] || { echo "can't read version from pyproject.toml" >&2; exit 1; }

tarball="$here/$name-$ver.tar.gz"
tar -C "$root" -czf "$tarball" \
  --exclude=.venv --exclude=.git --exclude=dist --exclude=build \
  --exclude='*.egg-info' --exclude=__pycache__ --exclude=.pytest_cache \
  --exclude='packaging/arch/*.tar.*' --exclude=packaging/arch/src \
  --exclude=packaging/arch/pkg \
  --transform "s,^\.,$name-$ver," .

sum=$(sha256sum "$tarball" | cut -d' ' -f1)
sed -i -e "s/^pkgver=.*/pkgver=$ver/" \
       -e "s/^sha256sums=.*/sha256sums=('$sum')  # build.sh fills this in/" "$here/PKGBUILD"
echo "packed $tarball"

if [ "$#" -gt 0 ]; then
  cd "$here" && exec makepkg -f "$@"
fi
echo "next: cd $here && makepkg -s   (or ./build.sh -s)"
