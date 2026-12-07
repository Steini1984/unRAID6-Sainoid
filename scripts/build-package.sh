#!/usr/bin/env bash
set -euo pipefail

revision=8d4abf14b2bf8d6b98fc8e163fa9895486e8cdeb
source_hash=5791aa0c1d34108cfa25fe7e1ab665f49095306a0371bf28499b8f92f917f12c
package=sanoid-2.3.0-x86_64-2.tgz
cd "$(dirname "$0")/.."
output="${1:-packages}"
mkdir -p -- "$output"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
umask 022
curl --location --fail --silent --show-error \
  "https://codeload.github.com/jimsalterjrs/sanoid/tar.gz/$revision" -o "$work/source.tar.gz"
printf '%s  %s\n' "$source_hash" "$work/source.tar.gz" | sha256sum --check

mkdir "$work/source" "$work/staging"
tar -xf "$work/source.tar.gz" --strip-components=1 -C "$work/source" \
  "sanoid-$revision/"{findoid,sanoid,sleepymutex,syncoid,sanoid.conf,sanoid.defaults.conf}
install -d -m 0755 "$work/staging/etc/sanoid" "$work/staging/usr/local/sbin"
for program in findoid sanoid sleepymutex syncoid; do
  install -m 0755 "$work/source/$program" "$work/staging/usr/local/sbin/$program"
done
for config in sanoid.conf sanoid.defaults.conf; do
  install -m 0644 "$work/source/$config" "$work/staging/etc/sanoid/$config.unraid-dist"
done

# Fixed format, path order, timestamps and numeric ownership.
LC_ALL=C tar --sort=name --format=ustar --mtime=@0 --owner=root:0 --group=root:0 \
  -C "$work/staging" -cf - etc usr | gzip -n > "$work/$package"
mv -- "$work/$package" "$output/$package"
(cd "$output" && md5sum -- "$package" > "$package.md5")
