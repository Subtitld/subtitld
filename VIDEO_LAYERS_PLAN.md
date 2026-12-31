# Video layers

Decided with the user (2026-12-12): the foundation first. The milestones
below are approved (the draft's 1–5 and 8, plus sharing renders); no effect
is built yet (not the built-in blur, not text removal, not lip sync): those
come once the foundation is in. The answers to the design questions are
under "Decisions".

Subtitld edits text over a picture it never changes. A **video layer** is a
new kind of cue, next to subtitles, marks and titles: a stretch of time
(and usually an area of the picture) where an effect changes the video.
The first uses the user named are removing on-screen text (OST) burned into
the picture, and lip sync that replaces the speaker's mouth. Several layers
can be stacked.

What it builds on:

- `modules/cue_kinds.py`: subtitles, marks and titles in one
  `SUBTITLE.segments`, each kind with its own lane; `subtitles()` keeps the
  quality check, speech recognition and dubbing to subtitles.
- The preview draws its overlays inside the video item's `paint()`, at the
  media time of the frame actually on screen (`_picture_time()` in
  `interface/preview_panel.py`), not the playhead's: a patch lands on the
  frame it was made for.
- `interface/subtitle_disk_cache.py`: rect + image layers in SQLite (WAL),
  read on threads, back to the GUI by queued signal. It keeps up with
  animated themes at about 35 fps.
- `modules/burned_video.py`: overlays a picture track on the video with
  FFmpeg for export.
- Add-on tasks over the subprocess protocol (`modules/addons/`), with
  `video.lipsync` today returning a whole new video file.

## The rule that keeps it light: patches, not frames

A layer stores, for each frame it changes, only the changed rectangle and
an alpha mask. A 1080p frame is about 8 MB raw; a mouth patch of 256×256 is
about 256 KB, a bottom strip of burned-in text a few times that, and both
compress well with the lossy colour and soft mask a patch needs. Full-frame
changes (colour, stabilising, reframing to vertical) do not fit this model
and are not in this plan; they belong with proxies and our own playback
(see "Later").

## Data model

A video layer is a cue in `SUBTITLE.segments`:

    {'kind': 'video', 'start': 12.0, 'end': 15.4, 'layer': 1,
     'effect': 'addon-inpaint/remove_text', 'effect_settings': {...},
     'region': {'x': 0.1, 'y': 0.82, 'w': 0.8, 'h': 0.12}}

- `layer`: 1 is the lowest; layers are drawn and applied bottom to top,
  under titles and subtitles.
- `effect`: an effect id, `<add-on id>/<effect>` or `subtitld/<effect>` for
  built-in ones. Effects declare their settings in their manifest, the way
  subtitle themes do.
- `region`: the area the effect may change, 0..1 of the picture; `None` when
  the effect finds its own area (lip sync finds the face).
- What was rendered is not in the file. The render key is a hash of the
  effect, its settings, the region, the frame range, the media fingerprint
  and the render keys of the overlapping layers below it (see Stacking).

Saved in USF/USFX (the `subtitldcc:` namespace, like titles); other
formats leave them out, as they do titles. Synced to co-editors as cues.

Times are kept in the source media's frames. When cutting and joining comes,
layers stay with their source frames and follow the edit as everything else
does; patches are stored by source frame number, so a cut does not
invalidate them.

## Patch store (modules/video_layer_store.py, Qt-free)

One SQLite file per media file (named by its content fingerprint, so the
same file anywhere is the same store) in the user **data** folder, separate
from the subtitle cache and **never evicted automatically**: a render can take
minutes of GPU time. The Video layers panel shows its size, with Clear.

    renders (key, effect, state, fps, made_at)
    frames  (render_key, frame, x, y, w, h, image_hash)
    images  (hash, codec, w, h, data)

Images are WebP with alpha (lossy colour, quality ~90); PNG where Qt has no
WebP plugin. Identical patches are stored once, as in the subtitle cache.

## Preview

- The video item's `paint()` draws the layers' patches for the frame at
  `_picture_time()` before the titles and subtitles; reader threads
  prefetch the next second's patches.
- A layer not made yet draws nothing and shows as "not made" on its lane;
  one out of date keeps showing its last render with a warning.
- Colours (checked on the real window, M3, 2026-12-12): Qt's FFmpeg backend
  turns YUV into RGB by the stream's tags; untagged, BT.709 above 576 lines
  and BT.601 up to them, limited range. A patch cut by FFmpeg's default
  (BT.601) showed as a brighter box on untagged HD; cut by that rule it did
  not show, on HD and SD. So Subtitld makes the frames it hands an effect
  (and lays patches over in export) by `video_layers.rgb_filter()`, and an
  add-on never decodes the video itself for its colours.
- Patches land on their frame: the video's own frame counter and a patch's
  number matched paused and while playing.

## Timeline and panel

- One lane per layer number, under the titles' lane, shown when the
  project has video layers. A layer's cue shows its state: not made, a
  progress bar while making, made, out of date.
- A **Video layers** left panel (like the title panel): add a layer, pick
  the effect from the built-in ones and installed add-ons, its settings, its
  layer number, Make / Make again / Cancel.
- The region is drawn and moved on the preview with the title transform's
  handles.

## Add-on task: `video.patch`

    request:  {effect, frames_path, frames_rect: [x, y, w, h],
               start_frame, end_frame, fps, width, height, colors,
               region: [x, y, w, h] | null, mask_path | null,
               audio_path | null, video_path, output_dir, options}
    progress: {value, message}
    result:   {manifest: <output_dir>/patches.json}

`patches.json` is `{"patches": [{frame, x, y, w, h, file}]}` in the picture's
pixels, the files PNG or WebP with alpha in `output_dir`; Subtitld imports
them into the store. A frame with no patch is left as it is.
`frames_path` is a lossless RGB video (FFV1, `bgr0`) Subtitld writes of
frames `start_frame` up to `end_frame`, of the area `frames_rect` (the
region and 32 px around it, or the whole picture), in the colours the
preview shows and with the layers below laid over it. The add-on reads the
picture from it, never from `video_path`. `audio_path` is the media's sound
for the same frames, for effects that need it (lip sync: the dub line or
the voice, later). `options` are the effect's settings, the layer's values
or else the defaults.

An add-on manifest lists its effects (`effects`) with id, name, settings
(fields as a `config_schema` has them), whether it needs a region and
whether it needs audio, and its hardware labels (compute). An effect with
`"makes": "mask"` makes masks (see Masks): it is asked the same way, its
`frames_path` is the video with no layers laid over it, and only the alpha
of its patches is used (opaque where the mask is; their colour is not).

An effect with `"selection": true` works on a selection that may move:
text or a thing taken out of the picture (2026-12-19). It is made where
the layer's region is laid on each frame (its keys of x, y, width, height
and turn), or where its mask is when it is linked to one; `mask_path` is
a grey FFV1 video (`gray`) of the area `frames_rect`, frame for frame with
`frames_path`, white where the selection is (grey at a feathered or
antialiased edge). `frames_rect` is the area the selection covers on any
frame and 32 px around it, `region` that area without the margin. Its
patches are laid where they were made: the layer's placement chose what
it worked on and does not move what it made
(`video_layer_effects.selects`, `video_layer_place.placement_at`). Its
render key holds its keys, turn and mask. A selection that covers nothing
makes an empty render without asking the add-on.

