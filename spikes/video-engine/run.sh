#!/usr/bin/env bash
# Everything the spike measures, VIDEO_ENGINE_PLAN.md, M0.
#
#   spikes/video-engine/run.sh BUILD_FOLDER VIDEOS_FOLDER OUT_FOLDER
#
# BUILD_FOLDER holds libsubtitldvideo_c.so (see README.md), VIDEOS_FOLDER the
# test videos. Run on a machine doing nothing else: the numbers are of time.
set -euo pipefail
BUILD=$1; VIDEOS=$2; OUT=$3
HERE=$(cd "$(dirname "$0")" && pwd)
PYTHON=${PYTHON:-python3}
mkdir -p "$OUT"
for round in 1 2; do
  for lang in c; do
    "$PYTHON" "$HERE/bench.py" "$BUILD/libsubtitldvideo_$lang.so" "$VIDEOS" "$OUT/bench_${lang}_$round.json"
  done
done
# A weak machine, roughly: two cores.
for lang in c; do
  taskset -c 0,1 "$PYTHON" "$HERE/bench.py" "$BUILD/libsubtitldvideo_$lang.so" "$VIDEOS" "$OUT/bench_${lang}_2cores.json" 2
done
for video in long.mp4 p60.mp4 uhd.mp4; do
  "$PYTHON" "$HERE/gui_late.py" idle "$VIDEOS/$video" > "$OUT/gui_idle_$video.json"
  "$PYTHON" "$HERE/gui_late.py" qt "$VIDEOS/$video" > "$OUT/gui_qt_$video.json"
  for lang in c; do
    "$PYTHON" "$HERE/gui_late.py" engine "$VIDEOS/$video" "$BUILD/libsubtitldvideo_$lang.so" > "$OUT/gui_${lang}_$video.json"
  done
done
