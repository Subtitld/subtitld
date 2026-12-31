"""The timeline's hairline over what is still being rendered for smooth
playback (Timeline._paint_rendering): one pixel, just below the row of buttons
that covers the timeline's top, dotted where
it waits, whole on the stretch being made, gone once nothing is left. Painted
by the real Timeline, and read back pixel by pixel; what there is to render
is told by a stand-in here, by the real helper in test_video_layer_bakes.py.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, types
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QImage, QRegion
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
app = QApplication([])
from subtitld.modules import session
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


stretches = []


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(1000, 200)
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.preview_panel_player = types.SimpleNamespace(
            is_paused=lambda: True, seek=lambda position: None,
            _video_layer_patches=types.SimpleNamespace(rendering=lambda: list(stretches)))


ZOOM = 50
session.CONFIG = {'timeline': {}, 'playback_speed': 1.0, 'repeat_activated': False}
session.VIDEO = {'filepath': '', 'framerate': 25, 'duration': 20.0, 'samplerate': 48000}
session.SUBTITLE = Subtitle(segments=[{'start': 3.0, 'end': 5.0, 'text': 'Under it'}])
session.SUBTITLE.position = 19.0
host = Host()
scroll = timeline.TimelineScroll()
widget = timeline.Timeline()
scroll.setWidget(widget)
host.layout().addWidget(scroll)
host.show()
widget.resize(int(20 * ZOOM), 180)
widget.width_proportion = ZOOM
app.processEvents()


def painted(region=None):
    image = QImage(widget.size(), QImage.Format_ARGB32)
    image.fill(0xff202020)
    if region is None:
        widget.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    else:
        widget.render(image, region.topLeft(), QRegion(region), QWidget.RenderFlag.DrawChildren)
    return image


def changed(before, after):
    """{row: [columns]} of the pixels that are not the same."""
    out = {}
    for y in range(after.height()):
        columns = [x for x in range(after.width()) if before.pixel(x, y) != after.pixel(x, y)]
        if columns:
            out[y] = columns
    return out


print('nothing to render')
nothing = painted()
print('one stretch being made, one waiting')
stretches[:] = [(2.0, 4.0, True), (6.0, 8.0, False)]
both = painted()
lines = changed(nothing, both)
ROW = timeline.COVERED
check('one pixel high, just below what covers the top', list(lines), [ROW])
columns = lines.get(ROW, [])
check('whole over the one being made', [x for x in columns if x < 250], list(range(100, 200)))
waiting = [x for x in columns if x >= 250]
check('a dot in three over the one that waits', waiting, list(range(300, 400, 3)))


def off(x):
    return sum(abs(a - b) for a, b in zip(both.pixelColor(x, ROW).getRgb(), nothing.pixelColor(x, ROW).getRgb()))


check('the one being made stands out more', off(150) > off(300) > 0, True)

print('painted a strip at a time, as when it plays')
strip = QRect(310, 0, 41, widget.height())
part = painted(strip)
check('its dots where they were', [part.pixel(x, ROW) for x in range(310, 351)], [both.pixel(x, ROW) for x in range(310, 351)])

print('a stretch too short for a pixel, and all of it done')
stretches[:] = [(2.0, 2.001, True)]
check('still seen', changed(nothing, painted()), {ROW: [100]})
stretches[:] = []
check('gone', changed(nothing, painted()), {})

print('no preview, or one without the engine')
host.preview_panel_player._video_layer_patches = None
check('nothing drawn, nothing wrong', (changed(nothing, painted()), getattr(widget, '_last_paint_error', None)), ({}, None))

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