What Subtitld takes from an add-on is checked: frames of the layer,
rectangles inside the picture, PNG or WebP files inside `output_dir`.
Anything else fails the render and nothing of it is kept; so does stopping
it. Working files go to the cache folder and are removed at the end.

States (M4): no effect, not made, being made (with progress), made, out of
date. Out of date is a layer whose last render (the store remembers each
layer's latest by its id) is not its key now: it or a layer below it
changed. The panel shows the state with a make / make again / stop button
and the effect's settings; the lane draws a dotted line (not made), a
progress line (being made) or an amber line (out of date). A layer below
that has an effect and is not made stops one above it from being made.

Open: the render key does not hold the add-on's version, so a newer
version of an effect does not mark layers out of date.

## Stacking

A layer reads the picture with the layers below it applied, where they
overlap in time and place: remove the text first, then lip sync on the
clean picture. Subtitld writes that range (cropped to the region plus a
margin, lossless FFV1) as `frames_path`. Because the render key includes the
keys of the layers below, changing a lower layer marks the ones above it out
of date; making them again is the user's click, not automatic.

## Export

Done in M5 (2026-12-12), modules/video_layer_export.py:

- The layers made go into the burned-in export as a clear picture track
  (an FFmpeg concat list of PNGs: a frame for each video frame a layer
  changes, lowest layer first, each held half a frame either side of its
  time), laid over the video under the subtitles and titles. Layers not
  made or out of date are left out, as in the preview, and the export
  dialog counts them.
- Colours: the track is turned back into YUV by the matrix and range the
  preview read the video with, and the video is tagged with them before
  the overlay. FFmpeg 8 otherwise brings the overlay to the untagged
  video's colour space (BT.601) and an HD video's layers came out off
  (mean difference 7.7 against 1.1). The written file carries the tag.
- The dialog has "Video layers" and "Subtitles and titles"; unticking the
  second is the video-only export (a clean master with its layers). Alpha
  exports left layers out until 2026-12-28: they now have the same two
  choices, the layers on the clear picture in the video's colours, on by
  default; layers as clips of their own are M7.
- The export dialog's still shows them too (the clip cut from the video
  starts `layer_offset` seconds into the media).

