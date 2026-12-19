# Motion tracking

Planned with the user (2026-12-15). Nothing is built yet. The research and the
local benchmarks behind it are in `reports/Motion tracking addon options.md`
(notes in `research_notes/Motion tracking addon options/`, spike code, raw
numbers and overlay pictures in `spikes/motion-tracking/`). The user's
answers are under "Decisions".

A subtitle (later a title, a video layer's region) should be able to follow
something in the picture: a sign the camera pans past, a speaker, a car. The
user draws a box around it on one frame, a tracker follows it through the
cue, and the movement becomes keys on the properties the user links it to,
through the keyframe foundation (KEYFRAMES_PLAN.md).

What it builds on:

- **Keyframes** (modules/keyframes.py): tracks of keys per property path,
  counted in seconds from the cue's start, with eases and free handles; one
  edit is one `cue.set`, so undo and co-editing need nothing new. Animatable
  today: `position.h` and `position.v` (lengths, subtitles) and
  `position.rotate.z` (an angle, subtitles).
- **Margins** (modules/position.py): `position.dragged(place, keypad, dx,
  dy)` already turns a move in fractions of the picture (right and down)
  into the margins of any of the nine alignments, sign and clamping
  included. A relative link is that, applied once per frame.
- **The `video.patch` task** (VIDEO_LAYERS_PLAN.md): the app already writes
  the frames of a span as a lossless FFV1 file (`frames_path`, in the
  colours the preview shows) for an add-on to read, and runs a long
  background request with progress and cancel. Tracking reuses both.
- **Shot changes** (modules/shot_changes.py): a cut inside the tracked span
  ends the track there; a tracker cannot follow across a cut.
- **OpenCV** is already a dependency (YuNet face detection).

## Decisions (the user, 2026-12-15)

1. **Plan before code.** This document; no code until it is agreed.
2. **x and y only.** A tracker gives the animation system two channels: the
   centre of the tracked box, `x` and `y`. No corners (no quad type), no
   scale, no rotation for now.
3. **Fractions of the picture.** `x` and `y` are 0..1 of the picture's
   width and height, a screen-proportional geometry like `point` and `rect`.
4. **The user links the channels.** Each channel drives a property the user
   picks: by default `x` the horizontal margin and `y` the vertical one, but
   the user may cross them, drive only one, or send one elsewhere.
5. **Links are relative.** On the reference frame (where the box was drawn)
   the cue stays where the user placed it; from there only the movement of
   the tracked centre since that frame is added, converted to the linked
   property's units and direction. No absolute mode.
6. **One add-on per tracker**, and only the **point tracker** for now
   (below). VitTrack and EdgeTAM are later add-ons of their own on the
   same task; the benchmark numbers stay here for when they come.
7. **Margins only.** A link's target is `position.h` or `position.v`; no
   angles or numbers for now.
8. **Gaps**: bridged when short, held when long (as planned below).
9. **Keep the track.** The cue keeps the raw samples (`tracking`) beside
   the keys made from them, so links, smoothing and tolerance can change
   without tracking again, and removing the tracking leaves hand-made keys.

## How it works, end to end

1. The user selects a cue, puts the playhead on a frame where the thing to
   follow is clear, and chooses **Track motion…**.
2. They draw a box around it on the preview and pick a tracker (below;
   with one add-on installed there is nothing to pick).
3. The app writes the frames of the cue's span (cut short at a shot change)
   and asks the add-on (`video.track`) to follow the box **forward to the
   cue's end and backward to its start** from the reference frame. The path
   is drawn on the preview as samples arrive; the user can cancel.
4. The result is a **track**: one sample per frame, `x`, `y`, the box's size
   and a confidence, kept with the cue.
5. A **link** turns the track into keys: per channel, the target property,
   then smoothing and a tolerance; the keys appear live in the preview; OK
   is one undo step.
6. The user can come back to change the links, the smoothing or the
   tolerance **without tracking again**, or remove the tracking (the keys go
   with it, the base value stays).

## The task: `video.track`

A new capability, `TASK_VIDEO_TRACK = 'video.track'`, with a
`VideoTrackProvider` in modules/addons/provider.py and an
`AddonVideoTrackProvider` in addon_provider.py, registered in
`ADDON_PROVIDER_CLASSES` like the others (protocol version stays 1: a new
task is an addition).

The manifest lists its trackers, as `video.patch` lists its effects. Each
add-on brings one (decision 6), but the list stays a list so the task does
not change if one ever brings two:

    "trackers": [
      {"id": "surface", "name": "Flat surface", "kind": "surface", "speed": "fast", "frames": "gray"}]

The app gathers the trackers of every installed `video.track` add-on into
one picker; a tracker is named `<add-on id>/<tracker id>`.

`kind` tells the interface what to say about it (a surface is a sign, a
screen, a logo: flat and rigid; an object is a person, a face, a thing);
`speed` lets it warn before a slow one. `frames` says how the tracker reads
the frames: `ffv1` (the default), a lossless RGB video as for `video.patch`,
`gray`, raw grey levels, `frames_size` w x h bytes a frame one after
another, or `rgb`, raw red, green and blue, w x h x 3 bytes a frame, for a
tracker that should not carry a video decoder.

    request:  {tracker, frames_path, frames_format, frames_size: [w, h], frames_rect: [x, y, w, h],
               start_frame, end_frame, reference_frame, fps, width, height,
               box: [x, y, w, h], options}
    partial:  {samples: [[frame, x, y, w, h, confidence], ...]}   # as they come
    progress: {value, message}                                    # 0..1
    result:   {samples: [[frame, x, y, w, h, confidence], ...]}   # all of them

- `box` and every sample are in **fractions of the picture** (decision 3),
  not of `frames_rect`; the app writes the whole picture unless a later
  change crops for speed.
- `frames_path` holds frames `start_frame` up to `end_frame` (not
  included), scaled down to `frames_size` (at most 1280 x 1280) and covering
  `frames_rect`, in `frames_format`; `reference_frame` is inside that span,
  and the tracker goes both ways from it.
- `confidence` is 0..1; **0 means lost** (the target left the picture, was
  covered, or the tracker gave up). A lost sample keeps the last position
  so the numbers stay continuous; the app decides what to do with it.
- Partial results let the preview draw the path while a slow tracker runs.

## The add-on: Point tracker

**Point tracker** (`Subtitld/addon-point-tracker`, YY.MM.1 of the month it
ships), one tracker, `surface`: the engine the benchmarks picked for flat,
rigid things (a sign, a screen, a logo, a page; i7-13700T, CPU only, 1080p).

- **Engine**: Shi-Tomasi corners inside the box, pyramidal Lucas-Kanade
  frame to frame with a forward-backward check, a RANSAC homography from
  the reference frame's points; the sample is the centre of the box warped
  by it, `w` and `h` the warped box's bounds. 4-6 ms a frame; on the
  synthetic sign 3.6 px mean corner error (7.7 px on the hard clip), never
  lost, also behind a pole. ECC refinement gave nothing and is left out.
- **Points running out**: when the inliers fall under a share of the
  first count, new corners are found inside the warped box and carried on.
- **Lost**: under 12 RANSAC inliers, or the warped box leaving the picture
  or folding; confidence is the inlier share otherwise. On a lost frame it
  tries ORB matching against the reference frame to come back.
- **Where it fails**, said in the interface: characters, faces, small soft
  patches (the box balloons). Those are for the object trackers later.
- **Runtime**: OpenCV built from the opencv-python-headless sdist with
  only core, imgproc, imgcodecs (no codecs), video, calib3d, features2d and
  flann (tools/build_opencv.sh): cv2 is 20 MB instead of the wheel's
  150 MB, with no FFmpeg, OpenBLAS or codecs. It reads the frames as raw
  grey levels (`"frames": "gray"` in the manifest, below), so it needs no
  video decoder. numpy. Nothing to download.
- **Platforms**: Linux (glibc 2.28), Windows, macOS. Haiku later: the
  `opencv_python_headless_python3.14` package on hpkg.subtitld.org was
  built for MuseTalk without video, calib3d and features2d; it needs a
  rebuild (and an upload) first.
- **Licences**: OpenCV Apache-2.0, numpy BSD; notices as for the other
  add-ons (collect_licences.py from addon-inflect).

Later add-ons on the same task, from the benchmarks, for when they come:

| tracker | engine | ms/frame | good at | fails |
|---|---|---|---|---|
| object | OpenCV VitTrack (0.7 MB, Apache-2.0) | 4-6 | people, faces, things; 5 of 6 real targets | jumped to a similar dancer once |
| accurate | EdgeTAM ONNX (62 MB, Apache-2.0) | ~900 at 4 threads | stayed on targets VitTrack lost | ~4.5 min for 10 s at 30 fps; 24 threads ran 2x slower than 4; int8 broke it |

## Guides (2026-12-16)

The track now lives in a **guide** (modules.guides, VIDEO_LAYERS_PLAN.md,
Guides), a video layer that is never drawn, so it can be seen, trimmed and
reused on the timeline. A cue that follows a guide keeps a copy of the part
of the track its span covers (below), with the guide's id; drawn masks can
follow too, through their region. A subtitle tracked before guides keeps
its own track and works as before.

## Links to any one-number property (2026-12-17)

The user chose to keep links **baked into keys** (not computed live at
render time): the keys stay editable by hand and export like any other.
A link is now `{'channel', 'property', 'factor'}`:

- **channels**: `x`, `y` (the centre) and `w`, `h` (the tracked box's
  size), each as its change since the reference frame.
- **targets**: a subtitle's margins, a drawn mask's region (`region.x`,
  `.y`, `.w`, `.h`; a size grows about the region's centre), or any
  registered keyframes property of a number, an angle or a length that the
  cue's kind may animate (`tracking.targets_for`). Its value on the
  reference frame is kept in the anchor's `values`; a whole picture of
  change is 1 of a number, 360 degrees, 100 % of a length (`tracking.UNITS`),
  times the factor, clamped as the property says.
- **factor**: 1 when not said; negative goes the other way. One link per
  channel and property; several links on one property add up.

The link dialog lists one row per link (from the track, what it drives,
the amount, remove) with Add a link.

A subtitle's opacity, scale and turn (`modules/appearance.py`: 'opacity'
and 'scale' fields kept only when not 1, the turn `position.rotate.z`) are
registered too, with defaults (a registered property now says what a cue
that does not say it holds), drawn by the page (`host.js`, scaled about the
middle), keyed by hand from the position menu (a key button on each row)
and kept by USF (`subtitldcc:opacity`, `subtitldcc:scale`). A fifth
channel, 's', is how many times bigger the tracked box is, less 1: linked
to the scale with an amount of 1, the subtitle grows as the box does. Not
yet: titles (their own transform is not registered), effect settings, ASS
writing opacity and scale.

## Linking a value from its key button (2026-12-17)

The user's call: tracking links nothing by itself. Track motion… only
fills a guide (a new one over the subtitle's span when it follows none
under the playhead), and a value is linked on its own: right-click its key
button, **Link to a guide…**, which offers the tracked guides under the
playhead (the one it is linked to first). The dialog picks the guide, what
of its track (across, down, width, height, how many times bigger), the
amount, and the smoothing and tolerance, which are shared by the cue's
other values linked to the same guide; the keys are made live, OK keeps
them in one step, Cancel puts the cue back, and **Unlink from the guide**
takes that one link away. Any key button gets this (KeyframeButton), so a
value made keyframeable later can be linked with nothing more, once
`tracking.targets_for` offers it.

A cue may now follow several guides, one value each at most: its
'tracking' is a list of copies, one a guide (the dict alone when there is
one, so files of one guide read as before). Moving or re-tracking a guide
remakes only its copies. Drawn masks still follow one guide through
Follow a guide in their menu, with the rows dialog, until they get key
buttons; a subtitle's own track from before guides keeps Edit the
tracking….

Since the placement (2026-12-17, VIDEO_LAYERS_PLAN.md), every picture
layer and mask has key buttons for x, y, width, height and rotation, and
may follow guides from them like a subtitle; the four region values are
keyed one by one ('region.x' …), a width or height linked keys x or y too
(it grows about its centre), and the turn is a one-number property.

## The track, kept with the cue

A cue that was tracked has a `tracking` dict, absent otherwise, so a cue
that never tracked is exactly as it is today:

    {'tracking': {
        'tracker': 'point-tracker/surface',
        'reference': 1.24,               # seconds from the cue's start
        'box': [0.42, 0.31, 0.10, 0.22], # on the reference frame, fractions
        'rate': 29.97,
        'samples': [[0.0, 0.47, 0.42, 0.10, 0.22, 0.93], ...],   # t, x, y, w, h, confidence
        'links': [{'channel': 'x', 'property': 'position.h'},
                  {'channel': 'y', 'property': 'position.v'}],
        'smoothing': 0.3, 'tolerance': 0.002}}

- Samples are in **seconds from the cue's start**, like keys, so moving the
  cue moves them; four decimals keep a 10 s track at 30 fps near 12 KB.
- The keys the links made are ordinary keys in `animation`; `tracking` is
  what made them, kept so links and fitting can change without tracking
  again (prior art: Shotcut's tracker keeps its result apart and filters
  load from it; Aegisub users keep the Mocha data).
- **Cut**: each half keeps its samples, re-based, and its links. **Join**:
  the second's samples shift by the first's length if both tracked with the
  same tracker and links, else the joined cue keeps the first's tracking
  only. **Lengthened**: the new stretch has no samples; the keys hold the
  last value there.
- **USF**: `subtitldcc:tracking='{…}'`, like `animation`. Other formats
  write the keys as they write any keys (ASS's `\move` for margins) and
  drop `tracking`. Co-editing sends it whole with `cue.set`.

## Links: from a track to keys

`modules/tracking.py`, pure Python with nothing from Qt (the CLI and tests
use it), like keyframes.py:

1. **Clean the track**: samples with confidence 0 are gaps. A gap is
   bridged by a straight line between the samples around it when it is short
   (under half a second), else the keys hold the last good value and the
   interface shows the gap.
2. **Smooth**, if asked: zero-phase (forward and backward), so the path does
   not lag behind the motion; `smoothing` 0..1 sets the window. The whole
   track is known, so nothing needs to run live.
3. **Movement**: per sample, `dx = x - x_ref`, `dy = y - y_ref`, the
   reference sample's centre taken away (decision 5).
4. **Per link, the property's value per sample**:
   - a **margin** (`position.h`, `position.v`): the cue's place at the
     reference frame moved by the channel's movement through
     `position.dragged`, which knows the alignment's edge and direction. A
     channel linked across (x to `position.v`) moves that margin by the same
     fraction of the picture (decision 4 with decision 3): 0.1 of the width
     moves `v` by 10 % of the height.
   - a drawn mask's region, or any registered one-number property, with
     a factor (Links to any one-number property, above).
5. **Keys**: the per-sample values reduced to the fewest keys that stay
   within `tolerance` (fractions of the picture, default 0.002, about 2 px
   across 1080p), by Ramer-Douglas-Peucker on each property, then free
   handles fitted between them (the animation dialog's `free` ease) so the
   curve between keys follows the samples, not a straight line. A first
   version may ship with linear keys only.
6. **Write**: the keys replace the linked property's keys **inside the
   track's span only**; keys outside it stay (Shotcut users complain that
   re-applying wipes their hand-made keys). One `cue.set`, one undo step.

The fit target from the research: about one key per second on smooth
motion at a 0.002 tolerance. `position.percent` rounds margins to 0.1 %;
that is about 2 px across 1920, under the tolerance, so it stays.

## Interface

- **Track motion…** in the cue's menu in the timeline and in the margins
  menu, enabled when a `video.track` add-on is installed (else it offers
  the Point tracker add-on, as the other tasks do).
- **Drawing the box**: on the preview at the playhead, a rectangle drawn
  and adjusted with handles; beside it the tracker, picked only when more
  than one is installed, with a word on what it is for (flat, rigid things
  for the point tracker) and, for a slow one, the time it will take.
- **While tracking**: the path drawn on the preview as partial samples
  arrive (a line of the centres, a dot per frame, the box on the current
  frame), progress in the status bar, cancel. A lost stretch is drawn
  dashed.
- **The link dialog** (after tracking, and from **Edit the tracking…**
  later): one row per channel, `x` and `y`, each with a property picker
  (the margins, `position.h` and `position.v`, plus "nothing"), defaults
  horizontal → `position.h`, vertical → `position.v`; a smoothing slider; a
  tolerance; the keys shown live in the preview and the timeline; OK keeps
  it as one undo step, Cancel puts the cue back.
- **Remove the tracking**: takes `tracking` and the keys its links made
  away; the base value stays.
- The tracked span and its gaps under the cue in the timeline are a later
  nicety, not the first version.
- Words in all 17 languages, as every interface change.

## Milestones

1. **Track and links engine**: modules/tracking.py: the `tracking` dict
   (clean, store, cut, join), gaps, zero-phase smoothing, relative movement,
   margins through `position.dragged`, RDP reduction, free-handle fitting, writing keys only inside the span.
   Tests against hand-worked tracks, including each of the nine alignments
   and a crossed link.
2. **The task**: `video.track` in provider.py and addon_provider.py, the
   manifest's `trackers`, the frames written as for `video.patch` (cut at a
   shot change), partial samples. A fake add-on in the tests that moves a
   box along a known path.
3. **Cues and files**: `tracking` in USF, the project file, co-editing,
   cut and join (`slice_subtitle` and both merges, as keyframes.split and
   join do), `_kind_fields`; a byte-for-byte round trip of a file with no
   tracking.
4. **Interface**: Track motion…, the box on the preview, the live path,
   the link dialog, Edit the tracking…, Remove the tracking. Checked on a
   real Wayland session, not only offscreen.
5. **Point tracker add-on**: Subtitld/addon-point-tracker on OpenCV,
   frozen for Linux (glibc 2.28), Windows and macOS (Haiku later, see
   Platforms); synthetic clips whose answer is known as its tests (the
   bench clips are other people's footage); catalog entry; site page.

After this, each is its own change: the object tracker add-on (VitTrack)
and the accurate one (EdgeTAM, weights downloaded on first use, threads set
by the add-on); angle and number links with a factor; a video layer's region following a
track (needs `video.patch` to take a region per frame, already noted in
KEYFRAMES_PLAN.md); titles' transforms once they are registered; finding the
target from words ("the person speaking this line") with a vision model,
then tracking it; following through shot changes by finding it again; the
corners (a quad type) if ever wanted.

Nothing is left to decide; the plan is agreed once the user says so.
