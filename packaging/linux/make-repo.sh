#!/bin/bash
# The indexes of packages.subtitld.org, for one release's .deb and .rpm:
#
#   bash packaging/linux/make-repo.sh TAG OUTDIR subtitld_*.deb subtitld-*.rpm
#
# Out come only small files, signed with the GPG key in the keyring (the
# first secret key, or REPO_GPG_KEY_ID): deb/ (a flat apt repository),
# rpm/repodata/, the public key and the source entries. The packages stay
# on GitHub: the indexes name them pool/TAG/<file>, which the server
# redirects to the release's download (nginx.conf). OUTDIR is the whole
# site, to rsync with --delete.
#
# Needs apt-ftparchive (apt-utils), createrepo_c and gpg.
set -euo pipefail

here=$(dirname "$(realpath "$0")")
tag=$1
out=$2
deb=$(realpath "$3")
rpm=$(realpath "$4")

# The tag goes into URLs as it is.
[[ $tag =~ ^[A-Za-z0-9._-]+$ ]] || { echo "tag '$tag': only letters, digits, . _ -" >&2; exit 1; }

key=${REPO_GPG_KEY_ID:-$(gpg --list-secret-keys --with-colons | awk -F: '$1 == "sec" {print $5; exit}')}
[ -n "$key" ] || { echo "no secret key to sign with" >&2; exit 1; }
gpgs=(gpg --batch --yes --local-user "$key")

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"
find "$out" -mindepth 1 -delete
mkdir -p "$out/deb" "$out/rpm" "$work/deb/pool/$tag" "$work/rpm/pool/$tag"
ln -s "$deb" "$work/deb/pool/$tag/"
ln -s "$rpm" "$work/rpm/pool/$tag/"

# apt: a flat repository (Suites: ./), its packages under pool/.
(
    cd "$work/deb"
    apt-ftparchive packages pool > "$out/deb/Packages"
    gzip -9kn "$out/deb/Packages"
    cd "$out/deb"
    apt-ftparchive \
        -o APT::FTPArchive::Release::Origin=Subtitld \
        -o APT::FTPArchive::Release::Label=Subtitld \
        -o APT::FTPArchive::Release::Suite=stable \
        -o APT::FTPArchive::Release::Architectures=amd64 \
        -o APT::FTPArchive::Release::Description="Subtitld, the subtitle editor" \
        release . > "$work/Release"
    mv "$work/Release" Release
    "${gpgs[@]}" --clearsign -o InRelease Release
    "${gpgs[@]}" --armor --detach-sign -o Release.gpg Release
)

# dnf and zypper: repodata/, its packages under pool/ as well.
createrepo_c --quiet --no-database --outputdir "$out/rpm" "$work/rpm"
"${gpgs[@]}" --armor --detach-sign -o "$out/rpm/repodata/repomd.xml.asc" "$out/rpm/repodata/repomd.xml"

gpg --armor --export "$key" > "$out/subtitld.asc"
cp "$here/subtitld.sources" "$here/subtitld.repo" "$here/index.html" "$out/"
find "$out" -type f | sort
