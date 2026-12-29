# Title editor

Planned with the user (2026-12-28). Milestones 1 and 2 are done.

Today a title can be used (pick a theme, fill its slots, change its
settings, move and animate it as a whole), but making one means writing
HTML and CSS by hand. This plan is for a full motion-graphics editor inside
Subtitld that makes title themes, and lets people send them to the
subtitld.cc library.

What it builds on:

- A title theme is one self-contained HTML file (SUBTITLE_THEMES_PLAN.md,
  `src/subtitld/themes/AUTHORING.md`): manifest, CSS, markup with slots.
- `modules/themes.py` parses it, `modules/theme_sanitize.py` checks it,
  `subtitle_styles/host.js` draws it at any moment by pausing and seeking
  its CSS animations. subtitld.cc runs the same check and drawing.
- `interface/animation_dialog.py` (graph editor) and `modules/keyframes.py`
  (values, eases) for keys, and the video layers' shape, fill and image
  controls. Reuse their widgets where they fit.

## Decisions (the user, 2026-12-28)

1. **A full motion-graphics editor**, not only a "start from a design and
   adjust it" tool.
2. **People can send what they make to subtitld.cc** from the editor.
3. **One format: the HTML theme file.** No separate design or animation
   file, and no copy of the design hidden inside the HTML. The editor reads
   and writes the theme itself.
4. **An HTML/CSS code editor** is part of it, so every theme can be opened.
5. **All four platforms**, Haiku included: it has QtWebEngine (our port).
6. **"Edit design" makes a new, local version of the title.** Only the title
   it was opened from uses it; the theme it came from, and every other title
   using that theme, stay as they are.
7. **The moving middle comes right after the timeline**, before sharing and
   the advanced drawing, so nobody publishes a title that moves in the
   preview and freezes in the exported video.

## The structure

The editor can't read any CSS back into layers, but it can read CSS written
in a known structure. The file is then its own source.

| In the editor | In the file |
|---|---|
| Element | An element named by a selector that matches only it (the editor writes an `id`; an existing class will do) |
| Its name in the layer list | `data-name` |
| Group | Nested elements |
| Track | One `@keyframes` rule per element, property and part |
| Ease from one key to the next | `animation-timing-function` in the key |
| Position, rotation, scale | `translate`, `rotate`, `scale` (separate, so each has its own track) |
| Line, word or letter animation | An animation on `.line`, `.word` or `.char`, delayed by `var(--i)` |
| Fillable text or picture | `data-slot`, and a slot in the manifest |
| Setting | A manifest field and its CSS variable |

```css
#card { translate: 0 0; animation: card-translate-in 1000ms both, card-opacity-in 1000ms both; }
.theme-out #card { animation: card-translate-out 400ms both; }

@keyframes card-translate-in {
  0% { translate: -300px 0; animation-timing-function: cubic-bezier(.2, .8, .2, 1); }
}
@keyframes card-opacity-in  { 0% { opacity: 0; } 50% { opacity: 1; } }
@keyframes card-translate-out { 100% { translate: 0 400px; } }
```

**An element's own CSS is how it looks in the middle.** The intro ends there
and the outro starts there, so a title may last any length and the two
never jump.

### Checked on 2026-12-28 (milestone 1)

- Both today's checker and v26.12's accept it, `data-name` included. No
  format change is needed for the basic structure.
- 26.12 and today's source draw the four test titles alike, pixel for pixel.
- `@property` is refused as "markup inside a stylesheet", because of the
  `<` in `syntax: '<length>'`. Written `'\3c length>'` it is accepted.
  Relevant because blur, brightness and the like share the one `filter`
  property: separate tracks need registered variables.
- Any new key in `timing` is refused, today and in 26.12.

### Limits that come from the format

- **The middle is still.** An export draws one picture for all of it, so
  a loop (a pulsing dot, a drifting background) freezes there. Milestone 5
  lifts this. Until then the editor offers intro and outro keys only.
- At most 24 slots, 48 settings and 5 MB, with fonts and pictures counted.
- The drawing is cut 32 px outside the elements' boxes. The editor should
  warn when a glow or shadow reaches further.
- No JavaScript: no particles, expressions or real 3D scenes.
- A `free` ease (keyframes.py) between two different values is a CSS
  `cubic-bezier`. One that leaves and returns to the same value is not:
  use `linear(…)` points or do not offer it.

## Reading and writing the file

