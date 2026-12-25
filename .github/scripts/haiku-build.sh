#!/bin/bash
# Build Subtitld's Haiku package with haikuporter, together with the Python
# packages it needs that Haiku does not package yet (packaging/haiku).
#
#   haiku-build.sh <version> <source-tarball> [out-dir]
#
# Runs on Haiku x86_64, from the repository root: in CI inside the
# cross-platform-actions VM, locally in the same image under QEMU. The tarball
# is the source shaped like GitHub's tag archive (top directory
# "subtitld-<version>"), so no release is needed: the recipe is pointed at a
# copy served from localhost. Out come the packages, for hpkg.subtitld.org.
set -euo pipefail

VERSION=${1:?usage: haiku-build.sh <version> <source-tarball> [out-dir]}
TARBALL=$(realpath "${2:?usage: haiku-build.sh <version> <source-tarball> [out-dir]}")
OUT=$(realpath -m "${3:-haiku-out}")
SRC=$PWD
TREE=/boot/home/haikuports-subtitld
PORT=8099

# Over SSH (as in CI) the session lacks the desktop's environment; Python's
# ctypes on Haiku, for one, needs LIBRARY_PATH.
if [ -z "${LIBRARY_PATH:-}" ]; then
    set +u   # it reads variables it does not set
    . /boot/system/boot/SetupEnvironment
    set -u
fi

pkgman install -y haikuporter > /dev/null
# The image's gcc (13) beside the binutils haikuporter's dependencies bring
# (2.46): libdatachannel's CMake finds no working C++ compiler with the two.
# The current gcc, as a Haiku kept up to date has it.
pkgman update -y gcc binutils > /dev/null
gcc --version | head -1
# Subtitld's own repository, for QtWebEngine and its PySide6 modules, which
# the app requires and HaikuPorts does not carry. On GitHub's runners add-repo
# can stop at the repository's checksum ("Interrupted system call") with the
# repository already added but not its package list: refresh until it is there.
pkgman list-repos | grep -q 'hpkg\.subtitld\.org' ||
    pkgman add-repo https://hpkg.subtitld.org > /dev/null || true
for _ in 1 2 3 4 5; do
    [ -e /boot/system/cache/package-repositories/Subtitld ] && break
    pkgman refresh > /dev/null || sleep 5
done
[ -e /boot/system/cache/package-repositories/Subtitld ] ||
    { echo "hpkg.subtitld.org: no package list after 5 tries" >&2; exit 1; }

