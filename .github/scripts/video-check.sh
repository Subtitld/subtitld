#!/bin/bash
# The preview's picture in a package: a few seconds of AV1, the format of
# most YouTube downloads, and of H.264, made with the package's own ffmpeg
# and played by its Subtitld with both of the preview's players, Qt's and
# Subtitld's own video engine (subtitld --video-check, modules/video_check.py).
#
#   FFMPEG='ffmpeg' video-check.sh DIR SUBTITLD...
#
# DIR is where the clips go, somewhere the package's programs can write and
# read; SUBTITLD is the command that starts it. FFMPEG is the command of
# its ffmpeg (several words are fine). Where that ffmpeg writes no H.264
# (Haiku's), VP9 or MPEG-4 stands in for it. AV1=required fails where that ffmpeg
# cannot write AV1; otherwise the check goes on with H.264 alone, as it does
# with AV1=skip: where the FFmpeg is PySide6's own (Windows, macOS), Qt's
# player decodes AV1 only with a GPU's help, which a build machine has not
# (the engine's library has dav1d inside there, and needs none).
# Off-screen, unless QT_QPA_PLATFORM says another. PLAYERS=qt or
# PLAYERS=engine checks the one player alone. DEFAULT=engine or DEFAULT=qt
# says which of the two the preview is expected to have in this package
# when nothing is asked (modules/video_engine), and fails on the other.
set -euo pipefail

dir=$1
shift
# shellcheck disable=SC2206
ffmpeg=(${FFMPEG:-ffmpeg})
mkdir -p "$dir"

# The first of the encoders that this ffmpeg has.
encoders=$("${ffmpeg[@]}" -hide_banner -encoders 2> /dev/null)
encoder() {
    local name
    for name in "$@"; do
        if grep -qw "$name" <<< "$encoders"; then echo "$name"; return; fi
    done
}
clip() {
    "${ffmpeg[@]}" -hide_banner -loglevel error -y -f lavfi -i testsrc2=size=320x180:rate=25 -t 4 "$@"
}

clips=()
av1=$(encoder libaom-av1 libsvtav1)
[ "${AV1:-}" != skip ] || av1=skipped
case $av1 in
    libaom-av1) clip -c:v libaom-av1 -cpu-used 8 -row-mt 1 "$dir/av1.mkv"; clips+=("$dir/av1.mkv") ;;
    libsvtav1) clip -c:v libsvtav1 -preset 10 "$dir/av1.mkv"; clips+=("$dir/av1.mkv") ;;
    skipped) ;;
    *)
        if [ "${AV1:-}" = required ]; then
            echo "::error::this ffmpeg writes no AV1 to check with"
            exit 1
        fi
        echo "This ffmpeg writes no AV1: H.264 alone." ;;
esac
case $(encoder libx264 libopenh264 libvpx-vp9 mpeg4) in
    libx264) clip -c:v libx264 -pix_fmt yuv420p "$dir/h264.mp4"; clips+=("$dir/h264.mp4") ;;
    libopenh264) clip -c:v libopenh264 -pix_fmt yuv420p "$dir/h264.mp4"; clips+=("$dir/h264.mp4") ;;
    libvpx-vp9)
        echo "This ffmpeg writes no H.264: VP9 in its place."
        clip -c:v libvpx-vp9 -deadline realtime -cpu-used 8 "$dir/vp9.webm"; clips+=("$dir/vp9.webm") ;;
    mpeg4)
        echo "This ffmpeg writes no H.264: MPEG-4 in its place."
        clip -c:v mpeg4 "$dir/mpeg4.mp4"; clips+=("$dir/mpeg4.mp4") ;;
    *) echo "::error::this ffmpeg writes no video to check with"; exit 1 ;;
esac

export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"
# shellcheck disable=SC2086
"$@" --video-check ${PLAYERS:-} "${clips[@]}" 2>&1 | tee "$dir/video-check.log"

case ${DEFAULT:-} in
    engine) expected="the preview's player here: the video engine" ;;
    qt) expected="the preview's player here: Qt's" ;;
    *) exit 0 ;;
esac
grep -q "^$expected" "$dir/video-check.log" ||
    { echo "::error::this package's preview was expected to say: $expected"; exit 1; }