- **A change touches only the lines it concerns.** Moving a box must not
  reformat the file or lose comments. So the editor keeps the text and
  the position of every element, rule and declaration in it, and edits by
  replacing those ranges. It never writes the file out from a tree.
- **Opening and saving with no change gives the same bytes.**
- Neither lxml nor the checker's `html.parser` gives us CSS positions, so
  we need a small CSS tokenizer of our own. The prototype's is about 150
  lines and agrees with Chromium (milestone 1's results).
- One undo history for both views: a list of text edits.

A theme opens at one of three levels, worked out for each element:

| The theme | Canvas and timeline | Code |
|---|---|---|
| Follows the structure | Everything | Everything |
| Follows it in part | What is understood; the rest is a locked "custom code" layer | Everything |
| Does not follow it | Preview and scrubbing | Everything |

## The window

Its own window, opened from the Titles tab ("New title", "Edit design") and
from a selected title.

**Local versions** (decision 6). "Edit design" on a title copies its theme
under a new id, with a name of its own, and gives that copy to the title.

- Settled: each save makes a new version, its name kept, so undo brings the
  one before back and no title that shares it changes. The project's file
  keeps only the versions its titles use, so copies do not pile up.
- Cancelling before any change leaves no copy behind.
- A local version exists nowhere else, so **the project must carry it**.
  Today a USFX carries the user's own themes only when "include themes" is
  on (`themes.to_embed`); local versions have to go in always. A co-editor
  needs the file too, and other formats cannot hold it: say so on saving.

- **Canvas**: the title drawn by the real renderer over the current video
  frame, with handles drawn by Qt on top. Move, resize, rotate, snap,
  align, safe areas, and 16:9, 9:16 and square stages.
- **Layers**: the element tree, with name, order, visibility and lock.
- **Timeline**: intro, middle and outro, a row per track, keys to drag, and
  the graph editor for eases.
- **Properties**: the selected element's look and layout, a key button by
  each animatable value, and "let people change this" to make a setting.
- **Sample content**: try short, long and translated texts, and empty slots.
- **Code**: the file, with colours, line numbers and completion of our own
  names. Selecting in one view selects in the other. While the code is
  broken, the canvas keeps the last version that worked. `data:` contents
  are folded to `[logo.png, 84 KB]`.
- **Problems**: the theme check, live, each with its line. Markup problems
  already carry a line number; the CSS ones name only the end of the
  `<style>`, and the manifest ones have none.

**Text that grows** is what decides whether a title is reusable. Boxes size
themselves to their text by default, and each text says what it does when
it is too long: wrap, shrink or cut. CSS cannot shrink text to fit, so that
one would need a new slot option handled by host.js.

## Sending it to subtitld.cc

What exists: the website's upload wizard checks, draws and publishes a
theme. The API can browse, download, like and report themes, but **not
upload them**, so this needs site work.

What the site decides already, and the editor must say plainly:

- A theme is always public and under **CC BY 4.0**. So anyone may remix it
  with credit, and there is no licence to choose or remix switch.
- Each embedded font needs a licence from the site's list. The author
  picks it for each one.

The steps in the app: sign in if needed, choose who to publish as, name and
description, fonts' licences, a preview, publish. Then a link to its page.

- **New version**: the editor remembers the share id and asks what changed.
- **Remix**: opens a library theme as a copy that records where it came
  from; the site shows "Remixed from … by …". New on the site.
- **Privacy**: the video frame behind the canvas is never sent. The slots'
  sample texts and pictures **are** part of the file, so the last step
  lists them. Texts typed to try the design out must stay out of the file.
- Drawing on the server took 16 to 26 s when measured in November, so the
  upload answers at once and the app asks for the result.

## Milestones

1. **Structure and spike.** *Done 2026-12-28, see its results below.* Write the structure down. Make three quite
   different titles in it (a lower third, a full-screen card, a heavy
   letter animation). Prove: same bytes after open and save; a one-value
   edit changes one line; drawn right in 26.12 and today; preview and
   export speed on Linux and Haiku. **Stop and decide here**: if the
   heavy one is too slow, fix the renderer before any interface.
   For comparison, Reel Leader ran at 2.6 fps in December.
   The renderer's fixes that had to come before 2 are in the app.
2. **Code editor.** *Built 2026-12-28, see below.* The window with the code, preview, scrubbing, sample
   content and live problems. Every existing theme becomes editable.
   Subtitle themes too, as they are the same kind of file.
3. **Canvas and layers.** *Built 2026-12-28, see below.* Text, rectangles, ellipses, lines, images and
   groups; layout, alignment, slots and settings.
4. **Timeline.** *Built 2026-12-28, see below.* Tracks, keys, eases, intro and outro, and presets (fade,
   slide, wipe, typewriter, by line, word or letter).
5. **A moving middle.** *Built 2026-12-28, see below.*
6. **Sharing.** *Built 2026-12-28, not on the site yet, see below.* The site's upload API, publishing, new versions and remix.
   Site changes go to draft first, and to production only when the user
   says so.
7. **Advanced drawing.** *Built 2026-12-28, see below.* Vector paths and the pen, masks, path drawing,
   motion paths, gradients, blur and the other filters.
8. **Built-ins and docs.** *Built 2026-12-28, see below.* The built-in titles rewritten in the structure
   as starting points, drawing as they do today; the structure in
   `AUTHORING.md`, so a person or an AI can write a title that opens fully;
   a tutorial on the site. All words in 17 languages.

Milestones 2 to 5 can each be released alone. The docs for the structure
should not wait for 8 if 2 ships earlier.

## Milestone 1: results (2026-12-28)

Done as a spike in `spikes/title-editor/`: four titles (a lower third, a
full-screen card, a heavy letter animation, one with a moving middle), a
prototype reader and editor (`themedoc.py`), its test, and the benchmarks.
Nothing in the app was changed. Changes tried on a copy of the renderer are
in `timed.patch` (with its timing code) and `detect.patch`.

**Go on with the structure and the single format: yes. Fix the renderer
first.**

### Reading and writing

- 419 theme files (the built-in ones, our own designs, the test titles)
  opened, edited 25 times each and undone: the same bytes every time, with
  Windows line ends too when only opened. A one-value edit changes one line.
- The CSS reader agrees with Chromium on 14,600 rules and 34,400
  declarations.
- An edit, the file read again whole, takes 4 ms on average; 36 ms in a
  4.6 MB file.

### How many existing themes would open fully

Of 199 title themes sampled:

| The editor understands | Open fully |
|---|---|
| Only the structure as first written (ids, a track per property) | 1 |
| Also any selector matching one element, `transform` as one track, and animations under a setting | 99 |
| Also animated `::before` and `::after` | 150 |

So the canvas should understand all of these when it reads, and write only
the plain form. Subtitle themes gain far less (41 of 216): their motion is
mostly for sung words. For them the code view matters most.

### Speed today

Frames a second drawn at 1080p, without writing the PNGs, and how often the
preview had the exact frame at 1280x720 (at other times it shows an earlier
one). 25 fps is real time.

| Title | Linux | Haiku | Preview, Linux | Preview, Haiku |
|---|---|---|---|---|
| Lower third | 33 | 19 | 100% (1080p) | 100% (1080p) |
| Full-screen card | 8 | 1.7 | 72% | 40% |
| Heavy letters | 1.9 | 1.1 | 18% | 15% |
| Reel Leader (built in) | 4.4 | 1.5 | 79% | not measured |

Haiku ran in a virtual machine with 8 cores on this computer: a guide, not
what a real Haiku machine does. Times varied by a third between runs.

### What slows it down, and what fixing it gives

1. **Frames drawn again for nothing.** The helper takes the picture before
   Chromium has painted it, sees that, and draws the whole frame anew: 40 to
   60% of the captures of our two full-screen titles. Looking again a few
   milliseconds later is enough.
2. **A bug: a theme that gives `body` a position and the stage's height
   hides the frame's number** (host.js clips `body`), which host.js draws under the picture to check the capture by. Every frame is
   then drawn 6 times and taken unchecked at the end. 183 of 199 title
   themes sampled have that rule, Reel Leader and Numeral and Name among
   the built-in ones. The number has to go outside `body`.
3. **`nothing_drawn()`** looks through all 8 MB of a full frame in Python:
   40 to 70 ms. Stopping at the first pixel drawn takes about 1.
4. **PNGs**: a full frame takes 50 to 530 ms to write, and an export writes
   it twice. At quality 80 it is 43 to 110 ms; raw pixels sent to FFmpeg, 5.

With 1 to 3 on the copy, every frame compared the same as today's (163 of
163):