- Burned-in video: patches go into the same FFmpeg overlay step, at full
  resolution, under the subtitle track.
- "Video only" export: the picture with its layers and no subtitles (a
  clean master).
- Editor projects (Kdenlive, Shotcut, Resolve…): each layer as a clip with
  alpha (ProRes 4444 or QuickTime PNG) on a track above the video. Later
  milestone.

## Later: proxies and our own playback

2026-12-17: scrubbed frames now come from a small all-intra copy read with
OpenCV, and the player's frames are made ready to draw off the GUI thread;
the engine stays QMediaPlayer for now (PERFORMANCE.md, which also says when
to revisit an own player).

Not in these milestones, but the design leaves room:

- A paused or scrubbed frame decoded by FFmpeg and composited by us, so a
  still is pixel-exact with no seam.
- A proxy baked from the layers in the background, played instead of the
  original while it is current. Done 2026-12-30, by stretches:
  `modules/video_layer_bakes.py` (VIDEO_ENGINE_PLAN.md, "Baked stretches").
- Our own FFmpeg-based player (a C wrapper over libav via ctypes, like the
  add-ons' engines) when cutting and joining clips comes: edit lists played
  gaplessly, one clock for video, sound, dubs and stems, layers composited
  before display. The preview's overlay drawing goes through one function
  (frame time → what to draw) so that player can call the same.

## Sharing renders

A render is made once and shared, not made again on every co-editor's
computer. A render is addressed by its render key, which every computer
works out the same way from the project and the media fingerprint, so "do
I have it" needs no coordination.

- A finished render can be packed as one **render bundle** (one file: the
  render's frames table and its images, `<key>.svlr`), hashed like media.
- **Co-editing:** a co-editor who has a render announces it in `have`
  alongside media (modules/collab_sync.py), and the others fetch it by hash
  over the same direct links and chunked transfer as media files
  (modules/collab_transfer.py), under a switch of its own, "Share video
  layer renders" (on by default, saved with the project; off, this
  computer neither sends nor fetches renders and makes its own). A
  layer whose render is on its way shows "receiving" on its lane.
- **Without co-editing:** no export or import of renders by hand (the
  user dropped it, 2026-12-13); each computer makes its own. Renders are
  never inside the .usfx (size).
- A received bundle whose key matches no layer is kept until Clear; one
  whose key matches is used at once.

As built (M6, modules/video_layer_bundles.py):

- **Bundle file:** a stored (not compressed) zip: `render.json` (format,
  version, key, media fingerprint, effect, fps, picture size, frame range,
  and per frame `[frame, x, y, w, h, picture hash]`) and
  `images/<sha256[:40]>.<png|webp>`, each picture once. Fixed names order and
  dates, so the same render gives the same bytes, and so the same hash, on
  every computer.
- **Reading checks everything first:** format and version, key shape,
  frames inside the render's range and not twice, rectangles inside the
  picture, each picture's hash and magic bytes, sizes (64 MB a picture,
  8 GB a bundle). A bundle goes into the store of the media it names,
  whatever is open; a render already here is left as it is.
