#!/bin/sh
# Builds the video engine's decoder (subtitld_video.c) for Linux.
#
#   packaging/video-engine/build.sh [OUTPUT]
#
# OUTPUT defaults to src/subtitld/modules/video_engine/libsubtitldvideo.so,
# where a checkout run from source finds it (library.py).
#
# It links to the FFmpeg that pkg-config finds; PKG_CONFIG_PATH picks
# another. For an FFmpeg with no .pc files (PySide6's own, in
# PySide6/Qt/lib), give its headers and its libraries:
#
#   FFMPEG_INCLUDE=/path/to/ffmpeg-7.1/include FFMPEG_LIBDIR=.../PySide6/Qt/lib build.sh
set -eu

here=$(cd "$(dirname "$0")" && pwd)
out=${1:-$here/../../src/subtitld/modules/video_engine/libsubtitldvideo.so}

if [ -n "${FFMPEG_LIBDIR:-}" ]; then
    cflags="-I${FFMPEG_INCLUDE:?FFMPEG_INCLUDE goes with FFMPEG_LIBDIR}"
    libs=""
    for name in avformat avcodec swscale swresample avutil; do
        found=$(ls "$FFMPEG_LIBDIR"/lib$name.so* 2>/dev/null | head -n 1)
        [ -n "$found" ] || { echo "no lib$name in $FFMPEG_LIBDIR" >&2; exit 1; }
        libs="$libs $found"
    done
    # PySide6's FFmpeg needs Qt's stand-ins for OpenSSL and VA-API, which
    # the app has loaded by then (library.py): not looked for here.
    libs="$libs -Wl,--allow-shlib-undefined"
else
    cflags=$(pkg-config --cflags libavformat libavcodec libswscale libswresample libavutil)
    libs=$(pkg-config --libs libavformat libavcodec libswscale libswresample libavutil)
fi

# shellcheck disable=SC2086
${CC:-cc} -O2 -fPIC -shared -pthread -fvisibility=hidden -Wall -Wextra \
    $cflags "$here/subtitld_video.c" -o "$out" $libs
echo "$out"
