# Video engine spike (M0 of VIDEO_ENGINE_PLAN.md)

2026-12-24. The decoder the plan describes
(`packaging/video-engine/subtitld_video.c`), measured outside the app. It
was built twice behind the same calls, in C and in Rust; the two measured
the same (below), C was kept and the Rust one removed. Since M1 the app
uses the C library (`src/subtitld/modules/video_engine`); the scripts here
still measure it on its own.

## Building

    packaging/video-engine/build.sh BUILD/libsubtitldvideo_c.so

`PKG_CONFIG_PATH` picks the FFmpeg. Against PySide6's own (7.1): headers
from the FFmpeg 7.1.5 source, the libraries of `PySide6/Qt/lib`, and that
folder on `LD_LIBRARY_PATH` to run.

## The scripts

- `sv.py`: the library from Python (ctypes).
- `check_exact.py LIBRARY VIDEO...`: every frame against the `ffmpeg`
  program's own, by timestamp and by picture.
- `bench.py LIBRARY VIDEOS OUT.json [THREADS]`: speed, jumps, steps.
- `gui_late.py MODE VIDEO [LIBRARY]`: the GUI thread's lateness in a real
  window while a video plays.
- `run.sh BUILD VIDEOS OUT`: all of the measurements.
- `preview_real.py qt|engine VIDEO SOUND.wav`: the app's real preview in a
  real window with the sound device, on either player (M1).
- `preview_layers.py qt|engine VIDEO SOUND.wav`: the same with video layers
  over the picture: how many frames show with a layer missing (M2).
- `preview_more.py qt|engine VIDEO [SOUND.wav|-] [REPEAT_AT]`: the same,
  for a dragged playhead, a repeated stretch, half and double speed, and
  the file's own sound before the extraction is done (M3).

The test videos are FFmpeg's `testsrc2` with noise, encoded as cameras and
screen recorders do: 1080p25 H.264 with a keyframe every 10 s and two
B-frames (120 s, 8 Mbit/s), 1080p60 H.264, 2160p30 H.264 (35 Mbit/s),
1080p30 HEVC with four B-frames and open GOPs, 720p 29.97 H.264, 720p VP9,
and a variable-rate 720p H.264 in Matroska.

## Results

On the development machine (24 cores), FFmpeg 8.0, a real Wayland window,
while the machine was also in use: the figures move by a fifth from one
run to the next. Software decoding only.

### Exact frames

Asked in turn, at 300 random places, at a frame's first microsecond and the
one before, back a frame at a time, and after a scrub's burst of requests:

| | frames | asked | wrong |
|---|---|---|---|
| 720p 29.97 H.264 | 599 | 1242 | 0 |
| 720p VP9 | 250 | 843 | 0 |
| 720p variable rate | 629 | 1272 | 0 |
| 1080p30 HEVC, open GOP | 900 | 1543 | 0 |
| 1080p60 H.264 | 1800 | 2443 | 0 |
| 2160p30 H.264 | 600 | 1243 | 0 |
| 1080p25 H.264, 10 s GOP | 3000 | 3643 | 0 |

Every picture is the same as FFmpeg's, pixel for pixel, with the colours
read as the app reads them (`video_layers.colors_from`). The same for both
libraries, and for both built against PySide6's FFmpeg 7.1 (the two small
files tried there).

### Speed (C and Rust are the same within the noise)

| | decoded and converted | of 10 s played, frames not ready |
|---|---|---|
| 1080p25 | 400–500 a second (16–20 × its rate) | 0 |
| 1080p60 | 480–720 (8–12 ×) | 0 |
| 2160p30 | 175–240 (6–8 ×) | 0 |
| 1080p30 HEVC | 460–550 (15–18 ×) | 0 |
| on two cores: 1080p25 | 170–230 (7–9 ×) | 0 |
| on two cores: 1080p60 | 160–290 (3–5 ×) | 0 |
| on two cores: 2160p30 | 20–50 (0.7–1.7 ×) | 0 |

