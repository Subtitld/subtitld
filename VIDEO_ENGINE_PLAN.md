# Our own video engine

Planned 2026-12-24. This replaces QMediaPlayer for the preview's picture
with a player of our own on FFmpeg's libraries.

**Status:** on its own branch, not on master. M0 measured 2026-12-24
(`spikes/video-engine/README.md` for the numbers); the decoder is in C
(a Rust one measured the same and was dropped). M1 done the same day: the
engine plays the preview's picture behind `CONFIG['video_engine']`
(or `SUBTITLD_VIDEO_ENGINE=1` for one run), off unless set, on Linux, with
the library built by `packaging/video-engine/build.sh`. M2 done
2026-12-24: on the engine the video layers are part of the frame, and a
frame is put out only when every one of them is on it. M3 done
2026-12-24: on the engine the preview does the rest of what it did on
QMediaPlayer (a dragged playhead, a sound file's canvas, the file's own
sound, video held upright, what the file says of itself, the frame for
others). Not pushed.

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
   (As built in M2: what a frame's layers are is asked on the GUI thread,
   where they are drawn and kept as before; the pixels are put together
   on the compositor's thread, in C.)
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

*Done 2026-12-24.* On the engine a frame is the video's picture with its
layers on it, made on a thread of its own, and the preview shows only
whole frames:

- `interface/video_layer_patches.py`: `PatchPainter.plan(frame)` answers
  for a frame *number* with every layer's picture and whether any is still
  on its way (`pending`), and `prepare` has the layers that start within a
  second read ahead (patches, a Video's file opened and its first frames
  decoded, an Image decoded; at a repeat loop, those at the loop's start).
  A plan goes by frames as renders and exports do (`frame_range`).
- `modules/video_engine/compositor.py`: the decoder's only reader. Base
  frame and layers put together in C (`sv_blend_scaled`, Python's lock let
  go), six frames ahead of the clock.
- `player.py`: the hold rule. Playing, a frame whose layers are not here
  is not shown: the last whole one stays, the clock and the sound go on,
  `late` counts the frames and `held_ms` the time. Paused, the frame of
  the place is shown once whole. A layer that never comes is given up on
  after 3 s (`gave_up`), so a broken file cannot freeze the picture.
- Video elements are decoded by the engine's decoder (the `fps` filter's
  choice of frame kept, bicubic, the `ffmpeg` program's colours); the
  program still reads what the decoder cannot (VP9 with alpha where the
  FFmpeg linked has no libvpx, as PySide6's; a rotated file; GIF and WebP
  as before).
- The library: pictures with alpha come premultiplied; `sv_open_with`
  (a decoder by name, whose colours); `sv_blend_scaled`.

`tests/test_video_engine_layers.py` plays three layers (from a render,
live, a looping Video) through the real preview and looks at every frame
put out: each layer on it from its first frame to its last, and its very
frame. It holds the store's reads at a gate to prove the hold rule, and
compares the blend with Qt's and the element's frames with the program's.
It passes on FFmpeg 8.0 (the system's) and on PySide6's 7.1.
`spikes/video-engine/preview_layers.py` does it in a real window, with
the sound device, on either player (a 1080p file shown at 720p; eight
layers of half a second from renders, an Image, a looping Video; 9 s
played, 163 frames with layers), on a quiet machine and on one busy with
other work:

| | engine | QMediaPlayer |
|---|---|---|
| frames with a layer missing, or a Video's frame not its own: quiet | 0, 0, 0 | 2 |
| the same, busy | 0 in each of 8 runs | 4, 5, 7 |
| frames shown of 225: quiet / busy | 218–220 / 194–220 | 220 / 176–192 |
| frames late (held): quiet / busy | 0–2 (3–9 ms) / 0–1 (2–18 ms) | does not wait |
| GUI thread's lateness, 95th, quiet | 0.7–1.4 ms | 0.6–6.8 ms |
| memory after the layers | 715–725 MB | 555–560 MB |

(QMediaPlayer's counts are with its window on screen. Wayland does not
repaint a covered window, so the script asks at each frame what the paint
would; covered, 11 to 16 frames are missing a layer, which nobody sees.)

The whole app on the engine, three layers, 7 s played three times: no
frame with a layer missing, one or two passed over, one late.

The engine's memory: the decoder's frames ahead and behind (20), the
whole frames kept (12), what is laid over the frames about to show. The
patches read are kept within 256 MB (`ENGINE_PATCH_BYTES`), not by count
alone: a patch can be the whole picture.

Three defects found on the way, the first two in the app as it is:

- **A patch read between two looks was taken for none.** The preview
  asked for a frame's patch (not here yet), then whether it had been read
  (yes, meanwhile), and drew the frame without it. One look now
  (`_look`). The old preview had this too: one of the flashes.
- **A layer that starts between two frames** starts a frame late in the
  preview, and where two layers meet there one frame has neither: the
  preview goes by the frame's time, a render by `frame_range` (the frame
  nearest the layer's start), so the first layer's render is over and the
  next one's time not begun. On the engine a plan goes by frames, as the
  render and the export do; `PatchPainter.layers`, which QMediaPlayer's
  preview uses, still goes by time.
- **M1's decoder kept every frame since the last seek** (560–670 MB at
  720p after a few hundred frames). It lets go of the ones behind now
  (245 MB). And a file kept as RGB had its colours shifted when scaled.

Seen on the way, in QMediaPlayer's preview and not looked into:
`tests/test_scrubbing.py` ends in a segmentation fault now and then, in
Qt's own `QGraphicsVideoItem.paint`, in the part where the player itself
is sent each place ("without the copy"): 3 of 14 runs on master's code,
5 of 14 on this branch's, two at a time. The engine's library is not
loaded there.

What M2 leaves, on the engine:
- **While the playhead is dragged** (the scrub copy's frame shows) **and
  on a sound-only file** (the canvas), layers are painted as before, at
  paint time. M3, with scrubbing through the engine.
- **Decoding a patch holds Python's lock** (2–9 ms each, Qt's PNG reader):
  on a busy machine, when a layer starts, a burst of them stopped the GUI
  thread 30–60 ms and a frame or two were passed over (none is shown
  without its layer); on a quiet one nothing over 30 ms. QMediaPlayer's
  preview has the same burst. Decoding them in the library ends it. M3.
- **What a frame's layers are is asked on the GUI thread.** When that
  thread stands (a long operation), no frame ahead is made, and the
  picture holds a little longer than the thread stood (a 1 s stall, 170 ms
  more).
- **Memory:** about 160 MB more than QMediaPlayer's preview at 720p, and
  it grows with the size the preview is drawn at. The decoder's 20 frames
  and the compositor's 12 overlap; a Video element's layer is drawn as a
  picture the size of the frame for each of its frames.
- **The base video's jump at a repeat loop** is not prepared, only the
  layers there: the loop's first frame comes as fast as a seek does.
- **The frame handed to others** (the recent files' card, the project's
  thumbnail, a speaker's face) has the layers on it now.
- `late` means frames not whole at their time (in M1 it counted ticks).
- Only Linux, as M1.

**M3. Everything else the player did.** Exact stepping; scrubbing through
the engine (it reads the scrub copy itself, so Haiku, which has no OpenCV,
gets fast scrubbing too); speed, repeat, proxies, sound-only, the cannot-
decode message, the end of the file, the list above.

*Done 2026-12-24.* What the library gained (`subtitld_video.c`, which
links libswresample now too):
- **Frames turned and mirrored** as the file says its picture is shown (a
  phone's video held upright): the same picture as `ffmpeg`'s own (mean
  difference 0.0) for a quarter turn either way, upside down, mirrored,
  and turned and mirrored.
- **A PNG's or a lossless WebP's pixels** (`sv_picture`), premultiplied,
  equal to Qt's: a layer's patches are decoded there, without Python's
  lock. A lossy WebP stays with Qt (FFmpeg 7.1 and 8.0 decode it
  differently, up to 41 levels).
- **What a file says of itself** (`sv_file_tags`, `sv_file_cover`): its
  tags, bit rates, HDR, the picture attached to it.
- **A file's sound from any sample on** (`sv_sound_*`), two channels at
  the device's rate.

On the engine:
- **A dragged playhead.** `interface/scrub_frames.py` still says what a
  drag is; the frames are the engine's (`Player.scrub`): the scrub copy's,
  read by the library (no OpenCV), whole with their layers as any frame,
  or the video's own where it is decoded already (a step to the frame
  beside). When the hand rests, the video's own frame of there. With no
  copy yet, the frame the decoder is on its way to is shown before it
  goes to the newest place.
- **A sound file's canvas** is the picture the layers are laid over
  (`compositor.Still`): a frame for each of the project's, whole.
- **The file's own sound** is played by the sound engine, read from the
  file (`video_engine/sound.py`, a clip on a track of its own), until the
  extraction is done (`hand_sound_to_engine`); not when the sound engine
  has the sound already (a proxy put in the video's place).
- **The frame handed to others** (a speaker's face, subtitld.cc's still)
  is the video's own again, full size, without the layers
  (`Player.still`); the recent files' card and the project's thumbnail
  keep what is on screen.
- **Metadata** as the metadata panel asks it, turned video's
  `Orientation` and the attached picture (`ThumbnailImage`, as
  QMediaPlayer names it) included.
- Checked and unchanged in code: frame steps, half and double speed, a
  repeated stretch, a proxy in and out, the end of the file (the preview
  stops a frame or two short of it on both players).

Measured in a real window on the sound device (Wayland, 1080p25 H.264
with keyframes 10 s apart, `spikes/video-engine/preview_more.py`):

| | QMediaPlayer | engine |
|---|---|---|
| dragged, a seek each 1/60 s: pictures a second | 60 | 59 |
| the video's own frame after the hand rests | 176–286 ms, the frame before | 117–131 ms, the frame of there |
| a repeated stretch: the picture stands at the turn | 82–262 ms | 75–132 ms |
| … and is back with the sound | after more than 0.9 s | at once, on the stretch's first frame |
| half speed, 4 s | 50 frames of 50 | 50 of 50 |
| double speed, 1080p60, 4 s | 480 of 480 | 480 of 480 |
| playing on the file's own sound, 6 s | (its own output) | 150 of 150, the picture 2 ms from the sound |

Playing through three layers (M2's measurement again): 220 frames of 220,
none late, the GUI thread 0.8 ms late at the 95th and 15–23 ms at the
longest, now that patches are decoded in the library (M2's runs: 2–12 ms
and 32–413 ms; the machine's load was not the same, so only the direction
is to be read). In the whole app, engine on: a 1080p video dragged before its
scrub copy was made showed 7 pictures in 2 s, with the copy 112 for 118
seeks; a sound file played 95 canvas frames, the 50 inside an Image
layer's time with it and no other.

Found and fixed on the way:
- **The picture ran ahead of the sound** by up to six frames (M2's): a
  paused seek to a place a hair before its frame (0.1 × 59 is
  5.8999999999999995, and places are rounded to the microsecond) was
  taken for "the file's first frame comes after its time", and from then
  on playing from before that place showed the frames decoded ahead.
- **A picture that cannot be decoded** made the decoder seek for ever
  (190,000 seeks in 3 s) and nothing was said (M1's). It says so after
  one look from the file's start.
- **Dragging with no scrub copy** showed nothing until the hand rested:
  each place asked started the seek over.
- The sound reader: a seek to an MP4's start lands on its second packet
  (the file is opened again instead); an MP3's frame leans on up to ten
  before it (0.3 s read before a place); a seek before a Matroska's first
  packet fails on FFmpeg 7.1.

Tests: `tests/test_video_engine_player.py`, 178 checks, on FFmpeg 8.0 and
on PySide6's 7.1, with the two before it. The 29 preview, scrubbing and
layer tests pass on QMediaPlayer. With the engine switched on, 11 of the
14 that open a preview pass as they are; the other three look inside
QMediaPlayer (its video sink, its audio output, the OpenCV scrubber's own
picture).

What M3 leaves:
- **A repeat loop's turn is a seek**: the stretch's first frames are not
  kept for it. It is already shorter than QMediaPlayer's and with the
  sound, so this was not built; far after a keyframe on a slow machine it
  will be longer than the 75–132 ms here.
- **Until the scrub copy is made** (some seconds after a video is first
  opened; never, with scrub copies switched off) a drag shows 3–4
  pictures a second on such a video.
- **A file whose sound starts after its picture** is heard that much
  early: the engine's reader counts from the sound's first sample, as the
  extraction it stands in for does (so QMediaPlayer's preview has this
  too, once the sound is extracted). Read in the code, not measured.
- **A stretch in the middle of a file that cannot be decoded** ends the
  picture for the whole file, as a file with no decodable picture does
  (read in the code, not tried).
- **A turned Video element** is still read through the `ffmpeg` program
  (`video_layer_media`), as are files only that program's codecs read.
- The file format and codec names QMediaPlayer gives are not in the
  engine's metadata (the app does not show them); nor `Url` and
  `MediaType`, which the metadata panel has rows for (not checked whether
  QMediaPlayer ever fills those).
- `interface/scrub_frames.py`'s OpenCV reader and the three tests above
  stay for QMediaPlayer, until M5.
- Memory was not measured again (the scrub copy's decoder keeps five
  frames at the size drawn).
- Only Linux, as before.

**M4. Packages.** The library built and found in each: AppImage, deb, rpm,
snap, Flatpak, AUR, Windows (portable, installer, MSIX), macOS, Haiku.
Built and tried locally first (Docker, the Haiku VM), CI only for what
needs it. `--video-check` proves it in each.

*Done 2026-12-24.* Tried on this machine first; then CI built what only CI
builds, Windows, macOS and the real snap (Build runs 51620425776 and
51621455771 on the pushed branch).

One script builds the library everywhere,
`packaging/video-engine/build.sh` (the compiler says for which system:
Linux, Windows with MinGW, macOS, Haiku), and `library.py` finds it beside
itself in every package. It is always built against the FFmpeg the
package's Qt already uses, so there is still one copy (decision 4):

| Package | Its FFmpeg | How the library gets in | Tried here |
|---|---|---|---|
| AppImage, .deb, .rpm | ours, 7.1.5 with dav1d (`packaging/qt-ffmpeg`, which keeps its headers now) | built after PyInstaller, straight into the bundle (`build-appimage.sh`) | AppImage built in an Ubuntu 22.04 container as CI does, then its smoke test on Ubuntu 22.04 and 24.04, Debian 13 and Fedora; the .deb installed on Ubuntu 22.04 and Debian 13 and the .rpm on Fedora, in clean containers: AV1 and H.264 on both players |
| snap | the same | the same lines, in the part's build (`snap/snapcraft.yaml`) | no LXD here, so not the snap itself: the recipe's own lines in an Ubuntu 22.04 container, with core22's Python 3.10; AV1 and H.264 on both players. **In CI:** the real snap, installed on a clean Ubuntu: AV1 and H.264 on both players |
| Flatpak | the runtime's, 7.1 | built in the manifest, pkg-config | built with flatpak-builder; the check run inside its sandbox: AV1 and H.264 on both players |
| AUR | Arch's | built in `build()`, pkg-config; the package is per architecture now | built by `aur-build.sh` in an Arch container (its FFmpeg is libavcodec 63 already); namcap has nothing new to say once glibc is named; AV1 and H.264 on both players |
| Windows (portable, installer, MSIX) | PySide6's DLLs | MinGW links to the DLLs themselves, its threads linked in; built after PyInstaller, before the three are packed | cross-compiled here and run under Wine against PySide6's Windows DLLs: every call of the library answers (frames by time, sound, tags, a PNG, a name with accents). **In CI:** built with the runner's MinGW (gcc 15.2), needing FFmpeg's DLLs, KERNEL32 and Windows' C runtime and none of MinGW's; the frozen app plays H.264 on both players; the three packages made |
| macOS | PySide6's dylibs | built before PyInstaller, which rewrites its paths and signs it | nothing: no Mac here. **In CI:** the library is in the app and looks for FFmpeg only inside it (`@rpath`, one path, `@loader_path`); the app plays H.264 on both players |
| Haiku | Haiku's 6.1, the one Qt uses there | the recipe builds and installs it | package built in an R1/beta6 VM by `haiku-build.sh`; installed, it plays H.264, AV1 and VP9 on both players, off-screen and on Haiku's own screen |
| pip | PySide6's | not at all: the wheel stays pure Python, the preview stays on QMediaPlayer | - |

What makes that hold:
- **The package's FFmpeg and no other.** On Linux the bundles' library
  carries the path to `PySide6/Qt/lib` in itself, in the old form that is
  looked along before `LD_LIBRARY_PATH` (`DT_RPATH`). Debian 13 has an
  FFmpeg 7.1 of its own with the same file names: with it installed, the
  AppImage's library still took the AppImage's (the smoke tests look).
  On Windows `library.py` loads PySide6's FFmpeg DLLs by their path first.
- **Headers for PySide6's FFmpeg**, which ships none
  (`packaging/video-engine/ffmpeg_headers.py`): out of the FFmpeg source
  pinned in `packaging/qt-ffmpeg/build-linux.sh`, same version. Checked
  against an installed 7.1: the same files. The build script refuses
  headers of one FFmpeg with the libraries of another.
- **`subtitld --video-check`** plays its videos with both players now
  (`qt` or `engine` asks for one). The engine's part goes through the
  whole of it, `Player` on the library: it fails without the library, when
  the library was built for another FFmpeg than the one it runs on, under
  ten frames in three seconds, on times that do not rise, or on a picture
  of one colour. `.github/scripts/video-check.sh` makes the clips with the
  package's own `ffmpeg` and runs it, for every package's smoke test
  (VP9 where that `ffmpeg` writes no H.264: Haiku's).
  `tests/test_video_check.py`.
- The three engine suites pass on the library built for FFmpeg 8.0 (this
  machine's) and for PySide6's 7.1. The library has now been built
  against libavcodec 60 (Haiku), 61, 62 and 63 (Arch).

Found on the way, and fixed here: **three lines that Python 3.10 cannot
read**, and the snap's Python is core22's 3.10. Two in `layouts/lines.py`
(a backslash inside an f-string's braces), on master since 12 December,
after 26.12: read when Subtitld starts, so a snap built from master does
not start. One in `theme_check.py` (a third level of quotes inside an
f-string), there since November and in the 26.12 snap, where
`--check-theme` fails. The whole of `src/` compiles on 3.10 again.

What M4 leaves:
- **Not run in CI:** Haiku and the Linux packages other than the snap,
  which were tried here with the scripts CI runs. The Windows installer
  and MSIX were made from the folder that was checked, not installed.
  (Windows failed its first run: the step assumed an `_internal` folder,
  which the Windows spec does not make. Fixed in the step.)
- **AV1 on Windows and macOS** still needs a GPU, on both players:
  PySide6's FFmpeg there has no software AV1 decoder. The checks there
  play H.264 only. Ours to change once the FFmpeg is ours to choose (M5).
- **pip** has no library. For M5: a wheel per system, or pip stays on
  QMediaPlayer.
- **AUR**: when Arch moves to an FFmpeg with other file names, the
  installed library stops loading until the package is rebuilt, and the
  preview is QMediaPlayer's until then. After M5 that would be no preview.
- **Where Qt's player is only reported** (Windows, macOS, Haiku in CI):
  it was never checked on those runners before, so a failure there is a
  warning, not the build's. It showed its frames on Windows and macOS.
- The engine's test suites were not run on Windows or Haiku, only the
  check above and the call-by-call one.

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

- ~~Not checked yet: which FFmpeg the Flatpak runtime and Haiku have;
  where the headers and import libraries for PySide6's 7.1 come from on
  Windows and macOS.~~ M4: the runtime has 7.1, Haiku 6.1 (Qt's there);
  the headers come from the pinned FFmpeg source, and no import library
  is needed (MinGW links to the DLLs).
- **The GIL.** PERFORMANCE.md found Qt's image calls from a Python thread
  stall the GUI. The compositor must avoid them; M0 measures it.
- **Pacing.** A timer on the GUI thread is as late as the GUI thread is.
  Today's lateness is what M0 has to match.
- **Size of the work.** M2 and M4 are the large ones. M4 touches nine
  packages and has broken before on details (glibc, sonames, snap paths).
- **Two engines for a while.** Until M5 every preview change has to work
  on both.