| Title | Linux | Haiku | Preview, Linux | Preview, Haiku |
|---|---|---|---|---|
| Full-screen card | 14.6 | 2.4 | 93% | 72% |
| Heavy letters | 3.7 | 1.7 | 43% | 42% |
| Reel Leader | 14.8 | 2.1 | 90% | 70% |

What is left in the heavy title is Chromium's blur, without a graphics card.
More pages in one helper do not help; more helpers do (4.3 fps with one, 8.4
with three, 11.8 with six), which an export can use where there is memory.
The editor should still warn about blur on many letters.

**In the app since 2026-12-28** (1 to 3, and for 4 the lighter compression in
video exports, with a full frame's picture used as it is, not written again).
A 4 s export at 1080p on Linux: full-screen card 24.6 s, now 12.6; heavy
letters 80.6, now 37.4; Reel Leader 16.5, now 8.3. Same pictures; the heavy
title's differ by one level in some frames from one run to the next, before
the changes too. The app's own version was not timed on Haiku. Several
helpers in an export, and raw pixels to FFmpeg, are left for later.

### Haiku

Draws all of them. Text comes out 2 px narrower in the lower third, and edges
differ slightly in the others, as with another font renderer.

### A moving middle

The page can tell which animations run past the intro, with nothing added to
the file: on the test title it found the one-second loop and the drift, and
nothing on the other three. Of 82 real titles, 67 are still, none loops, and
15 have an entrance that ends 10 to 250 ms after their intro. Those freeze
slightly unfinished in exports today, and would be put right by it.

Jobs then need the answer before an export lists its frames, so the page has
to be asked first.

## Milestone 2: what was built (2026-12-28)

`interface/title_editor.py` (the window), `modules/theme_doc.py` (the file
with the place of everything in it), and in `modules/themes.py` the local
versions (`local.` ids, carried by the project always), the user's own
(`mine.` ids, among their themes) and the draft the preview draws.

- Opened by a pencil beside the title's settings (saves for that title
  alone), by a pencil on every card of the Interface panel's Titles and
  Subtitles tabs, and by New title there (both save among the user's own;
  one of theirs is changed in its place).