Two cores (`taskset`) stand in for a weak machine; no weak machine was
tried. 4K on two cores is at the edge: it played without a miss, but one
flat-out run fell under its rate.

### Jumps and steps (milliseconds: median / 95th / longest)

| | 1080p25, 10 s GOP | 2160p30, 5 s GOP | 1080p30 HEVC, 4 s GOP |
|---|---|---|---|
| an exact frame at a random place | 90–110 / 220–275 / 235–330 | 205–235 / 1500 / 1650 | 145–155 / 250–270 / 260–325 |
| one frame back, among those kept | 0.3–0.6 / 0.8 / 1.4 | 0.3 / 1.2 / 1.7 | 0.3–0.6 / 1.2 / 1.7 |
| one frame back, past those kept | 0.4 / 160–180 / 330 | 0.5 / 240 / 1800 | 0.5 / 170 / 195 |
| one frame on | 0.3–0.6 / 1.2 / 1.6 | 0.5 / 0.9 / 1.0 | 0.5 / 1.2 / 1.7 |
| a frame that is ready (the copy) | 0.2–0.3 | 0.3 | 0.2–0.3 |

The longest jump is a whole GOP decoded: nothing shortens that but a copy
with more keyframes (the scrub copy, a proxy). On two cores a jump in the
1080p file took 300 / 890 / 960 ms.

Laying a see-through picture over a 1280 × 720 frame: 0.4 ms for a quarter
of it, 1.4–2.0 ms for all of it, in plain C or Rust (no SIMD written).

### The GUI thread's lateness while playing (5 ms timer, milliseconds)

| | median | 95th | 99th | longest |
|---|---|---|---|---|
| nothing playing | 0.07 | 0.2 | 0.3 | 0.3–2.3 |
| the engine, 1080p25 | 0.13 | 0.5–0.6 | 1.1 | 2.5 |
| the engine, 1080p60 | 0.13 | 0.6–0.7 | 0.9 | 2.0 |
| the engine, 2160p30 | 0.14 | 0.4–0.5 | 1.3 | 3.0 |
| QGraphicsVideoItem, 1080p25 | 0.09 | 10.1 | 13.9 | 15.1 |
| QGraphicsVideoItem, 1080p60 | 5.4 | 12.3 | 13.5 | 15.8 |
| QGraphicsVideoItem, 2160p30 | 36.9 | 45.5 | 50.0 | 81.1 |

The engine's frames were asked for and composed (a patch laid over each)
on a Python thread, and a timer on the GUI thread painted the one due: no
frame was missing when due. The Qt row is the plain item, not the app's
preview, which already converts frames off the GUI thread
(`interface/video_frames.py`; PERFORMANCE.md measured 6.3–7.9 ms at the
95th in the app).

### Against the plan's targets

- Faster than they play, 1080p25/60 and 2160p30: **yes**, here; on two
  cores 4K is at the edge.
- Every frame equal to FFmpeg's: **yes**.
- A step back under 20 ms: **yes** (under 2 ms) among the 8 frames kept
  behind; the ninth costs a jump.
- An exact jump in a 10 s GOP under 250 ms: **the median yes (about
  100 ms), the longest no** (235–330 ms).
- The GUI thread no later than today: **yes**, by a wide margin, and
  compositing from a Python thread did not hold it.

### C or Rust

| | C | Rust |
|---|---|---|
| source | 1 file | 1 file, Cargo.toml, Cargo.lock |
| speed, exactness | the same | the same |
| library | 32 KB | 403 KB |
| builds with | a C compiler, FFmpeg's headers | cargo, 30 crates from the network, libclang (bindgen), FFmpeg's headers |
| first build | under a second | 14–19 s |
| FFmpeg 6.1, 7.1, 8.0 | compiles unchanged | compiles unchanged |
| what the compiler checks | little | the locking and the frames' ownership; every FFmpeg call is still `unsafe` (24 blocks) |
| threads on Windows | needs a few lines (pthreads are POSIX) | none: the standard library's |

Not tried: either one built on Windows, macOS or Haiku.
