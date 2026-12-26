# Performance: scrubbing, playback, and whether to replace the video engine

2026-12-17. Measured on the real Wayland window: a 120 s, 1920×1080, 25 fps
H.264 video with a keyframe every 10 s (x264 `-g 250 -bf 2`, as cameras and
screen recorders make them), 400 subtitles, Qt/PySide6 6.11.2, 24 cores.
A scrub is 300 real mouse moves sent to the timeline 8 ms apart, back and
forth over 40 s of video. The benchmark scripts live outside the repository.
The figures are from runs after the app had settled: the waveform and the
render-all pass in the first minute after opening slow everything down.

## What made scrubbing choppy

| | before | after |
|---|---|---|
| frames shown for 300 moves | 15 | 300 (one per move) |
| distinct frames a second | 1.5–2 | 42–45 (the rate the moves came at) |
| longest wait for a new frame | 0.8–1.6 s | 19–23 ms |
| GUI-thread CPU a move | ~20 ms | ~10 ms (the benchmark's own share included) |

1. **The player decodes from the keyframe before each place.** Every move of
   the playhead was a `QMediaPlayer.setPosition`. With keyframes 10 s apart,
   an exact frame is up to 250 frames of 1080p decoding (100–250 ms). Asked
   for a new place every few milliseconds, the player starts over each time
   and shows a frame now and then. This was most of the stutter.
2. **Each seek re-rendered the next half-minute of subtitles.**
   `setPosition` fires `positionChanged` synchronously, and
   `update_subtitle_layer` called `SubtitleRenderer.prefetch` on every call.
   That works out every cue's render job in the next 30 s: about 100 jobs,
   12 ms. It also ran on every position update during playback.
3. **Each move repainted the whole timeline**, every cue in view: about
   16 ms profiled (8 ms unprofiled).
4. **Every paint went through all the cues several times** to sort them by
   kind (`cue_kinds.kind_of`): a million calls over 300 moves.

## What changed

- **Scrub copy** (`modules/scrub_copy.py`). When a video opens, a small copy
  of it is made in the background: 360 lines, H.264, every frame a keyframe
  (`-g 1`), video only. FFmpeg runs at low priority (nice 10, 4 threads); a
  120 s 1080p video takes about 4 s. The copy is kept beside the proxies,
  keyed like them by path, size and time, and the copies kept are held under
  3 GB, least recently used going first. On the test pattern the copy is
  17 MB for 120 s; real footage will differ. `CONFIG['scrub_copies'] = False`
  turns it off (no UI).

  Where the FFmpeg in use has no x264 (2026-12-24: Haiku's has no H.264
  encoder at all, and the copy was never made there), the copy is MPEG-4
  part 2 instead, every frame a keyframe as well. `scrub_copy.encoder`
  asks FFmpeg once which it has. The quantiser is 4, the highest at which
  MPEG-4 keeps a block's mean exact: above it a flat colour comes out up
  to 4 levels off, which would show when the player's frame takes the
  copy's place. The detail is made three times coarser through the
  quantiser matrix instead. Against x264's copy, on 60 s of film footage:
  SSIM 0.947 against 0.921, 17.1 MB against 9.8 MB, the same frames at the
  same times, flat colours the same, and read as quickly (2 to 3 ms a
  frame at random with OpenCV, both). MJPEG was the other candidate: three
  to four times slower to read, and it needs a non-standard flag to keep
  limited range.
- **Scrubber** (`interface/scrub_frames.py`). Seeks while paused that come
  less than 0.25 s apart are a scrub. The scrubber takes them off the player.
  - With the copy: a thread reads the newest place asked for with OpenCV
    (2–3 ms a frame, the GIL released), at the size the preview draws it. The
    preview puts it on whole pixels: 0.24 ms, against 2.25 ms when Qt has
    to scale it while painting. The player's own frame is not painted under
    it.
  - When the hand rests for 140 ms, or the video is played or stepped, the
    player and the sound go to that place, exactly. Once that frame arrives,
    it replaces the copy's.
  - Without the copy (still being made, turned off, or no OpenCV): one
    player seek at a time. The next place is sent when a frame of the last
    one arrives, or after 0.3 s. That gives 7–8 frames a second instead
    of 2. Without OpenCV no copy is made either (`Scrubber._reads_copy`):
    nothing would read it. Haiku's package has OpenCV since #134, so the
    copy has its reader there too (the MPEG-4 copy not tried there yet).
  - The copy is turned into BT.601 by the same rule the preview uses to read
    the source's colours (`video_layers.picture_colors`) and tagged so. So
    the copy's frame and the player's look the same: checked pixel by pixel
    on untagged HD.
- **Prefetch half a second at a time**: the subtitles ahead are rendered
  again only once the playhead is 0.5 s on (or back), or the cues, style or
  size change. It is skipped during a scrub: the subtitle on screen is still
  rendered as it is drawn.
- **The timeline repaints two strips** when the playhead is dragged: where
  it was and where it is (`Timeline.update_playhead`). Its paint skips cues
  that are in neither strip, even though Qt hands both over as one event.
- **`cue_kinds.subtitles` and `of_kind`** read the cues' `kind` directly,
  falling back to `kind_of` for anything that is not a plain dict.

## Playback

The GUI thread was busy about 45 % of the time while playing, and stayed
there. Most of it is Qt painting and handing the window to the compositor,
which Python profiling cannot see; a native profiler (perf, py-spy
`--native`) is not allowed on this machine.

What could be measured: `QGraphicsVideoItem.paint` converted and
smooth-scaled each 1080p frame on the GUI thread, 3.4 ms of CPU and about
7 ms of wall time per frame. `interface/video_frames.py` now does this on a
thread of its own: OpenCV turns the frame's NV12 or YUV 4:2:0 planes into
an image the size drawn, by the frame's matrix and range. The preview just
puts it on screen.

Qt's own `toImage()` and `scaled()` were tried on that thread first. They
hold the GIL, and stalls on the GUI thread got worse (up to 80 ms). The
OpenCV version releases it.

- The GUI thread's lateness while playing (a 5 ms timer): p95 **14.6–14.9 ms
  before, 6.3–7.9 ms after**.
- Every frame is still made (88 of 88 in a 4 s check). The colours match
  Qt's GPU path: mean difference 1.15 levels, the largest at a one-pixel
  chroma edge.
- Without a GPU, Qt turns frames on the CPU by BT.601 limited, whatever
  their tags say. `video_frames.qt_reads_tags()` asks Qt once, with a
  tagged test frame, which way it does it here, and the worker does the
  same.
- Qt still draws the frames itself when:
  - the frame is a hardware frame, ten-bit, turned or mirrored (phone
    video);
  - OpenCV is missing;
  - no frame has been made yet (the first, or just after a resize).

## A frame that cannot be brought from the GPU

A hardware-decoded frame stays on the GPU until it is first mapped. After
every seek FFmpeg's H.264 decoder lets go of its hardware context and makes
a new one (`vaDestroyContext`, on a decoder thread). On VAAPI with Intel's
driver, a frame of the old context that is being brought down at that
moment is refused: `vaSyncSurface` fails and Qt prints "Error transferring
the data to system memory: -5". Scrubbing without the copy asked for it:
each frame that arrived sent the next seek while the worker was still
bringing it down. In a real window that was about 1 seek in 100.

Qt 6.11 does not recover (`QFFmpegVideoBuffer::map`): it keeps the empty
frame it had ready for the data, so every later map of that frame succeeds
with planes that are not there.

- Without a GPU path (offscreen, as the tests run) Qt's `toImage()` reads
  them and the process dies. `tests/test_scrubbing.py` segfaulted in 5 of
  30 runs; ten scrubs in a row (130 seeks), in 13 of 20.
- In a real window (Wayland, and X11) Qt's GPU path refuses the upload
  ("Invalid texture upload") and that frame comes out blank. No segfault
  in 28 runs of 130 seeks, but one of them froze for good: the failed map
  reports through Qt's message handler, which is Python's
  (`console.qt_message`), on the worker's thread with the frame's lock
  held, while the GUI thread waits inside Qt for that same lock with the
  GIL held.
- With software decoding (`QT_FFMPEG_DECODING_HW_DEVICE_TYPES=,`) none of
  it happens: 0 of 30 runs.

What the preview does about it (`video_frames.fetch`):

- The frame on screen is brought into memory before the player is sent
  anywhere (`PlayerWidget._hold_frame`), so it is there before the decoder
  is taken down. With that, the error did not come once: 0 in 20 runs
  offscreen, 20 on Wayland and 8 on X11 (before: in 13, 12 and 6 of them).
- A frame that still cannot be had is never handed to Qt to draw or to turn
  into an image. The frame before stays on screen until the next one comes.
  With the first measure switched off, 26 refused frames in 20 runs
  offscreen and no crash.
- Frames are mapped by one thread at a time, under a lock of our own, so
  the GUI thread never waits inside Qt for a frame the worker is mapping.

## Should we replace the video engine?

**No, not now.** The choppy scrubbing came from asking a long-GOP decoder
for exact frames many times a second, not from QMediaPlayer itself. Any
engine has that problem, mpv and libav included: an exact frame in a long
GOP means decoding from the keyframe. Editors solve it the same way it is
solved here: an intra-only proxy or scrub copy, with the exact frame
shown when the hand rests.

What replacing QMediaPlayer would cost:
- An own FFmpeg (libav) player through ctypes, as VIDEO_LAYERS_PLAN.md's
  "Later" section sketches:
  - demuxing, decoding and hardware decoding (VA-API, D3D11, VideoToolbox)
    per platform;
  - frame pacing against the audio engine's clock;
  - colour conversion, subtitle and HDR handling;
  - a build of libav for every package (AppImage, Flatpak, Snap, MSIX,
    macOS, Haiku).
  QMediaPlayer already does all of that through Qt's FFmpeg backend, and
  Subtitld already plays the sound through its own engine, so A/V start is
  already in our hands (`_start_picture`).
- mpv is out: the player is QMediaPlayer by decision. PyAV is out (the live
  co-editing decision).

What playback needs now is cheaper painting, and that is done above. Keep
QMediaPlayer, and keep the scrub copy as the frame server for scrubbing.

Revisit if one of these turns up:
- frame-exact stepping and seeking that QMediaPlayer cannot give
  (it sometimes lands one frame early, at the frame ending at the place);
- hardware-decoded frames, which `video_frames` hands back to Qt's own
  paint, becoming the norm and costing the GUI thread again;
- 4K or 8K playback on weak machines that the existing proxies do not
  cover.

The cheapest next step would be a small libav frame server for paused,
exact frames only: the scrub copy's reader, pointed at the original.
Playback would stay on QMediaPlayer.

## Left as they are

- **The transport bar** (`player_widgets` `paintEvent`) repaints with every
  position update, about 1 ms of path work each time. A cached background
  would cut that.
- **`_present_kinds` and the preview's per-paint cue filters** are still
  O(cues) each paint: about 0.5 ms at 400 cues. A cache keyed by the
  document's revision would make them free; there is no revision counter to
  key it by yet.
- **Face detection** (left panel, speakers) shares the GIL with OpenCV
  calls; it only runs while the speaker panel searches.