- The code is changed only where it is typed in; its problems are listed
  with their lines, and three mistakes the check lets pass are warned of (a
  brace too many, one never closed, an animation that is not there).
- Not saved while broken. The preview keeps the last version that worked.

Left out, and known:

- A co-editor does not get a local version's file: they see the title in
  another theme until they open a saved copy of the project.
- The checker's own messages are in English only.
- Settings cannot be tried in the window; it uses the title's own.
- The title's own move, turn, size and keys are not shown in it.

## Milestone 3: what was built (2026-12-28)

`modules/theme_design.py` (the file as layers, and every change of them as
text), `interface/title_canvas.py` (the preview with handles) and
`interface/title_design.py` (the layers and the properties). The window has
two views of the one file, Design and Code, with one undo: a change in
Design is an edit of the code.

- Elements are numbered only in the copy the preview draws. The page says
  where each of them is (`host.js`, `inspect`); nothing is guessed from the
  CSS. While the mouse is down the values are tried on the page (`patch`),
  and written when it is let go.
- Canvas: select (Shift or Ctrl for more), move, size, turn, snap to the
  picture, the safe area and other layers, align, arrows, Delete, Ctrl+D.
- Layers: names, order (menu or drag), groups, hide and lock. Hiding and
  locking are for designing only and are not in the file.
- New: text, rectangle, ellipse, line, picture.
- Properties: place, size, turn, opacity, in line or by itself, what it is
  held to, text style, too long (new line, one line, cut off), group
  layout, fill, corners, border and padding; filled in for each title; and
  a button that makes a value a setting people can change.
- Selecting in the code selects the layer, and the other way round.

Left out, and known:

- Text does not shrink to fit: that needs a slot option 26.12 refuses.
- Themes whose markup is only a sample (Classic, Plain) have no layers:
  they are edited in the code.
- The title's own move, turn, size and keys are still not shown.
- While dragging, the drawing follows at about 9 to 18 pictures a second;
  the frame around the layer follows at once.

Found on the way, in the renderer every title uses:

- The number each frame is told by was misread when something of the title
  hung past the bottom of the picture at the left: such a title took 298 ms
  a frame here, now 50.
- The helper gave up a template with work still on it and never said so. It
  now gives up idle ones first, and says what it dropped.

## Milestone 4: what was built (2026-12-28)

`modules/theme_motion.py` (the CSS animations as tracks with keys, and every
change of them as text) and `interface/title_timeline.py` (the timeline under
the Design view, with the key selected in numbers beside it).

