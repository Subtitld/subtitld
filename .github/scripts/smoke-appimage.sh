#!/bin/bash
# Start the AppImage on a clean system: a bare container with only what any
# desktop has (graphics, fonts, X11, sound libraries), so that whatever the
# AppImage forgot to bundle shows up. Once on X11, once on Wayland.
#
#   docker run --rm -v "$PWD":/w -w /w ubuntu:24.04 \
#       bash .github/scripts/smoke-appimage.sh Subtitld-*.AppImage
#
# Works in Debian/Ubuntu (22.04 on), Fedora and openSUSE Tumbleweed images.
set -euo pipefail

appimage=$(realpath "$1")
here=$(dirname "$(realpath "$0")")

# The runtime in front of the image must not need libfuse2: current
# distributions no longer install it, and the AppImage would not open.
offset=$(APPIMAGE_EXTRACT_AND_RUN=1 "$appimage" --appimage-offset)
if head -c "$offset" "$appimage" | grep -aq 'libfuse\.so\.2'; then
    echo "::error::the AppImage's runtime needs libfuse2"
    exit 1
fi

if command -v apt-get > /dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    # Ubuntu 22.04's names, before 24.04 renamed them for 64-bit time.
    t64=t64
    apt-cache show libasound2t64 > /dev/null 2>&1 || t64=
    apt-get install -y -qq xvfb xauth libegl1 libgl1 libfontconfig1 libdbus-1-3 libx11-xcb1 \
        libxkbcommon0 libpulse0 libglib2.0-0$t64 libasound2$t64 weston > /dev/null
elif command -v zypper > /dev/null; then
    zypper --non-interactive --quiet install xvfb-run xauth Mesa-libEGL1 Mesa-libGL1 fontconfig \
        libdbus-1-3 libX11-xcb1 libxkbcommon0 libpulse0 libglib-2_0-0 libgthread-2_0-0 libasound2 \
        dejavu-fonts which findutils weston > /dev/null
else
    dnf install -y -q xorg-x11-server-Xvfb xorg-x11-xauth mesa-libEGL mesa-libGL fontconfig \
        dbus-libs libX11-xcb libxkbcommon pulseaudio-libs glib2 alsa-lib which weston > /dev/null
fi

# No sound card in a container: a null ALSA device stands in for one.
printf 'pcm.!default { type null }\nctl.!default { type hw card 0 }\n' > /etc/asound.conf
export HOME=/tmp/smoke XDG_CONFIG_HOME=/tmp/smoke/config XDG_DATA_HOME=/tmp/smoke/data \
    XDG_CACHE_HOME=/tmp/smoke/cache
mkdir -p "$HOME"

# No FUSE in a container either: run it extracted.
cd /tmp && "$appimage" --appimage-extract > /dev/null

# Live co-editing's libraries load only once a project is shared, after this test: check here that they are in
# and find what they need on a bare system.
for lib in libdatachannel.so libopus.so.0 PySide6/Qt/lib/libQt6WebSockets.so.6; do
    path=/tmp/squashfs-root/usr/bin/subtitld/_internal/$lib
    [ -f "$path" ] || { echo "::error::$lib is not in the AppImage"; exit 1; }
    if LD_LIBRARY_PATH=/tmp/squashfs-root/usr/bin/subtitld/_internal/PySide6/Qt/lib ldd "$path" | grep 'not found'; then
        echo "::error::$lib needs libraries a bare system lacks"
        exit 1
    fi
done
# No GTK of the build machine's: the system's GTK modules load into it and
# fail, and the file dialog aborts the app (issue #94, subtitld.spec).
for lib in PySide6/Qt/plugins/platformthemes/libqgtk3.so libgtk-3.so.0; do
    if [ -e "/tmp/squashfs-root/usr/bin/subtitld/_internal/$lib" ]; then
        echo "::error::$lib is in the AppImage"
        exit 1
    fi
done
# A 24-bit screen, as every desktop has: openSUSE's xvfb-run makes an 8-bit
# one by default (Debian's and Fedora's are 24-bit), where Qt has no image
# format for its windows and crashes on the first paint. And a fontconfig
# that cannot read the system's configuration is one the AppImage should not
# carry (subtitld.spec).
SMOKE_LOG=/tmp/smoke.log SMOKE_FAIL_ON='Fontconfig error' bash "$here/smoke.sh" 25 \
    xvfb-run -a -s '-screen 0 1280x1024x24' /tmp/squashfs-root/AppRun

# The video engine's library: in, and finding the AppImage's own FFmpeg
# (PySide6's place), not a system's of the same version.
internal=/tmp/squashfs-root/usr/bin/subtitld/_internal
engine=$internal/subtitld/modules/video_engine/libsubtitldvideo.so
[ -f "$engine" ] || { echo "::error::the video engine's library is not in the AppImage"; exit 1; }
while read -r name _ path _; do
    case $name in libav*|libsw*) ;; *) continue ;; esac
    if [ "$(dirname "$(realpath -m "$path")")" != "$(realpath "$internal/PySide6/Qt/lib")" ]; then
        echo "::error::the video engine's library takes $name from $path, outside the AppImage"
        exit 1
    fi
done < <(ldd "$engine")
# The preview's picture: a few seconds of AV1, the format of most YouTube
# downloads, which PySide6's own FFmpeg shows only with a GPU's help (none
# here), and of H.264, made with the AppImage's ffmpeg and played with both
# of the preview's players, Qt's and the video engine.
# The engine is the preview's player here by default (DEFAULT): this FFmpeg
# decodes AV1 by itself.
FFMPEG="env LD_LIBRARY_PATH=$internal $internal/ffmpeg" AV1=required DEFAULT=engine \
    bash "$here/video-check.sh" /tmp/clips /tmp/squashfs-root/AppRun

# And on Wayland, with weston as a headless desktop. A window Qt cannot make
# there leaves the app running, so its output is checked as well.
export XDG_RUNTIME_DIR=/tmp/smoke/run
mkdir -p -m 700 "$XDG_RUNTIME_DIR"
# Weston 9 (Ubuntu 22.04) names its backends by file.
backend=headless
weston --version | grep -q 'weston [0-9]\.' && backend=headless-backend.so
weston --backend=$backend --socket=wayland-1 --idle-time=0 > /tmp/weston.log 2>&1 &
for i in $(seq 40); do [ -S "$XDG_RUNTIME_DIR/wayland-1" ] && break; sleep 0.5; done
WAYLAND_DISPLAY=wayland-1 SMOKE_LOG=/tmp/smoke-wayland.log \
    SMOKE_FAIL_ON='Could not create a shell surface|Failed to load (client buffer|shell) integration|wl-shell. is a deprecated' \
    bash "$here/smoke.sh" 25 /tmp/squashfs-root/AppRun

# The subtitle renderer: QtWebEngine bundled, and its Chromium runs here.
template=$(find /tmp/squashfs-root -path '*/subtitld/themes/classic.html' | head -1)
SMOKE_RENDER_LOG=/tmp/smoke-render.log bash "$here/smoke-render.sh" "$template" /tmp/squashfs-root/AppRun
