#!/bin/bash
# Subtitld's .deb and .rpm, from the PyInstaller bundle build-appimage.sh
# made (dist/subtitld, its FFmpeg already swapped):
#
#   VERSION=26.12.19.1430 bash packaging/linux/build-packages.sh dist/subtitld [OUTDIR]
#
# RPM_SIGNING_KEY, the path of an armored private key, signs the .rpm (dnf
# checks it); NFPM_RPM_PASSPHRASE is its passphrase, if it has one.
set -euo pipefail

here=$(dirname "$(realpath "$0")")
ROOT=$(realpath "$here/../..")
bundle=$(realpath "$1")
export ROOT BUNDLE=$bundle
out=$(realpath "${2:-.}")
: "${VERSION:?VERSION is the build version}"
export VERSION RPM_SIGNING_KEY="${RPM_SIGNING_KEY:-}"

[ -x "$bundle/subtitld" ] || { echo "$bundle has no subtitld: not a PyInstaller bundle" >&2; exit 1; }

# nfpm, pinned.
NFPM_VERSION=2.49.2
NFPM_SHA256=494554fc9105c0bcea5c5e8e6cb9b4ac155ff5b22f27501c9e9e8d8803ca1c15
tools=$ROOT/build/tools
nfpm=$tools/nfpm-$NFPM_VERSION
if [ ! -x "$nfpm" ]; then
    mkdir -p "$tools"
    tarball=$tools/nfpm_${NFPM_VERSION}_Linux_x86_64.tar.gz
    wget -q -O "$tarball" \
        "https://github.com/goreleaser/nfpm/releases/download/v$NFPM_VERSION/nfpm_${NFPM_VERSION}_Linux_x86_64.tar.gz"
    echo "$NFPM_SHA256  $tarball" | sha256sum -c - > /dev/null
    tar -xzf "$tarball" -C "$tools" nfpm
    mv "$tools/nfpm" "$nfpm"
    rm "$tarball"
fi

# The newest glibc the bundle's programs and libraries ask for: the oldest
# system they run on. (objdump fails on the files that are not ELF.)
GLIBC=$(find "$bundle" -type f \( -name '*.so*' -o -perm -u+x \) -print0 \
        | { xargs -0 objdump -T 2>/dev/null || true; } | grep -o 'GLIBC_2\.[0-9]*' | sort -uV | tail -1)
export GLIBC=${GLIBC#GLIBC_}
[ -n "$GLIBC" ] || { echo "no glibc version found in $bundle" >&2; exit 1; }
echo "The bundle needs glibc $GLIBC"

export STAGE=$ROOT/build/linux-packages
rm -rf "$STAGE"
mkdir -p "$STAGE/files"
cp "$here/subtitld" "$STAGE/subtitld"
# The desktop's files, as a checkout has them but with the modes a package
# wants (a checkout's follow its umask).
cp -r "$ROOT"/flatpak/org.subtitld.Subtitld.{desktop,appdata.xml,mime.xml,thumbnailer} \
    "$ROOT/flatpak/icons/hicolor" "$ROOT"/src/subtitld/graphics/subtitld.{svg,png} \
    "$here"/subtitld.{sources,repo} "$STAGE/files/"
[ ! -f "$here/subtitld.asc" ] || cp "$here/subtitld.asc" "$STAGE/files/"
# The thumbnailer: standard library only (thumbnailer.py says why), so the
# system's Python runs it; isolated (-I), as it reads files of anyone's.
{ echo '#!/usr/bin/python3 -I'; cat "$ROOT/src/subtitld/thumbnailer.py"; } > "$STAGE/subtitld-thumbnailer"
find "$STAGE" -type d -exec chmod 755 {} +
find "$STAGE" -type f -exec chmod 644 {} +
chmod 755 "$STAGE/subtitld" "$STAGE/subtitld-thumbnailer"

config=$STAGE/nfpm.yaml
# nfpm expands variables in some fields only: all of them filled in here.
# shellcheck disable=SC2016  # envsubst's list of names, not to expand
envsubst '$VERSION $GLIBC $BUNDLE $STAGE $ROOT $RPM_SIGNING_KEY' < "$here/nfpm.yaml" > "$config"
# The file types' icons, files one by one: the folders are hicolor-icon-theme's.
for icon in "$STAGE"/files/hicolor/*/*/*; do
    printf '  - src: %s\n    dst: /usr/share/icons/%s\n' "$icon" "${icon#"$STAGE"/files/}" >> "$config"
done
# The repository (packages.subtitld.org) comes with the package, as with
# Chrome's and VS Code's: one installed by hand gets its updates. The same
# paths and contents as the repository's own instructions (README.md).
if [ -f "$STAGE/files/subtitld.asc" ]; then
    cat >> "$config" <<EOF
  - src: $STAGE/files/subtitld.asc
    dst: /usr/share/keyrings/subtitld.asc
    packager: deb
  - src: $STAGE/files/subtitld.sources
    dst: /etc/apt/sources.list.d/subtitld.sources
    type: config
    packager: deb
  - src: $STAGE/files/subtitld.repo
    dst: /etc/yum.repos.d/subtitld.repo
    type: config|noreplace
    packager: rpm
EOF
else
    echo "packaging/linux/subtitld.asc missing: the packages leave the repository out" >&2
fi

mkdir -p "$out"
for packager in deb rpm; do
    "$nfpm" package --config "$config" --packager "$packager" --target "$out"
done
ls -l "$out"/subtitld[_-]"$VERSION"*