- A row for each property that moves, with its bar and keys in the intro and
  the outro, in scale; the middle takes a fixed strip. Keys and bars are
  dragged, the ends of the intro and the outro too. Double-click for a key
  more, Delete to take one out, arrows to nudge.
- A key has its moment, its value and the curve into the next one (named, Hold,
  or bent by hand). A hollow key is the layer's own look.
- A key button by each property that can move. With the time shown inside an
  animation, moving, turning or changing a layer makes a key; anywhere else it
  changes its own look, and where it slides from and to goes along.
- Ready-made, in and out: fade, slides, grow, pop, wipes, typewriter; whole,
  or by line, word or letter for a text people fill in. Those by word and the
  like fit the intro however long the text is.
- An animation several elements share is copied for the one changed. A rule
  by id would outweigh the outro another rule gives it by class: that outro is
  then written again for it.

Checked on 260 themes (7,082 changes): no other element's animation changed.
About a third of their tracks (437 of 1,481) are shown but locked, mostly
delays worked out in ways of their own; they are changed in the code.

Left out, and known:

- Only the properties the panel has a key button for can be made to move
  there; others (`filter`, `transform`) show, and their values are text.
- The keys of a text's words cannot be made on the picture, only in the
  timeline.
- Letters cut one by one lose their kerning: a pixel or so in the middle.
- No copying of keys, and no selecting several at once.

## Milestone 5: what was built (2026-12-28)

- **The page says what goes on** after the intro (`moving` in host.js), and
  `modules/theme_moves.py` which frames show the same. An export draws the
  frames that differ: one round of a loop, each frame of a drift. The
  preview keeps its pictures the same way, so a still middle is one there too.
- **No wrapping element is needed.** A loop stands first in the element's
  `animation`, in the outro's list too; a key an intro or outro does not
  write is then what the loop has at that moment, and nothing jumps.
- **In the timeline** the middle's strip has one round of a loop, or the way
  of a drift in percent. Ready-made: pulse, blink, float, sway, spin (whole,
  or by line, word or letter), slow zooms, drifts to a side, fill.
- In the middle, moving or sizing a layer changes its own look and takes what
  it does along; standing on a key, it changes the key.
- **Cost**: the pictures an export draws and about how long, in Full HD, by
  how long one takes here and how much of the picture it covers.
- An entrance that ends after its intro is now drawn to its end in exports.

Checked: at every frame, the exported pictures are the ones the preview has
(a loop, a loop with a drift, a late entrance); a 20 s title with a loop of
1 s is 60 pictures, not 500, at 25 fps.

Left out, and known:

- 26.12 exports such a title with a still middle; so do picture formats
  (PGS and the like), which cannot move.
- An intro or outro that writes its own key at the middle's side (the wipes)
  on the same property does not blend with a loop: it jumps there.
- A drift goes from the intro's end to the outro's start; one written for
  part of that is locked. Subtitles timed word by word move as before.

## Milestone 6: what was built (2026-12-28)

- **Share** in the editor, and an arrow on the card of a theme made here,
  open one window (`interface/title_share.py`, `modules/theme_share.py`):
  sign in, what it is, the site's own picture of it, publish, its link.
  Nothing is sent before Continue, and nothing is public before Publish.
- **What becomes public** is said before anything is sent: the licence, the
  words in the file and how many pictures it has.
- **Where it came from is a line in the file**,
  `<meta name="subtitld-origin" content="Xk3pQ9aZ2bT/v3">`. 26.12 passes over
  it, where it refuses an unknown key in the manifest. A copy of a theme from
  subtitld.cc gets the line, and so does a file once it is published. If the
  person may publish to that theme, Share offers its next version, or a new
  theme; if not, it is a remix, and the site credits the other theme.
- **The site** (repository subtitld.cc, branch `theme-sharing`): API
  `/theme-uploads`, `/themes` and `/themes/{id}/versions`. An upload answers
  at once; a process of its own checks and draws it. `/meta` says whether the
  site can do it, and Subtitld says so plainly when it cannot.
- A publish tried again is the same publish. A new version names the one it
  follows, so two people cannot overwrite each other unseen.

Checked against the real site and its database, run on this computer: a new
theme, the same file again (refused), its next version, and another person's
remix, with its line on the page. A theme took about 10 s to check and draw.

Left out, and known:

- The site must be put up before the app can share: until then the window
  says subtitld.cc can't receive themes yet.
