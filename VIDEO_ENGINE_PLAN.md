# Our own video engine

Planned 2026-12-24. This replaces QMediaPlayer for the preview's picture
with a player of our own on FFmpeg's libraries.

**Status:** on its own branch, not on master. M0 measured 2026-12-24
(`spikes/video-engine/README.md` for the numbers); the decoder is in C
(a Rust one measured the same and was dropped). M1 done the same day: the
engine plays the preview's picture behind `CONFIG['video_engine']`
(or `SUBTITLD_VIDEO_ENGINE=1` for one run), off unless set, on Linux, with
the library built by `packaging/video-engine/build.sh`. The layers are
still painted as before: the flashes are M2's.

It follows PERFORMANCE.md ("Should we replace the video engine?") and the
"Later: proxies and our own playback" section of VIDEO_LAYERS_PLAN.md.

## Why now

Playing a timeline with video layers, some frames show the original video
with a layer missing. The preview paints whatever QMediaPlayer delivers,
then asks each layer for its picture; a layer that is not ready is skipped
(`interface/video_layer_patches.py`, `PatchPainter.layers`). QMediaPlayer
decides when a frame is shown, so the preview cannot wait for a layer.

That could be patched in the current preview (prepare layers early, keep
the last whole picture). The user chose the engine instead (2026-12-24):
the flashes stay until milestone 2 here.

What the engine gives that patching does not:

- One place decides what a frame is: base picture and every layer, or
  nothing. A frame is never shown half made.
- Decoding ahead: the base video, the layers and Video elements are all
  ready before their time comes.
- Frame-exact seeking and stepping (QMediaPlayer sometimes lands a frame
  early).
- The ground for cutting and joining clips, which was always going to need
  it.

## What exists today

- **Sound is already ours.** `modules/audioengine.py` (PortAudio through
  sounddevice) plays the video's sound, dubs and stems, and
  `heard_position()` says what is being heard on the device's own clock.
  The picture already starts from it (`_start_picture`).