# A minimal ports tree: the recipes from this repository, nothing else.
# (A failed run can leave a chroot mounted in the old tree: move it aside.)
rm -rf "$TREE" 2>/dev/null || mv "$TREE" "$TREE.stale.$(date +%s)"
mkdir -p "$TREE/licenses" "$TREE/files"
cp -r "$SRC"/packaging/haiku/dev-python "$SRC"/packaging/haiku/media-video "$TREE/"
# OpenCV takes long to build: when hpkg.subtitld.org already serves this very
# version and revision, it is installed from there instead.
opencv=$(basename "$TREE"/dev-python/opencv_python_headless/*.recipe .recipe)
opencv=${opencv#opencv_python_headless-}-$(sed -n 's/^REVISION="\(.*\)"$/\1/p' "$TREE"/dev-python/opencv_python_headless/*.recipe)
if curl -sfIL -o /dev/null "https://hpkg.subtitld.org/packages/opencv_python_headless_python3.14-$opencv-x86_64.hpkg"; then
    echo "OpenCV $opencv: from hpkg.subtitld.org"
    rm -r "$TREE/dev-python/opencv_python_headless"
fi
# libdatachannel's patches, kept with its other builds (packaging/libdatachannel).
cp "$SRC"/packaging/libdatachannel/*.patch "$TREE/media-video/subtitld/additional-files/"
printf 'RecipeFormatVersion=1\nRepositoryFormatVersion=2\n' > "$TREE/FormatVersions"
cat > "$TREE/haikuports.conf" <<EOF
PACKAGER="Subtitld CI <subtitld@subtitld.org>"
TREE_PATH="$TREE"
TARGET_ARCHITECTURE="x86_64"
EOF

# The app's recipe, for this version and this source.
recipe=$TREE/media-video/subtitld/subtitld-$VERSION.recipe
mv "$TREE"/media-video/subtitld/subtitld-*.recipe "$recipe"
cp "$TARBALL" "$TREE/files/subtitld-$VERSION.tar.gz"
sum=$(sha256sum "$TARBALL" | cut -d' ' -f1)
sed -i -e "s|^SOURCE_URI=.*|SOURCE_URI=\"http://127.0.0.1:$PORT/subtitld-\$portVersion.tar.gz\"|" \
    -e "s|^CHECKSUM_SHA256=.*|CHECKSUM_SHA256=\"$sum\"|" "$recipe"

(cd "$TREE/files" && exec python3 -m http.server -b 127.0.0.1 $PORT > /dev/null 2>&1) &
server=$!
trap 'kill $server 2>/dev/null || true' EXIT

cd "$TREE"
haikuporter --config=haikuports.conf --lint
# Everything in the tree: the Python packages Haiku lacks, then the app. What
# the repositories do have is installed as needed.
haikuporter --config=haikuports.conf -y --no-source-packages --get-dependencies \
    $(ls "$TREE/dev-python") subtitld

# Install the lot as a user would, check the app's modules import with what
# the packages bring, and start it (headless: no screen or sound card here).
# (On a rerun, take out what the last run installed first: the same package
# file cannot be activated twice.)
installed=()
for p in "$TREE"/packages/*.hpkg; do
    p=$(basename "$p")
    [ -e "/boot/system/packages/$p" ] && installed+=("${p%%-[0-9]*}")
done
[ ${#installed[@]} -eq 0 ] || pkgman uninstall -y "${installed[@]}" > /dev/null
pkgman install -y "$TREE"/packages/*.hpkg > /dev/null
QT_QPA_PLATFORM=offscreen python3.14 -c "
from subtitld.interface import startscreen, productionscreen, top_bar
from subtitld.modules import audioengine, file_io
print('subtitld imports OK')
"
# OpenCV with all Subtitld asks of it: the bundled face model runs, and the
# classes the text detectors need are there.
QT_QPA_PLATFORM=offscreen python3.14 -c "
import cv2, numpy
from subtitld.modules.face_detection import FaceDetector
with FaceDetector() as detector:
    detector.detect(numpy.zeros((64, 64, 3), numpy.uint8))
assert cv2.dnn_TextDetectionModel_DB and cv2.MSER_create
assert cv2.CAP_FFMPEG in cv2.videoio_registry.getBackends()
print('OpenCV', cv2.__version__, 'OK')
"
# Live co-editing's libraries: Qt's websockets, and the bundled libdatachannel
# carrying data across a link.
QT_QPA_PLATFORM=offscreen python3.14 "$SRC/.github/scripts/collab-check.py"
command -v subtitld
# The application: Subtitld's script, with its signature (and so its icon)
# as Deskbar and Tracker see it.
app=/boot/system/apps/Subtitld
test -x "$app"
[ "$(catattr -d BEOS:APP_SIG "$app")" = application/x-vnd.qt6-Subtitld ]
catattr -d BEOS:ICON "$app" > /dev/null
# And start it as Deskbar would: it should still be running after 25 s.
QT_QPA_PLATFORM=offscreen bash "$SRC/.github/scripts/smoke.sh" 25 "$app"
# The preview's picture, by the video engine (video-check.sh): Haiku's FFmpeg,
# and the library the package built against it; the engine is the preview's
# player here by default (DEFAULT). Qt's player is looked at as well, and
# only reported: it was never checked on this runner.
PLAYERS=engine DEFAULT=engine bash "$SRC/.github/scripts/video-check.sh" /tmp/subtitld-clips subtitld
PLAYERS=qt bash "$SRC/.github/scripts/video-check.sh" /tmp/subtitld-clips subtitld ||
    echo "::warning::Qt's player showed no picture on this runner"

mkdir -p "$OUT"
cp "$TREE"/packages/*.hpkg "$OUT/"
ls -la "$OUT"
