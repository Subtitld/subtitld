#!/bin/sh
# Builds the video engine's decoder (subtitld_video.c): for Linux, Haiku,
# macOS and Windows (MinGW's gcc, from Git's bash), whichever the compiler
# builds for.
#
#   packaging/video-engine/build.sh [OUTPUT]
#
# OUTPUT defaults to the library's place in a checkout run from source,
# src/subtitld/modules/video_engine/ (libsubtitldvideo.so, .dylib on macOS,
# subtitldvideo.dll on Windows): beside library.py, which looks for it
# there in every package too.
#
# It links to the FFmpeg that pkg-config finds; PKG_CONFIG_PATH picks
# another. For an FFmpeg with no .pc files (PySide6's own, or the one a
# package puts in its place), give its headers and the folder of its
# libraries, which are then linked to by file:
#
#   FFMPEG_INCLUDE=/path/to/ffmpeg-7.1/include FFMPEG_LIBDIR=.../PySide6/Qt/lib build.sh
#
# RPATH: where the library looks for its FFmpeg first when it is loaded
# ($ORIGIN, or @loader_path on macOS, is its own folder). A package that
# carries its own FFmpeg sets it, so that a system's FFmpeg of the same
# version is not taken for it:
#
#   RPATH='$ORIGIN/../../../PySide6/Qt/lib'
#
# DAV1D: dav1d, VideoLAN's AV1 decoder, built into the library, for an
# FFmpeg that decodes AV1 only with a GPU's help (PySide6's own, on Windows
# and macOS: SV_DAV1D in subtitld_video.c). The folder build_dav1d.py put it
# in (include/ and lib/libdav1d.a, which goes inside and shows none of its
# names outside the library: build_dav1d.py sees to that), or `pkg-config`
# for the system's own, to try it where FFmpeg has a decoder already:
#
#   DAV1D=packaging/video-engine/dist/dav1d
#
# CC picks the compiler (a cross compiler too: x86_64-w64-mingw32-gcc);
# CFLAGS and LDFLAGS are a distribution's own, as makepkg sets them. Left
# to itself it is built with -O3: the loops that work on a frame (the
# blur, a selection's soft edge) are then a fifth to a third faster than
# with -O2, the compiler taking several pixels at a time.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
cc=${CC:-cc}
machine=$($cc -dumpmachine)
case $machine in
    *mingw*|*windows*) target=windows name=subtitldvideo.dll pattern='%s-*.dll' ;;
    *darwin*) target=macos name=libsubtitldvideo.dylib pattern='lib%s.*.dylib' ;;
    *haiku*) target=haiku name=libsubtitldvideo.so pattern='lib%s.so.*' ;;
    *) target=linux name=libsubtitldvideo.so pattern='lib%s.so.*' ;;
esac
out=${1:-$here/../../src/subtitld/modules/video_engine/$name}

if [ -n "${FFMPEG_LIBDIR:-}" ]; then
    include=${FFMPEG_INCLUDE:?FFMPEG_INCLUDE goes with FFMPEG_LIBDIR}
    cflags="-I$include"
    libs=""
    for lib in avformat avcodec swscale swresample avutil; do
        # shellcheck disable=SC2059
        glob=$(printf "$pattern" $lib)
        found=
        # The shortest name of several (libavcodec.so.61 and .61.19.101 are one).
        # shellcheck disable=SC2231
        for file in "$FFMPEG_LIBDIR"/$glob; do
            if [ -e "$file" ]; then found=$file; break; fi
        done
        [ -n "$found" ] || { echo "no $lib library in $FFMPEG_LIBDIR" >&2; exit 1; }
        libs="$libs $found"
        if [ $lib = avcodec ]; then
            # The headers have to be this FFmpeg's: its structures change
            # from one major version to the next.
            major=$(sed -n 's/^#define LIBAVCODEC_VERSION_MAJOR *\([0-9]*\).*/\1/p' \
                "$include/libavcodec/version_major.h")
            case $(basename "$found") in
                *[.-]$major|*[.-]$major.*) ;;
                *) echo "$found is not libavcodec $major, which the headers in $include are for" >&2; exit 1 ;;
            esac
        fi
    done
else
    cflags=$(pkg-config --cflags libavformat libavcodec libswscale libswresample libavutil)
    libs=$(pkg-config --libs libavformat libavcodec libswscale libswresample libavutil)
fi

rpath=${RPATH:-}
case $target in
    windows)
        # MinGW's own libraries (its POSIX threads among them) inside, so
        # the library needs FFmpeg's and Windows' alone.
        flags="-shared -static -pthread" ;;
    macos)
        # For the oldest macOS PySide6's FFmpeg runs on, not this machine's.
        export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-12.0}"
        # Room in its header for PyInstaller to write the app's paths in.
        flags="-dynamiclib -install_name @rpath/$name -Wl,-headerpad_max_install_names"
        [ -z "$rpath" ] || flags="$flags -Wl,-rpath,$rpath" ;;
    haiku)
        # Threads are in Haiku's libroot.
        flags="-shared -fPIC"
        [ -z "$rpath" ] || flags="$flags -Wl,-rpath,$rpath -Wl,--disable-new-dtags" ;;
    linux)
        flags="-shared -fPIC -pthread"
        # Before LD_LIBRARY_PATH too (DT_RPATH, not DT_RUNPATH): a frozen
        # app and a snap both set that.
        [ -z "$rpath" ] || flags="$flags -Wl,-rpath,$rpath -Wl,--disable-new-dtags"
        # PySide6's FFmpeg needs Qt's stand-ins for OpenSSL and VA-API,
        # which the app has loaded by then (library.py): not looked for here.
        [ -z "${FFMPEG_LIBDIR:-}" ] || libs="$libs -Wl,--allow-shlib-undefined" ;;
esac

dav1d=${DAV1D:-}
if [ "$dav1d" = pkg-config ]; then
    cflags="$cflags -DSV_DAV1D $(pkg-config --cflags dav1d)"
    libs="$libs $(pkg-config --libs dav1d)"
elif [ -n "$dav1d" ]; then
    [ -e "$dav1d/lib/libdav1d.a" ] || { echo "no lib/libdav1d.a in $dav1d (build_dav1d.py makes it)" >&2; exit 1; }
    cflags="$cflags -DSV_DAV1D -I$dav1d/include"
    libs="$libs $dav1d/lib/libdav1d.a"
    case $target in
        windows|macos|haiku) ;;
        # What dav1d itself needs of the system; and its names kept inside
        # whoever built the archive (build_dav1d.py's has none to show).
        *) libs="$libs -Wl,--exclude-libs,libdav1d.a -lm -ldl" ;;
    esac
fi

mkdir -p "$(dirname "$out")"
# shellcheck disable=SC2086
$cc ${CFLAGS:--O3} -fvisibility=hidden -Wall -Wextra $flags \
    $cflags "$here/subtitld_video.c" -o "$out" ${LDFLAGS:-} $libs
echo "$out"