- **QMediaPlayer's use is small.** `interface/preview_panel.py` wraps it:
  `setSource`, `play`, `pause`, `setPosition`, `position`, `duration`,
  `metaData` (frame rate), `playbackState`, `mediaStatus`, `hasVideo`,
  `setPlaybackRate`, and frames from its video sink. Outside the wrapper it
  is touched in eight places: `playercontrols.py` (five), `scrub_frames.py`,
  `startscreen.py`, `left_panel_metadata.py`, `video_layer_region.py`,
  `motion_tracking.py`, `subtitldcc_live.py`, and `modules/video_check.py`
  (the packages' self-test). Five test files use QtMultimedia.
- **Work around it that would go:** `interface/video_frames.py` (frames
  converted off the GUI thread), the end-of-media pauses, the queued seek,
  `hand_sound_to_engine`, the cached last frame.
- **Qt plays the file's own sound** until the audio engine has it
  (`playercontrols.py`, then `hand_sound_to_engine`). The new engine has to
  cover that gap some other way (decision 5).
- **FFmpeg libraries already ship with every package**, for Qt:

  | package | libavcodec and friends |
  |---|---|
  | AppImage, deb, rpm, snap | our own 7.1.5 build with dav1d (`packaging/qt-ffmpeg`) |
  | Windows, macOS, pip | PySide6's own 7.1 |
  | Flatpak | the runtime's |
  | AUR, Haiku | the system's |

  The `ffmpeg` program is bundled as well, separately (8.x on Windows and
  macOS).
- **A small C file built per platform has a precedent:**
  `packaging/libdatachannel/opus-ctl.c`.

## Design

### Parts

1. **Decoder, in C** (`libsubtitldvideo`, a few hundred lines over
   libavformat, libavcodec, libswscale). It opens a file, seeks to an exact
   frame, decodes ahead on its own thread, and hands out frames already
   converted to BGRA at the size asked for. Python calls it through ctypes,
   which lets other threads run meanwhile. It uses only FFmpeg's stable
   calls, so one source builds against FFmpeg 6, 7 and 8.
2. **Clock.** While sound plays, the audio engine's `heard_position()`.
   With no sound device, a monotonic clock times the playback speed.
3. **Compositor, off the GUI thread.** For each frame number: the base
   picture, then each layer's picture, lowest first, into one image. It
   asks the layers through one function (frame → what to draw), the same
   one the preview uses now. A frame goes to the queue only when whole.
4. **Presenter, on the GUI thread.** A precise timer picks the queued frame
   the clock has reached and paints it. Subtitles and titles are still
   painted over it as now; they have their own renderer and cache.
5. **Sequence.** The engine plays a list of (file, in, out, at). Today the
   list has one entry. Cutting and joining later fills it; no UI for that
   here.

### Rules

- **Paused, stepping, scrubbing:** the frame shown is always exact and
  whole. Until it is ready, the last whole frame stays.
- **Playing, a layer is late:** the picture holds the last whole frame and
  the sound goes on (decision 2). Late frames are counted, so there is a
  number to judge by.
- **Frames are numbered,** not timed in milliseconds: frame = pts × rate,
  as `video_layers.frame_of` does. Variable-rate files keep their own pts.
- **Colours** follow `video_layers.picture_colors`, as renders and the
  scrub copy do, so patches still match the picture.
- **Software decoding first** (decision 3). The AppImage and snap already
  decode in software only; 4K and 8K have proxies.

### What it also has to do, because QMediaPlayer did

- Rotated and mirrored phone video; ten-bit video shown as eight-bit.
- Sound-only files: no decoder, the canvas is drawn (as now).
- A file whose picture cannot be decoded: `picture_unavailable_signal`.
- The end of the file: the last frame stays; no special pauses.
- Playback speed, the repeat loop, proxies, `subtitldcc_live`.
- Frame rate and metadata: from ffprobe, which the app already runs.
- FFmpeg's log messages kept out of the console (`modules/console.py`).
- `--video-check`: the packages' self-test goes through the engine.

## Milestones

**M0. Measure (no change to the app).** The decoder built on Linux, driven
by a script outside the repository. To pass:
- 1080p 25 and 60 fps, and 4K 30 fps, decoded and converted at the
  preview's size faster than they play, on this machine and one weak one;
- an exact seek in a 10 s GOP under 250 ms; a step back under 20 ms;
- every frame of three test files (long GOP, variable rate, B-frames)
  equal to FFmpeg's own, by number;
- the GUI thread's lateness while playing no worse than today's
  (p95 6–8 ms).
If compositing in Python holds the GUI thread, it moves into the C
library. If the numbers fail, the plan stops here.

*Measured 2026-12-24* (`spikes/video-engine/README.md`): every frame of
seven files equal to FFmpeg's (12,700 requests, none wrong); 1080p at
8–20 times its rate and 4K at 6–8; a step back under 2 ms; the GUI
thread's lateness 0.5–0.7 ms at the 95th while playing, compositing on a
Python thread. One target missed: the longest exact jump in a 10 s GOP is
235–330 ms (median 100 ms), a whole GOP decoded. Not done: a weak machine
(two cores stood in for one; 4K is at the edge there), and any platform
but Linux. C and Rust measured the same; C was kept.

**M1. The engine behind a switch.** `modules/video_engine/` with the same
calls `PlayerWidget` makes today, so QMediaPlayer and the engine are two
backends of one interface. `CONFIG['video_engine']`, no UI, off by default.
Base picture only; layers painted as now. The eight outside uses go
through `PlayerWidget`. Linux.

*Done 2026-12-24.* `modules/video_engine/`: `library.py` (the decoder
through ctypes) and `player.py` (`Player`, which answers QMediaPlayer's
calls as far as Subtitld makes them; the preview holds one or the other).
The presenter is a 4 ms timer on the GUI thread that asks the sound
engine where it is and puts out that frame. `tests/test_video_engine.py`
runs it through the real preview; `spikes/video-engine/preview_real.py`
in a real window with the sound device:

| 1080p, 8 s of playing | engine | QMediaPlayer |
|---|---|---|
| frames shown, 25 / 60 fps | 200 / 480, none twice, none late | 200 / 480 |
| picture behind the sound heard, median | 1–3 ms | 8 ms |
| GUI thread's lateness, 95th | 1.3–2.4 ms | 1.2–2.8 ms |
| a paused seek to its exact frame | 50–210 ms | 20–200 ms |
| the frame where it pauses | the playhead's | three frames on |

What M1 leaves, on the engine only (QMediaPlayer is as it was):
- **No sound until the sound engine has the file's** (a few seconds the
  first time a video is opened): decision 5's stream is not written. M3.
