# Keyframe animation

Planned with the user (2026-12-15). All four milestones are built: modules/keyframes.py and
interface/keyframe_widgets.py, with tests/test_keyframes.py,
test_keyframes_cues.py, test_keyframes_render.py and test_keyframe_widgets.py.
No property is animatable yet: each use registers its own. The user's
answers are under "Decisions"; all four milestones are in the foundation.

Several things in Subtitld will need values that change over a cue's time:
a subtitle that slides in along keyframed positions, a video layer whose
region follows a face or moving text, masks, texts and elements on the
video layer. This plan is only for the **foundation** they all share. No
property is made animatable here: not subtitle placement, not a layer's
region. Each comes later as its own small change built on this.

What it builds on:

- Cues are dicts in `SUBTITLE.segments`, with optional dicts that are absent
  unless something was said: `position` (modules/position.py), `look`
  (modules/look.py), `region` and `effect_settings` (video layers),
  `title_transform` (titles). A cue that never animates must stay exactly as
  it is today, in memory, in files and on the wire.
- Word times are already counted from the cue's start (modules/segment.py),
  so moving a cue moves its words. Keyframes should do the same.
- Co-editing sends `cue.set` with a field and a whole value
  (modules/docops.py, whose home is subtitld.cc). A new dict field on a cue
  travels without any change there.
- USF carries Subtitld's own dicts as JSON attributes
  (`subtitldcc:title-settings='{…}'`), so older apps skip them.
- The HTML renderer (subtitle_styles/host.js) already draws a cue at a given
  offset into it (`job.offset`, animations paused and seeked), and the
  preview cache keeps animated themes at about 35 fps.

## Data model

A cue that animates something has an `animation` dict: one **track** per
animated property, named by its path in the cue.

    {'start': 12.0, 'end': 15.0, 'text': '...',
     'position': {'h': '10%', 'v': '8%'},
     'animation': {
         'position.v': [
             {'t': 0.0, 'value': '-20%', 'ease': 'ease-out'},
             {'t': 0.4, 'value': '8%'}],
         'region': [
             {'t': 0.0, 'value': {'x': 0.1, 'y': 0.8, 'w': 0.3, 'h': 0.1}},
             {'t': 2.0, 'value': {'x': 0.5, 'y': 0.7, 'w': 0.3, 'h': 0.1}, 'ease': 'linear'}]}}

- A **key** is a time `t` in seconds from the cue's start, a `value`, and an
  optional `ease`: how the value travels from this key to the next.
  Seconds, not frames, as every other time in Subtitld; the interface snaps
  to frames when placing keys.
- Before the first key the value is the first key's; after the last, the
  last key's. A track with one key is a constant.
- The plain field (`position.v` above) stays the cue's **base value**: what a
  format with no animation writes, and what the cue holds when its
  animation is switched off or dropped.
- No `animation` (or an empty one) means nothing animates; `clean()` drops
  empty tracks and the dict when it empties, as `position.store` does.

### Values

How a value is interpolated depends on its type, which the property's
registration (below) declares:

| type     | example                         | between two keys            |
|----------|---------------------------------|-----------------------------|
| number   | `0.5`                           | linear in the number        |
| angle    | `45`                            | as a number (no wrapping)   |
| length   | `'10%'`, `'24'` (px of 1080)    | in the keys' unit; mixed units go through % |
| point    | `{'x': .2, 'y': .8}`            | each coordinate             |
| rect     | `{'x', 'y', 'w', 'h'}`          | each coordinate             |
| colour   | `'#aarrggbb'`                   | each channel, premultiplied |
| discrete | anything else (`'nowrap'`, bool) | holds until the next key   |

### Easing

`ease` names CSS's timing functions, so the renderer and Python agree:
`linear` (default), `ease`, `ease-in`, `ease-out`, `ease-in-out`,
`cubic-bezier(x1, y1, x2, y2)`, `steps(n, jump-end|jump-start|…)` and
`hold` (keeps the value until the next key). An overshooting bezier (y
outside 0..1) is allowed, for a bounce.

### Motion paths