- **Panel:** a Renders menu: the size kept on this computer, and "Clear
  renders this project does not use" (asks first).
- **Co-editing** (modules/collab_service.sync_renders, on the transfer
  timer): with "share video layer renders" on (collab_state
  `share_renders`, apart from "share media"), each made render is written as a bundle
  under the user cache, described like media and put on the project's
  media list as kind `video_layer` with the render key as its name, then
  announced in `have`; a layer whose key is on the media list but not here
  is fetched from a holder (the lane and panel say
  "receiving"); a bundle that comes is read in and passed on.
- **Needs subtitld.cc:** the site's `CollabMedia.Kind` has no
  `video_layer` yet, so today's site refuses the listing. The app notes the
  refusal once per connection and keeps renders local; nothing else
  changes. Adding the kind (and a migration) on the site is a separate,
  small change, not done (ask first).

## Editor projects (M7, as built)

The export dialog's Project tab has "Video layers" (on by default, offered
with the video when the project has layers with an effect).

- **Tracks:** a video track for each layer number, over the video's
  (project_export.collect, `Track.layer`); each layer made is a clip from
  its render's first frame to its last, named after its label; layers of
  one number that overlap get tracks of their own. Not made or out of date:
  left out, the dashboard says how many.
- **Clips** (video_layer_export.write_clip), written into the project's
  media folder when it is saved: full frame, clear where the layer changes
  nothing. ProRes 4444 for Final Cut Pro and DaVinci Resolve (turned into
  the video's YUV and tagged with its matrix, primaries and transfer, in
  the frames: ProRes ignores output tags), QuickTime Animation (argb) for
  Kdenlive, Shotcut and OpenShot.
- **Writers:** Kdenlive and Shotcut stack video tracks already; OpenShot's
  subtitles stay on the video's clip (under the layers); FCPXML gets the
  layers as connected clips on lanes 1 on, the captions above them.
- **Also fixed:** the project export wrote every cue as a subtitle,
  marks and video layers' labels too; only subtitles and titles now.
- **Checked:** Kdenlive and Shotcut projects played by melt (layers where
  the preview has them, the rest unchanged); Kdenlive 25.12 opened one for
  real. Shotcut and OpenShot apps not installed here; Resolve and Final Cut
  to the format only.

## Masks

Asked for by the user (2026-12-15): a video layer may have another layer
as its mask. Built in five milestones (below), drawn masks first.

### Model

A mask is a video layer whose `role` is `'mask'` (no `role`: a picture
layer, as before). It keeps a layer's time, layer number, lane and
region. It is never drawn as picture; it says where another layer shows.

    {'kind': 'video', 'role': 'mask', 'start': 2.0, 'end': 9.0, 'layer': 3,
     'mask_shape': 'ellipse', 'region': {'x': .6, 'y': .1, 'w': .3, 'h': .2}}

- **Drawn masks** have a `mask_shape`: `rect`, `ellipse` or `polygon`,
  filling the region (the whole picture when it has none). A polygon's
  points (`mask_points`, three or more `[x, y]`) are in 0..1 of the
  region, so moving or resizing the region carries them. The region may be
  keyframed (`animation['region']`, KEYFRAMES_PLAN.md): the mask follows
  something that moves.
- **Generated masks** (M5) have an `effect` instead, from an add-on effect
  that declares `"makes": "mask"` in its manifest. It is made like any
  layer (`video.patch`, the same store, render key and sharing); only the
  alpha of its patches is used: opaque where the mask is. It reads the
  video as it is, without the layers below: they may be masked by it,
  which would be a loop (found building M5).
- A mask with neither (just made, or its effect not made yet) covers
  nothing: the layers it masks show nothing.

A picture layer uses a mask with a `mask` dict:

    'mask': {'id': 'v7', 'invert': False, 'feather': 8}

- `id`: the mask's cue id. A layer whose mask is gone shows as if it had
  none (the panel says so).
