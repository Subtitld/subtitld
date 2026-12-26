#!/bin/bash
# Install Subtitld's .deb or .rpm on a clean system and start it: a bare
# container in which the package manager brings in what the package says it
# needs, and nothing else (but the test's own tools), so that a dependency
# the package forgot shows up. Once on X11, once on Wayland.
#
#   docker run --rm -v "$PWD":/w -w /w ubuntu:22.04 \
#       bash .github/scripts/smoke-linux-package.sh subtitld_*_amd64.deb
#
# Works in Debian/Ubuntu, Fedora and openSUSE images. Without a package, it
# checks the Subtitld already installed (from the repository, say).
set -euo pipefail

here=$(dirname "$(realpath "$0")")
package=${1:+$(realpath "$1")}

if command -v apt-get > /dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    [ -z "$package" ] || apt-get install -y -qq "$package" > /dev/null
    apt-get install -y -qq xvfb xauth weston > /dev/null
elif command -v dnf > /dev/null; then
    # The package's signature: checked where the key is known (the
    # repository's test), not for a file the build just made.
    [ -z "$package" ] || dnf install -y -q --nogpgcheck "$package" > /dev/null
    dnf install -y -q xorg-x11-server-Xvfb xorg-x11-xauth weston which > /dev/null
else
    [ -z "$package" ] || zypper --non-interactive --no-gpg-checks --quiet install "$package" > /dev/null
    # Tumbleweed's fontconfig brings no fonts: the renderer would draw no text.
    zypper --non-interactive --quiet install xvfb-run weston which dejavu-fonts > /dev/null
fi

command -v subtitld > /dev/null || { echo "::error::no subtitld on PATH"; exit 1; }

# Live co-editing's libraries load only once a project is shared, after this
# test: what they need, checked here (as smoke-appimage.sh does).
internal=/opt/subtitld/_internal
for lib in libdatachannel.so libopus.so.0 PySide6/Qt/lib/libQt6WebSockets.so.6; do
    [ -f "$internal/$lib" ] || { echo "::error::$lib is not in the package"; exit 1; }
    if LD_LIBRARY_PATH=$internal/PySide6/Qt/lib ldd "$internal/$lib" | grep 'not found'; then
        echo "::error::$lib needs libraries the package does not bring"
        exit 1
    fi
done

# The video engine's library: in, and finding the package's own FFmpeg, not
# a system's of the same version.
engine=$internal/subtitld/modules/video_engine/libsubtitldvideo.so
[ -f "$engine" ] || { echo "::error::the video engine's library is not in the package"; exit 1; }
while read -r name _ path _; do
    case $name in libav*|libsw*) ;; *) continue ;; esac
    if [ "$(dirname "$(realpath -m "$path")")" != "$(realpath "$internal/PySide6/Qt/lib")" ]; then
        echo "::error::the video engine's library takes $name from $path, outside the package"
        exit 1
    fi
done < <(ldd "$engine")

# No sound card in a container: a null ALSA device stands in for one.
printf 'pcm.!default { type null }\nctl.!default { type hw card 0 }\n' > /etc/asound.conf
export HOME=/tmp/smoke XDG_CONFIG_HOME=/tmp/smoke/config XDG_DATA_HOME=/tmp/smoke/data \
    XDG_CACHE_HOME=/tmp/smoke/cache
mkdir -p "$HOME"

# A 24-bit screen: openSUSE's xvfb-run starts an 8-bit one, on which Qt 6
# cannot paint (and Subtitld crashes); a real X11 session has 24 bits.
SMOKE_LOG=/tmp/smoke.log bash "$here/smoke.sh" 25 xvfb-run -a -s '-screen 0 1280x1024x24' subtitld

export XDG_RUNTIME_DIR=/tmp/smoke/run
mkdir -p -m 700 "$XDG_RUNTIME_DIR"
# Weston before 11 (Ubuntu 22.04's 9, Debian 12's 10) names its backends by file.
backend=headless
[ "$(weston --version | grep -o '[0-9]*' | head -1)" -ge 11 ] || backend=headless-backend.so
weston --backend=$backend --socket=wayland-1 --idle-time=0 > /tmp/weston.log 2>&1 &
for i in $(seq 40); do [ -S "$XDG_RUNTIME_DIR/wayland-1" ] && break; sleep 0.5; done
WAYLAND_DISPLAY=wayland-1 SMOKE_LOG=/tmp/smoke-wayland.log \
    SMOKE_FAIL_ON='Could not create a shell surface|Failed to load (client buffer|shell) integration|wl-shell. is a deprecated' \
    bash "$here/smoke.sh" 25 subtitld

# The preview's picture, AV1 and H.264, with both of its players (video-check.sh).
# The engine is the preview's player here by default (DEFAULT).
FFMPEG="env LD_LIBRARY_PATH=$internal $internal/ffmpeg" AV1=required DEFAULT=engine \
    bash "$here/video-check.sh" /tmp/clips subtitld

template=/opt/subtitld/_internal/subtitld/themes/classic.html
SMOKE_RENDER_LOG=/tmp/smoke-render.log bash "$here/smoke-render.sh" "$template" subtitld

# The file manager's thumbnail of a project: the system's Python runs
# subtitld-thumbnailer, as the file manager would.
python3 - <<'EOF'
import zipfile
png = b'\x89PNG\r\n\x1a\n' + b'\0' * 32
with zipfile.ZipFile('/tmp/project.usfx', 'w') as bundle:
    bundle.writestr('thumbnail.png', png)
EOF
grep -q '^Exec=subtitld-thumbnailer ' /usr/share/thumbnailers/org.subtitld.Subtitld.thumbnailer
subtitld-thumbnailer /tmp/project.usfx /tmp/project.png 256
python3 -c 'import sys, zipfile; sys.exit(open("/tmp/project.png", "rb").read() != zipfile.ZipFile("/tmp/project.usfx").read("thumbnail.png"))' \
    || { echo "::error::subtitld-thumbnailer did not hand out the project's picture"; exit 1; }
echo "Thumbnailer: OK"