- The site's preview video holds the middle for 1.6 s, so a longer loop is
  cut. Its drawing needs a Subtitld that has the moving middle.
- Published from the editor and then cancelled, the theme here does not know
  its page: the window says to save it.

## Milestone 7: what was built (2026-12-28)

- **The pen** (`interface/title_pen.py`, `modules/theme_path.py`): Add, Draw
  with the pen. Click for corners, drag for curves; the points and handles of
  a drawing can be held afterwards. A drawing is an `<svg>` with one `<path>`
  and no `viewBox`; sizing it rewrites its points, so its line keeps its
  thickness. Other SVG pictures can be placed and sized, as before.
- **Path drawing**: "Draw the line", in and out. The path has
  `pathLength="1"`, and what moves is `stroke-dashoffset`.
- **Motion paths**: `offset-path`, starting where the layer is, so 0% is the
  layer's own look. "Along its path" comes in by it, leaves by it, or goes
  along it while the title is shown.
- **Gradients**, linear and radial, for boxes, drawings and the letters of a
  title. Chromium does not paint `background-clip: text` on letters that move,
  so each smallest piece paints its own part of one gradient; `host.js` tells
  it where it is.
- **Effects**: blur, brightness, contrast, saturation, hue, grayscale, sepia,
  invert, glow or shadow. `filter` is one track. Its keys are given the same
  filters in the same order, or Chromium would not go smoothly between them.
- **Masks** use `mask-image`, which leaves `clip-path` to the wipes: ellipse,
  rounded rectangle, diamond, star, drawn with the pen, or fading to a side;
  soft or turned inside out.
- **Not cut at 32 px any more**: the renderer works out how far the filters
  and shadows of a layer reach. 26.12 still cuts there, so `AUTHORING.md`
  still says to stay within 32 px.

26.12's own checker takes a file with these effects in it.

Left out, and known:

- 26.12 does not say where a letter is, so a gradient on letters that are
  drawn one by one is not one gradient there.
- A gradient, a mask's shape and a drawing's points cannot be animated.
- A drawing is one path: no holes and no joining of shapes.
- One path per layer, for coming in, the middle and leaving.

## Milestone 8: what was built (2026-12-28)

- **The eight built-in titles** are written in the structure: every part a
  named layer, every animation a track that can be changed. Compared with
  the old files in 33 variations (settings, texts, two picture shapes), every
  frame: seven draw the same pixels. In Plain, one letter lands a pixel over
  in 3 of its 5. 26.12's checker takes all eight.
- **In the user's language**: "Edit design" and "New title" write the layer
  names and the settings' labels in the language of the interface
  (`_worded`, `theme_doc.relabelled`).
- **`AUTHORING.md`**: "Titles that open in the title editor", and a title
  starter written that way. `tests/test_theme_docs.py` checks that it opens
  whole.
- **`--check-theme`** also says how many layers and animations of a title
  the editor found, and which can be changed only in the code.
- **The site's tutorial**, "Design your own title", in 17 languages with
  pictures in each, linked with the tutorials on styles, picture layers and
  keys (theme repo, branch `tutorial-title-editor`).

## A moving middle

The middle is what lies between the intro and the outro. The preview draws
an animated title at every moment, so something moving there plays; the
exported video holds one picture for all of it. The two do not match today.

Two kinds of motion belong there:

- **Loop**: repeats with a period of its own (a pulse, a blinking dot). A
  CSS animation with `infinite`, starting when the intro ends.
- **Drift**: happens once and stretches with the title (a slow zoom, a
  progress bar). Its duration comes from `--cue-duration`.

What it needs:

- **Export** draws the middle a frame at a time. A loop alone needs only one
  period drawn, its pictures used again. A drift needs every frame.
- **No jump into the outro**, which can start at any point of a loop. Kept in
  the `.theme-out` list too, the loop carries on through the outro. A loop
  and an outro on the same property of one element clash: the editor puts
  one of them on a wrapping element.
- **How Subtitld knows.** Suggested: the page tells it which animations run
  past the intro, and their periods. Nothing is added to the manifest, and
  26.12 still opens the title, with a still middle in exports. The other
  way, a `timing` key, is refused by 26.12. Works (milestone 1's results).
- **Cost shown** in the editor, as the time an export will take.

## Left out

Lottie or After Effects import, rolling credits as a special layout,
converting old library themes automatically, sound, and editing one title
together live.

## Open questions

1. Does the first release wait for sharing (milestones 1 to 6), or go out
   with the code editor alone?