A point (and a rect's x, y) may travel along a curve instead of a straight
line. The key it leaves and the key it reaches may each carry a handle, as
in After Effects: `'out': {'x': dx, 'y': dy}` on the first, `'in': {…}` on
the second, offsets from the key's own point in the same units. With no
handles the path is a straight line. The ease then says how fast the point
moves **along** the curve: the curve is measured by its length (a table of
lengths, made once per pair of keys) so a linear ease is an even speed and
not bunched where the handles are long.

### Properties

Each place that animates something registers its properties once:

    keyframes.register('position.v', type='length', cues=('subtitle',),
                       clamp=None, label='Vertical position')

The registry says which paths a cue kind may animate and with what type; an
unknown path in a file is kept (a newer app's) but not evaluated. The
foundation ships the registry with no entries but those its tests use.

## The engine (pure Python, standard library only)

`modules/keyframes.py`, with nothing from Qt, so the CLI, export, video-layer
renders and subtitld.cc could all use it:

- `clean(animation)`: keys sorted, duplicates by time merged, bad keys and
  unknown eases dropped, values checked against their type.
- `value_at(cue, path, t)`: the property at `t` seconds into the cue, the
  base value when it does not animate.
- `resolved(cue, t)`: a copy of the cue with every animated property set to
  its value at `t` — what the renderer, export and the region of a video
  layer read, so none of them has to know about keyframes.
- `animates(cue, path=None)`, `key_times(cue)` (for drawing diamonds and
  jumping between keys), `sample(cue, path, times)`.
- Editing: `set_key`, `remove_key`, `move_key`, each returning a new
  `animation` dict, so undo and co-editing see one `cue.set`.

### When the cue changes

- **Moved**: nothing to do, the keys are counted from its start.
- **Cut in two** (`subtitles.py` cut): each half keeps the keys inside it,
  re-based to its own start, plus a key made at the cut with the value
  there, so the motion carries on unbroken across the two.
- **Joined**: the second cue's keys shift by the first's length.
- **Lengthened or shortened**: keys keep their seconds from the start; a key
  with `'from': 'end'` counts back from the end instead (`'t': 0.5` is half
  a second before it), so a slide-out stays the last half second however
  long the cue is. A key past the end is kept, not reached.
- Subtitld has no copy and paste or duplicate of cues yet; whichever comes
  must carry `animation` along.

Built (milestone 2): `keyframes.split` and `keyframes.join`, used by
`slice_subtitle` and both merges. Eases and curves are cut exactly (a CSS
bezier cut in two is two CSS beziers, a curve's handles are cut the same
way); steps are kept on both halves, not exact. In a join, a property only
one cue animates holds the other cue's base value in its part, and the gap
between them holds the first's end. Cutting now records one undo step (it
took two before, and one undo left the first half cut short).

## Files and the wire

- USF: `<subtitle subtitldcc:animation='{…}'>`, read and written like
  `title-settings`. A file without it reads as before.
- Every other format writes the base value, as it does today. Turning
  keyframes into ASS `\move`/`\t`, TTML `<animate>` or WebVTT is later and
  per property.
- Co-editing: `animation` is a cue field like any other, sent whole with
  `cue.set`. Two people changing different keys of the same cue at once:
  the last one wins (decision 4).
- Undo: one edit is one `cue.set`, so undo needs nothing new.

## Milestones

1. **Engine**: `modules/keyframes.py` — types, easing (a CSS bezier solver),
   interpolation, `clean`, `value_at`, `resolved`, editing helpers, the
   registry. Tests against values worked out by hand and against the
   numbers browsers give for the CSS eases.
2. **Cues**: `animation` carried by cut, join, copy and paste, duplicate and
   `_kind_fields`; read and written in USF; carried by co-editing and the
   project file. Tests for each, and a round trip of a file that has no
   animation, byte for byte.
3. **Renderer bridge** (decision 3): how an animated value reaches the
   preview and burned-in export per frame, and how the preview cache treats
   a cue whose look changes over time.
   Built: the renderer's jobs are made from the cue as it stands at the
   moment (`SubtitleRenderer.keyframes`): the preview on the cue's own
   grid of frames, as for an animated style, so frames rendered ahead are
   the frames asked for, and a held value is one layer; a video export at
   the moment itself; pictures for a file (and the export dialog's preview
   of them) with the base values. `keyframes.motion` gives the jumps and
   the spans that move: a video export is a picture a frame through those
   spans, one held from each jump, as for words timed one by one. A cue
   whose keys move is rendered ahead a frame at a time, not in the
   whole-project pass. A video layer's region is not drawn by this path:
   its placement's keys (x, y, width, height, rotation) carry its patches
   where they are laid, never what it is made for (VIDEO_LAYERS_PLAN.md,
   Placement).
4. **Shared interface pieces** (decision 1): a key button for any property
   field (add a key here, remove it, show whether the playhead sits on a
   key), key diamonds on a cue in the timeline, and jump to the previous or
   next key.

   Built: `keyframe_widgets.KeyframeButton(path, cue, value=None)`, for
   a panel to put beside a property's field: off (dim hollow diamond),
   between keys (amber outline), on a key (filled); a click puts a key at
   the playhead (the first holds the value there, or the panel's `value()`
   when the cue holds none) or takes the one there away, one undo step
   each; its menu removes the animation, the base value kept. A field's
   edit goes through `keyframes.edit_value` (a key while animated, the base
   value otherwise). Keys go on the cue's grid of frames
   (`keyframes.time_in`). The timeline draws a mark per key on an
   animated cue, hollow, filled on the selected one, as the look says
   (`timeline_style`'s "keyframes" box settings, so every timeline theme
   has them: `show_keys`, `key_shape` diamond/circle/square/tick,
   `key_svg`, `key_size`, `key_position` bottom/middle/top, and the box's
   text colours unless `key_color_from` is `own`); along the bottom they
   sit clear of the review state's bar. Alt+Right and
   Alt+Left go to the next and previous key: the selected cue's when it
   animates anything, else any cue's. Words in all 17 languages.

**First use, a subtitle's margins** (branch keyframe-margins, the user's
decisions 2026-12-15): `position.h` (across) and `position.v` (up or
down) are registered as lengths, each with keys of its own, not one point.
`position.at` is where a subtitle stands at a moment; `set_margins` keys a
margin that moves and places one that does not. The margins menu shows
the numbers at the playhead with a key button beside each; a drag on the
preview starts from where the subtitle stands and keys a margin that
moves. Picking one of the nine places, the reset and clearing take the
margin keys away, as they would be counted from another edge. ASS writes
the first stretch of the motion as `{\move(x1,y1,x2,y2,t1,t2)}`, linear
and straight, eases and middle keys left out, and reads a `\move` back as
two keys on each margin it moves; other formats write the base place.

