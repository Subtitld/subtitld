"""Remove green screen in a video layer's pile (interface.video_layer_key,
interface.video_layer_pile): offered among the effects and nowhere else, not
in Video's section; added, the screen's colour is
found in the Video it works on; on a layer with none, a file is asked for
and both are put, one undo step; a slider dragged is previewed and kept once
let go; what is kept can be looked at and is never kept itself; the colour
picked with a click; switched off, moved, taken away, its Video taken away;
another file in its Video's place; no library.

Skipped without the video engine's library (packaging/video-engine/build.sh).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
from subtitld.interface import translation, video_layer_key as key_ui, video_layer_video  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
from subtitld.modules import config, cue_ids, cue_kinds, history, session, video_layer_builtin as builtin, \
    video_layer_chain, video_layer_key, video_layer_media  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


if not video_layer_key.available():
    print('skipped: no library with the key here')
    sys.exit(0)
folder = tempfile.mkdtemp()


def film(name, graph):
    path = os.path.join(folder, name)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', graph, '-c:v', 'libx264', '-crf', '12',
                    '-pix_fmt', 'yuv420p', path], check=True)
    return path


BOX = 'drawbox=x=120:y=60:w=80:h=120:color=0xC89682:t=fill'
green = film('green.mp4', f'color=0x32AA41:size=320x180:rate=10:duration=2,{BOX}')
plain = film('plain.mp4', f'color=0x505050:size=320x180:rate=10:duration=2,{BOX}')
if not session.CONFIG:
    session.CONFIG = config.Config(os.path.join(_xdg, 'config.json'))
session.CONFIG.load_defaults()
session.VIDEO = {'filepath': plain, 'framerate': 10.0, 'duration': 20.0, 'width': 320, 'height': 180}
layer = cue_kinds.new_video_layer(1.0, 3.0, layer=1)
session.SUBTITLE = Subtitle(segments=[layer])
cue_ids.ensure_ids(session.SUBTITLE.segments)
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = cue
translation.set_language('en_US')
panel = VideoLayerPanel(lambda: cue)
panel.resize(460, 700)
panel.show()
panel.refresh()


def pick(path):
    video_layer_video.ask_video = lambda parent: video_layer_media.probe(path)[0] if path else None


def put(path):
    pick(path)
    panel.pile.add(builtin.VIDEO)
    app.processEvents()


def editor():
    app.processEvents()
    return [found for found in panel.pile.findChildren(key_ui.KeyEditor) if not found.isHidden()
            and found.window() is panel][-1]


def entry_of(effect):
    return next((entry for entry in video_layer_chain.effects_of(cue) if entry['id'] == effect), None)


def kept():
    return (entry_of(builtin.KEY) or {}).get('settings')


def uid():
    return entry_of(builtin.KEY)['uid']


def drawn():
    """The key the layer is drawn with."""
    return next(settings.get('key') for effect, settings in builtin.live_settings(cue) if effect == builtin.VIDEO)


def is_screen(color):
    color = QColor(color)
    return abs(color.red() - 50) < 12 and abs(color.green() - 170) < 12 and abs(color.blue() - 65) < 12


print('where it is')
panel.pile._fill_add_menu()
menu = {action.text(): action for action in panel.pile.add_menu.actions()}
check('among the effects', menu['Remove green screen'].isEnabled(), True)
put(green)
check("not in Video's section", panel.pile.findChildren(key_ui.KeyEditor), [])

print('added')
steps = len(history.ALL_HISTORY)
menu['Remove green screen'].trigger()
check('on top of the Video', [entry['id'] for entry in video_layer_chain.effects_of(cue)], [builtin.VIDEO, builtin.KEY])
check('with the colour of the screen', is_screen(kept()['color']), True)
check('the others as they come', [kept()[name] for name in key_ui.SLIDERS],
      [video_layer_key.DEFAULTS[name] for name in key_ui.SLIDERS])
check('one step', len(history.ALL_HISTORY) - steps, 1)
check('its section open, with nothing to say', (editor().isVisible(), editor().note.isHidden()), (True, True))
check('the layer is drawn with it', drawn(), kept())
check("and the Video's own settings are as they were", 'key' in entry_of(builtin.VIDEO)['settings'], False)
history.history_undo()
panel.refresh()
check('undone', (kept(), drawn()), (None, None))
history.history_redo()
panel.refresh()
check('done again', drawn(), kept())
controls = editor()

print('a slider')
steps = len(history.ALL_HISTORY)
slider = controls.sliders['strength']
slider.setSliderDown(True)
for value in (52, 60, 66):
    slider.setValue(value)
check('dragged: previewed, not kept', (builtin._previewing[uid()]['strength'], drawn()['strength'], kept()['strength']),
      (66.0, 66.0, 50.0))
slider.setSliderDown(False)
check('let go: kept, nothing previewed', (kept()['strength'], uid() in builtin._previewing), (66.0, False))
check('one step for all of it', len(history.ALL_HISTORY) - steps, 1)
QTest.keyClick(controls.sliders['softness'], Qt.Key_Left)
check('by the keyboard: kept at once', kept()['softness'], 79.0)
check('its number beside it', controls.numbers['softness'].text(), '79')

print('looking at what is kept')
controls = editor()
controls.matte_box.click()
check('previewed', (builtin._previewing[uid()]['matte'], drawn()['matte']), (True, True))
QTest.keyClick(controls.sliders['spill'], Qt.Key_Left)
check('still, after a change', (builtin._previewing[uid()]['matte'], builtin._previewing[uid()]['spill']),
      (True, 99.0))
check('and never kept', bool(kept().get('matte')), False)
panel.hide()
app.processEvents()
check('over when the panel goes', (uid() in builtin._previewing, controls.matte_box.isChecked()), (False, False))
panel.show()
app.processEvents()
controls = editor()
controls.matte_box.click()
panel.pile.refresh(force=True)
check('and when the pile is built again', uid() in builtin._previewing, False)

print('the colour')
asked = []


def click(picker):
    asked.append(picker)
    picker.show()
    app.processEvents()
    QTest.mouseClick(picker.picture, Qt.LeftButton, pos=QPoint(*where))
    return picker.color is not None


key_ui.ScreenPicker.exec = click
where = (320, 200)          # the box in the middle of it, the picture twice the file's size at most
editor().pick_button.click()
picked = QColor(kept()['color'])
check('the one clicked', abs(picked.red() - 200) < 8 and abs(picked.blue() - 130) < 8, True)
check('the whole picture is there to click', (asked[0].picture.size() == asked[0].picture.image.size(),
                                              asked[0].width() >= asked[0].picture.width()), (True, True))
check('in the picture with its screen', QColor(asked[0].picture.color_at(20, 20)).green() > 150, True)
editor().find_button.click()
check('Find: the screen\'s again', QColor(kept()['color']).green() > 150, True)

print('off, moved, taken away')
before = kept()
panel.pile._set_enabled(uid(), False)
check('off: drawn without it, its settings kept', (drawn(), kept()), (None, before))
panel.pile._set_enabled(uid(), True)
check('on again: as it was', drawn(), before)
panel.pile._move(uid(), -1)
check('before the Video, it still works on it', ([entry['id'] for entry in video_layer_chain.effects_of(cue)], drawn()),
      ([builtin.KEY, builtin.VIDEO], before))
panel.pile._remove(entry_of(builtin.VIDEO)['uid'])
check('its Video taken away: nothing to draw, and it says so', (video_layer_chain.has_effects(cue),
      editor().note.text() == translation._('video_layer.key.no_video'), editor().controls.isEnabled()), (False, True, False))
put(green)
check('one put again: it works on it', (drawn(), editor().controls.isEnabled(), editor().note.isHidden()),
      (before, True, True))
panel.pile._remove(uid())
check('taken away', drawn(), None)

print("another file in its Video's place")
panel.pile.add(builtin.KEY)
before, video = kept(), entry_of(builtin.VIDEO)['uid']
panel.pile._set_settings(video, video_layer_media.probe(plain)[0])
check('the file is the new one, the effect as it was',
      (entry_of(builtin.VIDEO)['settings']['name'], drawn()), ('plain.mp4', before))

print('on a layer with no video')
video_layer_chain.set_effects(cue, [])
panel.pile.refresh(force=True)
pick(None)
panel.pile.add(builtin.KEY)
check('no file picked: nothing added', video_layer_chain.effects_of(cue), [])
pick(green)
steps = len(history.ALL_HISTORY)
panel.pile.add(builtin.KEY)
check('one asked for, and both put', ([entry['id'] for entry in video_layer_chain.effects_of(cue)],
                                      is_screen(drawn()['color'])), ([builtin.VIDEO, builtin.KEY], True))
check('in one step', len(history.ALL_HISTORY) - steps, 1)

print('a video with no screen')
video_layer_chain.set_effects(cue, [])
panel.pile.refresh(force=True)
pick(plain)
panel.pile.add(builtin.KEY)
check('said, and a colour to begin with', (editor().note.text() == translation._('video_layer.key.not_found'),
                                           editor().note.isHidden(), kept()['color']),
      (True, False, video_layer_key.DEFAULTS['color']))

print('no library')
video_layer_key.available = lambda: False
panel.pile.refresh(force=True)
check('its controls are off, and why is said', (editor().controls.isEnabled(), editor().note.isHidden()), (False, False))
panel.pile._fill_add_menu()
check('and it is not to be added', next(action.isEnabled() for action in panel.pile.add_menu.actions()
                                        if action.text() == 'Remove green screen'), False)
panel.close()
video_layer_media.close_all()

print(f'\n{len(fails)} failed: {fails}' if fails else '\nall passed')
sys.exit(1 if fails else 0)
