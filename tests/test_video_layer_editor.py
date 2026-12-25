"""The subtitles panel's editor with a video layer selected, in the window.

- A video layer has no text box: its pile of effects takes the text box's
  place, from its top left.
- The line under it has, at its right, the layer's type (picture or mask)
  and then its layer; at its left a picture layer's mask, not a mask's, and
  only while the timeline has a mask; and no subtitle's theme, speaker or
  formatting. Invert is inside the mask's choice, before its label, once a
  mask is picked; no Feather.
- A subtitle selected again has its text box back, and none of it.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
sys.argv = sys.argv[:1]  # subtitld.__main__ parses the command line on import
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import cue_ids, cue_kinds, session
from subtitld.modules.addons import installer
from subtitld.modules.segment import Subtitle
from subtitld.interface import left_panel_subtitleslist
from subtitld import __main__ as subtitld_main

installer.fetch_catalog = lambda force_refresh=False, **_kwargs: {}

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


window = subtitld_main.Window()
window.resize(1400, 900)
window.show()
subtitle = {'start': 0.0, 'end': 1.0, 'text': 'Hello'}
video = cue_kinds.new_video_layer(2.0, 3.0, layer=1)
session.SUBTITLE = Subtitle(segments=[subtitle, video])
cue_ids.ensure_ids(session.SUBTITLE.segments)
subtitle, video = session.SUBTITLE.segments
panel = window.left_panel_subtitleslist_video_layer_panel
text_box = window.left_panel_subtitleslist_textedit
bottom_line = window.left_panel_subtitleslist_textedit_bottom_line
editor = window.left_panel_subtitleslist_bottom_panel


def shows(widget):
    """Shown in the editor (the window itself is on its start screen)."""
    return widget.isVisibleTo(editor)


def select(cue):
    session.SUBTITLE.selected = cue
    left_panel_subtitleslist.update(window)
    app.processEvents()


def shown_on_line():
    """The bottom line's widgets that show, left to right (the formatting
    row stays on the line, empty, when its bar is hidden)."""
    widgets = [bottom_line.itemAt(i).widget() for i in range(bottom_line.count())]
    empty = window.left_panel_subtitleslist_formatting_row
    if not shows(window.left_panel_subtitleslist_formatting_bar) and not shows(empty.more):
        widgets.remove(empty)
    return [w for w in widgets if w is not None and shows(w)]


print('a video layer selected')
select(video)
check('no text box; its choices in its place',
      (shows(text_box), shows(panel), window.left_panel_subtitleslist_bottom_panel.layout().indexOf(panel)
       - window.left_panel_subtitleslist_bottom_panel.layout().indexOf(text_box)), (False, True, 1))
check('its pile starts at the top left', (panel.pile_scroll.x() <= 8, panel.pile_scroll.y() <= 8), (True, True))
check('the pile: its button that adds an effect shown', shows(panel.pile.add_button), True)
check('no mask in the timeline: no mask to pick; its type, then its layer at the right; nothing else',
      shown_on_line(), [panel.strip])
check('in that order', [panel.strip.layout().itemAt(i).widget() for i in range(2)],
      [panel.type_selector, panel.layer_selector])
right_edge = panel.strip.mapTo(window, panel.strip.rect().topRight()).x()
line_edge = window.left_panel_subtitleslist_bottom_panel.mapTo(
    window, window.left_panel_subtitleslist_bottom_panel.rect().topRight()).x()
check('at the right of the line', line_edge - right_edge <= 12, True)
check('the layer and type are not among its choices', (panel.layer_selector.parent() is panel.strip,
                                                        panel.type_selector.parent() is panel.strip), (True, True))

row = window.left_panel_subtitleslist_formatting_row
row.resize(10, row.height())
row.relayout()
check('no formatting, so no "…" however narrow the line', shows(row.more), False)

print('a mask selected')
mask = cue_kinds.new_video_layer(4.0, 5.0, layer=2)
mask['role'] = cue_kinds.MASK_ROLE
session.SUBTITLE.segments.append(mask)
cue_ids.ensure_ids(session.SUBTITLE.segments)
select(session.SUBTITLE.segments[-1])
check('a mask has no mask to pick: its type and layer alone', shown_on_line(), [panel.strip])
select(video)
check('a mask in the timeline: the picture layer\'s mask at the left of the line', shown_on_line(),
      [panel.mask_box, panel.strip])
check('with room round it', panel.mask_box.layout().contentsMargins().left() > 0, True)
check('the mask is not among the choices above', panel.layout().indexOf(panel.mask_box), -1)
check('no invert until a mask is picked', shows(panel.invert_button), False)
combo = panel.mask_selector.combobox
combo.setCurrentIndex(1)
combo.activated.emit(1)
app.processEvents()
panel.mask_selector.layout().activate()
invert_x = panel.invert_button.mapTo(panel.mask_selector, panel.invert_button.rect().topLeft()).x()
check('picked: invert inside the choice, before its label', (shows(panel.invert_button),
      panel.invert_button.parent() is panel.mask_selector, invert_x < panel.mask_selector.label.x()), (True, True, True))
check('no feather', hasattr(panel, 'feather_selector'), False)

print('a subtitle selected again')
select(subtitle)
check('its text box back, the video layer\'s choices gone',
      (shows(text_box), shows(panel), shows(panel.strip), shows(panel.mask_box)), (True, False, False, False))

print('with translations shown')
translation_box = window.left_panel_subtitleslist_translation_textedit
options = session.CONFIG.setdefault('translation', {}).setdefault('engine_options', {})
options['show_translations'] = True
select(video)
check('a video layer has no translation box, which would leave a gap under its panel', shows(translation_box), False)
for role in ('mask', 'guide'):
    other = cue_kinds.new_video_layer(2.0, 3.0, layer=5)
    other['role'] = role
    check(f'(a {role})', (cue_kinds.is_mask(other), cue_kinds.is_guide(other)), (role == 'mask', role == 'guide'))
    session.SUBTITLE.segments = cue_ids.ensure_ids([subtitle, video, other])
    select(next(cue for cue in session.SUBTITLE.segments if cue.get('role') == role))
    check(f'nor has a {role}', shows(translation_box), False)
select(next(cue for cue in session.SUBTITLE.segments if cue_kinds.is_subtitle(cue)))
check('a subtitle has it', shows(translation_box), True)
options['show_translations'] = False

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