- `invert`: the layer shows everywhere but the mask.
- `feather`: the mask's edge softened, in pixels of a 1080-line picture
  (scaled to the video's height), so a project looks the same at any size.
- One mask may serve several layers. Masks have no masks, so a chain or a
  loop cannot happen.

**Outside its mask's time a layer shows nothing** (decision 8), inverted
or not.

### Where it is applied

A masked layer's render is what its effect made, unmasked: its render key
does not change with its mask, so moving the mask, inverting or
feathering it shows at once without making anything again. The mask is
applied wherever the layer's patches are laid: the preview, the frames
handed to the effects of the layers above (`write_frames`), the burned-in
track and the editor clips. `modules/video_layer_masks.py` draws a mask's
matte for a frame (picture pixels, alpha) and multiplies a patch by it.

A layer above a masked one reads the masked picture, so its render key
takes the mask in: each layer below counts as its render key and, when
masked, what decides its matte (the link, the mask's shape, region, keys,
points and frames, or a generated mask's render key).

### Interface

- The layer panel: a picture layer has a Mask picker (none, or the
  project's masks by label), Invert and Feather. A mask has its shape
  (rectangle, ellipse, polygon, or a mask effect) and the key button of
  its region.
- A layer is made a mask, or a picture layer again, from the panel.
- The preview: a selected mask's shape is outlined over the picture with
  the region's handles; a polygon's points are dragged, a double-click on
  its outline adds one, a double-click on a point takes it away.
- The timeline: masks are drawn hatched in their lanes, and a masked layer
  and its mask are both marked while either is selected.

### Editor projects

The mask is baked into the layer clip's transparency, so every editor
shows the clip right without track mattes of its own.

### Effect piles (2026-12-15)

A video layer has a pile of effects, run first to last, in place of its
one effect.

- **Model**: `cue['effects']` is a list of `{'uid', 'id', 'settings'}`,
  with `'enabled': False` on an effect switched off
  (`modules/video_layer_chain.py`). A layer from before piles (`effect`,
  `effect_settings`; in USF the `effect` attribute and `settings` in the
  body) reads as a pile of its one effect. USF writes `effects` in the
  layer's JSON body. The render key holds the active effects' ids and
  settings in order: switching one off, or the uids, change nothing.
- **Built-in effects** (`subtitld/…`, `modules/video_layer_builtin.py`)
  run in the app, not in an add-on. The first is **Fill**: a colour, a
  linear gradient (its angle) or a radial one (its centre and size), with
  any number of stops, over the whole frame. It reads no picture, so a
  pile of Fill alone decodes no video.
- **Running a pile** (`modules/video_layer_render.py`): the frames are
  decoded once, only if a step reads the picture. Each step reads the
  picture with the earlier steps' patches laid over it. The steps'
  patches are merged into one a frame, and that is what is stored.
- **Masks**: a mask is the alpha of its pile's picture (a Fill radial
  gradient from white to clear is a soft spot). The drawn shapes are no
  longer offered in the panel. Older drawn masks still work. A
  "Shapes" effect for masks comes later.
- **Interface** (`interface/video_layer_pile.py`): each effect is a
  section that opens to its settings, as a speaker's options do. Its
  header holds on/off, up, down and remove, as the audio effects have
  them. An "Add effect" slot sits under them. Fill has its own editor
  (`interface/video_layer_fill.py`): a gradient bar where a click adds a
  stop, a drag moves one, dragging it off the bar removes it, and a
  double-click picks its colour. The whole-picture button, the shape
  picker, the make button and the settings dialog are gone. The region
  stays the app's own. A picture layer's mask choice is on the bottom
  line only while the timeline has a mask (or the layer still names one
  that is gone); Invert is an icon inside it, before its label, once a
  mask is picked. Feather has no control (2026-12-15): a file's feather
  is still read, kept and drawn.
  The renders' disk use, and clearing the unused ones, are on the Proxy
  tab of the video's properties.
- **Renders are made by themselves** (`Automatic`): low-resolution
  renders (at most 360 lines, `PREVIEW_HEIGHT`) for the preview, one at
  a time, masks first, then lowest layer first. A render that failed is
  not retried until the layer changes. An export makes renders at the
  video's own size first (`make_full`, from the export's thread). The
  export dialog's still uses the preview renders, or the full ones when
  only those are made.
- **Shapes** (2026-12-16, `subtitld/shapes`): a built-in effect drawing
  shapes (rectangle, ellipse, polygon), several in one effect, each a
  solid colour (see-through or not) with an edge softness. While its
  section is open, the preview edits the selected shape instead of the
  region: moved, resized, drawn again, a press on another selects it, a
  polygon's points dragged, added and taken away by double-click; a drag
  shows as it goes, kept when let go (one undo step). Live like Fill,
  masks included: a mask of Shapes (or Fill) has its matte drawn from its
  settings, so dragging a mask's shape shows at once. The masks' old drawn
  shapes are still read and drawn for the projects that have them.
- **Guides** (2026-12-16, `modules.guides`, the user's pick of a name): a
  third type of video layer beside Picture and Mask, `role: 'guide'`. It
  sits on a video lane (trimmed, moved, dragged between layers like the
  others) but is never drawn: no render, kept out of `picture_layers` and
  `below`, its pile (if it had one) left waiting. It holds a motion track
  (MOTION_TRACKING_PLAN.md) as its own `tracking`, with no links. A cue
  follows it by holding a copy of the part of the track its span covers,
  with `guide` (the guide's id), its links, smoothing, tolerance and
  anchor: a subtitle through its margins, a drawn mask through its region
  (`region.x`, `region.y` keys on the `region` rect, its size kept).
  Track motion… on a guide tracks it; on a subtitle or a drawn mask it
  tracks the guide it follows (playhead inside it) or makes one over its
  span on the lowest free layer, then opens the link dialog. Follow a guide
  (cue menu) links to any tracked guide that meets the cue's span. When a
  guide is tracked again, its track removed, or it or a follower is moved
  in the timeline, the followers are made again; one the track no longer
  meets stops following. The panel shows, in the pile's place, how long
  the track is, how many follow it, Track motion… and Remove the track.
  The timeline dashes a guide's box and draws its track across it. Not yet:
  titles and picture layers following (titles' transforms are not
  registered; a rendered layer would need a region per frame in
  `video.patch`), Shapes inside an effect following, the timing fields
  re-making followers (only timeline drags do).
- **Shapes kept as SVG** (2026-12-16, `modules.video_layer_svg`): a
  Shapes effect's settings are one SVG document, `{'svg': ...}`, stretched
  over the picture (a new one `viewBox="0 0 1000 1000"
  preserveAspectRatio="none"`). Only basic forms are edited (rect,
  ellipse/circle, polygon with no transform and a plain fill), their other
  attributes kept; any other SVG is read and drawn as Qt's renderer draws
  it (effects such as filters may be ignored), listed, removable, not
  edited. "Import SVG" brings a file in as a drawing (`<g
  subtitld:box subtitld:viewbox>`), moved and resized by its box.
  Softness stays exposed in the editor and is Subtitld's own attribute
  (`subtitld:softness`), not an SVG filter. Everything read in is checked
  by `timeline_svg.check` (no DOCTYPE, scripts, images or outside links).
  Settings from before (`{'shapes': [...]}`) are read as that document.
- **Shape keys** (2026-12-20, the user's call): a form's colour and any
  shape's softness may move, like the placement and opacity. Keys of the
  layer, under `shapes.<pile entry uid>.<shape's number>.color` and
  `.softness` (registered once as patterns, `shapes.*.*.color`: a `*`
  in a keyframe path stands for any one part, and `keyframes.properties`
  lists no pattern, so tracking offers none as a target). The document
  keeps the shape's base values; `video_layer_builtin.shapes_at` writes the
  keyed ones in for a moment. Drawn at the moment in the preview (the live
  picture's key is its steps then), a mask's live matte and a render,
  which makes a picture for each frame that differs and repeats it where
  nothing moves; the render key takes the tracks. Taking a shape away
  takes its keys and numbers the later shapes' again; a shape added comes
  last, so none moves; removing the effect takes all of its shapes' keys.
  The editor gives each line a key button for its colour and its softness,
  its values shown at the playhead and set there where they have keys.
- **Image** (2026-12-19, `subtitld/image`): a built-in effect laying a
  picture file from the computer (PNG, JPEG, WebP, BMP, GIF, TIFF) over
  the video, in the layer's region, as large as it fits there without
  changing its shape, in its middle. Added from the pile's menu, it asks
  for the file first (not added without one). On a layer with no other
  effect the layer takes the picture's own size in the middle of the video
  (at most nine tenths of it) and, with no label, the file's name; one
  undo step. Its section shows the picture, its name and size, Replace…
  and Own size. The picture is kept in the project (settings `{'data':
  base64, 'name', 'width', 'height'}`), as the canvas's is, so it opens
  where the file is not and a co-editor has it: PNG and JPEG as they are,
  others as PNG, a photo's EXIF turn applied, smaller when over 3840 a side
  or 6 MB (the XML reader takes no text over 10 MB). Render keys, the
  preview's own keys and the pile's comparisons take its light form
  (`video_layer_builtin.light`: the picture by its digest), so the same
  picture is the same render everywhere and megabytes are never compared.
  Live like Fill and Shapes, masks included (a mask of an Image is the
  picture's alpha); placement, keys and opacity move, size, turn and fade
  it like any layer.
- **Video** (2026-12-19, `subtitld/video`, `modules/video_layer_media.py`):
  a built-in effect laying a video file over the video, as Image lays a
  picture (its region, its shape kept, placement, keys, opacity, masks).
  Any video FFmpeg opens and APNG through FFmpeg; animated GIF and WebP
  through Qt (FFmpeg reads no animated WebP). Transparency kept: VP9 alpha
  (WebM, needs `-c:v libvpx-vp9` before the input), ProRes 4444,
  QuickTime Animation, PNG in MOV, APNG, GIF, WebP. A turned phone video
  comes upright. The file is referenced, not kept in the project
  (`path`, `name`, `fingerprint` and what it is); the render key takes the
  fingerprint, not the path, so the same file anywhere is the same render,
  and a co-editor without the file sees the shared render. A file moved is
  looked for by name beside the project and the video. It starts with the
  layer and loops (animations by default) or shows nothing once it ends
  (videos by default; added, the layer takes its length). The preview
  draws it frame by frame at the size it shows it (`video_layer_builtin.
  timed`), from a reader per file and size decoding ahead on its own
  thread; the render (exports, layers above) is its frames in its box, as
  WebP patches. Its section: a frame of it, name, size, length, frame
  rate, transparency or "not on this computer", Replace…, Own size, Loop,
  Fit length. Not yet: its sound, starting it from a point inside it,
  its speed.
- **Remove green screen** (2026-12-31, `subtitld/key`,
  `modules/video_layer_key.py`): the screen behind a person made
  see-through. An effect of its own in the pile, not a setting of
  Video's, working on a Video of the same pile: the nearest before it,
  else the first after. It draws nothing itself:
  `video_layer_chain.active` gives that Video its settings (`key`) and
  leaves it out. Added to a layer with no Video, it asks for one. Our
  own key, in the video engine's library (`subtitld_video.c`, "the
  key"), on the frame as the file has it, before it is made smaller: how
  much of a pixel is the screen's colour is taken off it, which gives
  its transparency and takes the green off hair and skin at once. The
  screen's colour is mapped over each frame, for one lit unevenly, and
  the colour, which a file keeps at half size, is brought up along the
  brightness. The same code in the preview and in renders (a file with a
  key is decoded by the engine's decoder there too). A file that decoder
  does not read has its frames keyed as they come. Without the library
  there is no key: it cannot be added, and a render fails rather than
  lay the screen over the video. It is in the render key when it is on;
  off, that is as it was. "Show what is kept" is a preview only.
- **Live preview** (2026-12-15): a pile of Fill alone (all its effects
  switched on in `video_layer_builtin.LIVE`) is drawn by the preview from
  its settings, so a change, and a stop dragged or a colour tried in the
  colour dialog before it is kept, shows at once; its render is still
  made, for layers above that read it and for exports. Any other layer,
  while its render is made again, shows the one made before (the store's
  `latest`), and a frame not read yet shows what was drawn for it: no
  blink out and back.

## Placement (2026-12-17, modules/video_layer_place.py)

The user's call: every video layer but a guide (picture layers and masks)
has keyframeable x, y, width, height and rotation. They are where the layer
is **laid**, not what it is made for: a render (or a live pile, or a drawn
mask's shape) is made for the layer's own region, as before, and its
patches are carried, frame by frame, to the region the keys give then,
sized to it and turned about its centre, before its mask is applied. So
moving a layer never makes it again.

    'region.x', 'region.y', 'region.w', 'region.h'   numbers, fractions of
        the picture, their base values the region's own; keys may take the
        layer off the picture (-4..5) and grow it to four times (0.001..4)
    'rotation'   an angle in degrees, clockwise; on the cue only when not 0

- Laid in the four places patches are laid: the preview
  (video_layer_patches), a render's layers below (write_frames), the export
  (video_layer_export.layer_track) and a mask's matte (drawn, made or live).
- A layer that moves may be anywhere: `cue_kinds.below` counts it under
  every layer above it, and those layers' render keys say where it is laid
  (`video_layers._below_entry`'s 'place'); its own key does not.
- The panel: X, Y, Width, Height and Rotation under the pile, as the layer
  stands at the playhead, each with its key button, so each may be linked
  to a guide from that button's menu (MOTION_TRACKING_PLAN.md). The
  preview's region outline is drawn where the layer is laid, turned; a drag
  keys the values that move and sets the region's own for the others.
- A mask's region was keyed as one 'region' track of rects (unreleased):
  `video_layer_place.adopt` splits a file's into the four tracks.
- USF: `rotation` in the video layer's body.

## Milestones

1. **Model**: `role`, `mask_shape`, `mask_points`, `mask`; cleaning and
   lookups; render keys of the layers above; masks left out of the picture
   paths (`below`, `ready_layers`, export counts); USF/USFX; co-editing (as
   cue fields); tests.
2. **Preview**: mattes of drawn masks (feathered, inverted, keyframed
   region), applied to the patches on the preview and in `write_frames`;
   shape editing on the preview.
3. **Export**: burned-in track, the export dialog's still and editor clips
   masked.
4. **Interface**: panel, timeline; 17 locales.
5. **Generated masks**: `"makes": "mask"` effects; the mock add-on gets
   one; the panel offers them to masks only.

All five built 2026-12-15 (tests/test_video_layer_masks.py). A layer
above a masked one waits for a generated mask below to be made, as it
waits for the layers below.

## Milestones

1. **Cue kind.** `kind: 'video'` with `layer`, `effect`, `effect_settings`,
   `region`; USF/USFX read and write; `subtitles()` and the other
   subtitle-only paths leave it out; the subtitles list flag; collab sync;
   tests.
2. **Lanes and panel.** One lane per layer with states; the Video layers
   panel; drawing the region on the preview. No effects yet. 17 locales.
3. **Patch store and preview drawing.** No effect is built: the store and
   drawing are proved with patches written by the tests and, on a real
   Wayland session, by a test add-on kept in the tests (coloured boxes, not
   a feature). Seam check on real footage.
4. **`video.patch` protocol**, effects in add-on manifests, making with
   progress and cancel, stacking with `frames_path`, out-of-date marking;
   checked with the test add-on (tests/addons_mock/mock_patch_addon.py).
   Done 2026-12-12.
5. **Export**: burned-in with layers, video-only export. Done 2026-12-12.
6. **Sharing renders**: render bundles and renders over co-editing links (see "Sharing renders"). Done 2026-12-13; the
   co-editing half waits for subtitld.cc to accept `video_layer` media.
7. **Editor-project export** of layers as alpha clips. Done 2026-12-13
   (see "Editor projects").

Not now (dropped for the foundation, 2026-12-12): built-in blur / pixelate
/ colour box, the on-screen text removal add-on, lip sync as a layer.

## Decisions

1. **Stacking:** chained; a layer reads the picture with the layers below
   applied; changing a lower one marks those above out of date, made again
   on a click.
2. **Name:** "Video layer" in the interface, `video` in files.
3. **First effect:** none for now; the foundation first.
4. **Region:** a fixed rectangle per cue; effects that follow something
   track it themselves inside it. Keyframed regions later.
5. **Renders and co-editors:** each computer can make a render, and renders
   are shared (see "Sharing renders") so nobody makes one again.
6. **Current whole-video lip sync:** untouched; lip sync as a layer is not
   in this plan.
7. **Text removal:** not in this plan.
8. **Masks** (2026-12-15): outside its mask's time a masked layer shows
   nothing; drawn masks first, then masks generated by add-ons. All five
   mask milestones asked for at once.