**The animation dialog and free handles** (the user's decisions
2026-12-15): a graph editor after Blender's (`interface/animation_dialog.py`),
opened by a double-click on a key in the timeline or "Edit the animation…"
in a key button's menu. Live in the preview, OK keeps it as one step to
undo, Cancel puts the animation back with no step. The user chose free
handles over CSS eases alone, so the key format grew: a number, angle or
length eased `free` travels along the bezier of its keys' `hout` and `hin`
handles, in seconds and value (a length's in percent), and a hold can
wander. A CSS ease turns into the handles that draw the same curve
(`css_handles`); a cut splits a free curve exactly; joining a cut cue keeps
the in-handle at the joint (a point's spatial one too, which was lost
before). An older Subtitld reads `free` as linear.

**A subtitle's rotation** turns as well (2026-12-15): the angle at
`position.rotate.z` (the one rotation the menu offers), its key button
beside it in the margins menu. Its keys are not the alignment's, so
picking one of the nine places keeps them; the reset and clearing take
them away. ASS writes the first stretch of the turn as
`{\frzA\t(t1,t2,\frzB)}` and reads one back as two keys.

After this, each use is its own change: subtitle placement (register
`position.h`, `position.v`, the rotations, and the drag in the preview sets
keys), a video layer's region, title transforms, the opacity of a look.

## Decisions (the user, 2026-12-15)

1. **How far the foundation goes**: all four milestones: engine, cues,
   renderer bridge and the shared interface pieces, still without making any
   real property animatable.
2. **Lengthening or shortening a cue**: keys keep their seconds from the
   start, and a key may count from the end (`'from': 'end'`).
3. **Where values are worked out**: Python, per frame; the renderer gets the
   resolved cue. No second engine in host.js.
4. **Co-editing**: the whole `animation` per `cue.set`, no subtitld.cc
   change; the last writer wins per cue.
5. **Motion paths**: curves are in the foundation (handles on keys, speed
   along the curve's length), not only straight lines.