- **A rotated phone video is shown unturned.** M3.
- **The metadata panel** has only size, rate and length. M3.
- **The frame handed to others** (subtitld.cc's still, a speaker's face)
  is the preview's size, not the video's. M3.
- **Time's zero** is the file's start, as QMediaPlayer has it: in a file
  whose sound starts before its picture (most Matroska and transport
  streams with AAC), the first frame is 23 ms in. Kept the same on
  purpose; whether renders agree is worth a look in M3.
- **Two FFmpegs in one process** when the library is built against the
  system's (8.0) under pip's PySide6 (7.1): Qt still loads its own for the
  video item. It works (their symbols are versioned), and M4 builds the
  library against each package's own FFmpeg, which `library.py` already
  loads from PySide6's folder when it has to.
- `--video-check` still goes through QMediaPlayer. M4.

**M2. Whole frames.** The compositor. Layers prepared before they start
(patches read, Video elements opened, the loop point too). Video elements
decoded by the engine instead of an `ffmpeg` pipe. The hold rule and the
late counter. **The flashes end here.**

**M3. Everything else the player did.** Exact stepping; scrubbing through
the engine (it reads the scrub copy itself, so Haiku, which has no OpenCV,
gets fast scrubbing too); speed, repeat, proxies, sound-only, the cannot-
decode message, the end of the file, the list above.

**M4. Packages.** The library built and found in each: AppImage, deb, rpm,
snap, Flatpak, AUR, Windows (portable, installer, MSIX), macOS, Haiku.
Built and tried locally first (Docker, the Haiku VM), CI only for what
needs it. `--video-check` proves it in each.

**M5. On by default.** One release with the old player still behind the
switch. Then QMediaPlayer, `video_frames.py` and the workarounds go; if
nothing else uses it by then, QtMultimedia leaves the packages.

Not in this plan: hardware decoding, the UI for cutting and joining,
a Video element's sound, effects computed live from the picture, HDR tone
mapping.

## Decisions to make

1. **How FFmpeg is reached.** Recommended: the small C library above.
   Otherwise: the `ffmpeg` program through a pipe (nothing to build, as
   Video elements do now, but every seek starts a process and 4K copies
   are heavy), or ctypes straight onto FFmpeg's structures (nothing to
   build, breaks with each FFmpeg version).
2. **A late layer while playing.** Recommended: the picture holds, the
   sound goes on. Otherwise: picture and sound both wait.
3. **Hardware decoding.** Recommended: later, as its own work.
4. **Which FFmpeg.** Recommended: the one each package already carries for
   Qt, so there is no second copy. Once QtMultimedia goes (M5), those
   become ours to choose.
5. **Sound before the audio engine has it.** Recommended: the engine
   decodes the file's sound and feeds the audio engine as a stream until
   the extracted one is ready. Otherwise: silence until then.

## Risks and unknowns

- **Not checked yet:** which FFmpeg version the Flatpak runtime and Haiku
  have; where the headers and import libraries for PySide6's 7.1 come from
  on Windows and macOS (a build of our own, as `packaging/qt-ffmpeg`, may
  be needed there).
- **The GIL.** PERFORMANCE.md found Qt's image calls from a Python thread
  stall the GUI. The compositor must avoid them; M0 measures it.
- **Pacing.** A timer on the GUI thread is as late as the GUI thread is.
  Today's lateness is what M0 has to match.
- **Size of the work.** M2 and M4 are the large ones. M4 touches nine
  packages and has broken before on details (glibc, sonames, snap paths).
- **Two engines for a while.** Until M5 every preview change has to work
  on both.
