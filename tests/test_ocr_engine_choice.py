"""Which OCR add-on reads pictures: the choice in the "Read subtitles in
pictures" window and in the import panel (subtitle tracks, text on screen).
Hidden with one add-on, one choice for the whole app with more, kept in the
settings, and used by the reading itself; an add-on turned off since falls
back to one that is on.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402
app = QApplication([])

from subtitld.interface import left_panel_import, picture_ocr_dialog  # noqa: E402
from subtitld.modules import picture_ocr, session  # noqa: E402
from subtitld.modules.addons import registry  # noqa: E402
from subtitld.modules.addons.builtin.screen_text_provider import ScreenTextProvider  # noqa: E402
from subtitld.modules.addons.builtin.subtitles_provider import SubtitlesProvider  # noqa: E402
from subtitld.modules.addons.manager import get_manager  # noqa: E402
from subtitld.modules.addons.provider import OCRProvider  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


class Engine(OCRProvider):
    def __init__(self, provider_id, name):
        super().__init__()
        self._id, self._name = provider_id, name

    id = property(lambda self: self._id)
    display_name = property(lambda self: self._name)
    is_builtin = property(lambda self: False)
    languages = property(lambda self: [])
    config_schema = property(lambda self: None)

    def recognize(self, *_args, **_options):
        pass

    def cancel(self):
        pass


def choose(box, provider_id):
    """As the user picks it from the list."""
    box.combobox.setCurrentIndex(box.combobox.findData(provider_id))
    box.combobox.activated.emit(box.combobox.currentIndex())


manager = get_manager()
print('One add-on')
manager.register(Engine('ppocr', 'PP-OCRv5 (offline OCR)'))
box = picture_ocr_dialog.EngineComboBox()
check('nothing to choose', box.isHidden(), True)

print('Three add-ons')
manager.register(Engine('tesseract', 'Tesseract OCR (picture subtitles)'))
manager.register(Engine('visionpsy2', 'VisionPsy2 OCR (picture subtitles)'))
box.refresh()
check('offered', (box.isHidden(), [box.combobox.itemData(i) for i in range(box.combobox.count())]),
      (False, ['ppocr', 'tesseract', 'visionpsy2']))
check('the one in use chosen', box.combobox.currentData(), 'ppocr')
choose(box, 'visionpsy2')
check('the choice is used', picture_ocr.ocr_provider().id, 'visionpsy2')
check('and kept in the settings', registry.default_for_task('ocr.recognize'), 'visionpsy2')

print('Turned off since')
registry.set_enabled('visionpsy2', False)
box.refresh()
check('not offered', box.combobox.findData('visionpsy2'), -1)
check('another reads', (box.combobox.currentData(), picture_ocr.ocr_provider().id), ('ppocr', 'ppocr'))
registry.set_enabled('visionpsy2', True)
box.refresh()
check('chosen again once on', box.combobox.currentData(), 'visionpsy2')

print('The window that reads a file')


class Job(QObject):
    progress, finished, failed = Signal(float, str), Signal(list, dict), Signal(str)
    made = []

    def __init__(self, engine, language):
        super().__init__()
        Job.made.append((engine.id, language))
        self.fails = len(Job.made) == 1

    def start(self):
        QTimer.singleShot(0, lambda: self.failed.emit('no') if self.fails else self.finished.emit([{'text': 'a'}], {}))

    def cancel(self):
        pass


seen = {}
window = QWidget()
window.resize(900, 700)
window.show()


def drive():
    dialog = next(widget for widget in window.findChildren(picture_ocr_dialog.utils.SimpleDialog))
    engines = dialog.findChild(picture_ocr_dialog.EngineComboBox)
    seen['message'] = any('VisionPsy2 OCR' in label.text() for label in dialog.findChildren(QLabel))
    choose(engines, 'tesseract')
    seen['renamed'] = any('Tesseract OCR' in label.text() for label in dialog.findChildren(QLabel))
    dialog.accept_button.click()
    seen['locked'] = not engines.isEnabled()
    QTimer.singleShot(100, again)


def again():
    dialog = next(widget for widget in window.findChildren(picture_ocr_dialog.utils.SimpleDialog))
    engines = dialog.findChild(picture_ocr_dialog.EngineComboBox)
    seen['unlocked'] = engines.isEnabled()
    choose(engines, 'ppocr')
    dialog.accept_button.click()


QTimer.singleShot(300, drive)
result = picture_ocr_dialog.run(window, Job, 'film.sup', 'en-us')
check('names the engine in use, then the one chosen; locked while it reads, open after a failure', seen,
      {'message': True, 'renamed': True, 'locked': True, 'unlocked': True})
check('each reading by the engine chosen then', [engine for engine, _language in Job.made], ['tesseract', 'ppocr'])
check('its result', result, ([{'text': 'a'}], {}))

print('The import panel')


def track(kind, codec, index):
    return {'kind': kind, 'codec': codec, 'index': index, 'language': 'en-us', 'language_tag': 'eng', 'title': '',
            'default': False, 'forced': False, 'hearing_impaired': False}


session.VIDEO = {'filepath': '/film.mkv', 'subtitle_tracks': [track('text', 'subrip', 0)]}
tracks = left_panel_import._SubtitleTracksPanel(SubtitlesProvider())
check('no choice for a video with text tracks alone', tracks.engine_combo.isHidden(), True)
session.VIDEO = {'filepath': '/disc.mkv', 'subtitle_tracks': [track('text', 'subrip', 0),
                                                              track('pictures', 'hdmv_pgs_subtitle', 1)]}
tracks.update()
check('offered with a picture track', tracks.engine_combo.isHidden(), False)
tracks.track_combo.combobox.setCurrentIndex(1)
choose(tracks.engine_combo, 'visionpsy2')
check('the track is named as read by it, and stays chosen',
      ('VisionPsy2 OCR' in tracks.track_combo.combobox.itemText(1), tracks.track_combo.combobox.currentIndex()), (True, 1))
screen = left_panel_import._ScreenTextPanel(ScreenTextProvider())
check('text on screen: the same choice', (screen.engine_combo.isHidden(), screen.engine_combo.combobox.currentData()),
      (False, 'visionpsy2'))
choose(screen.engine_combo, 'tesseract')
check('named in what the panel says', 'Tesseract OCR' in screen.info_label.text(), True)
tracks.update()
check('and in the other panel once shown', (tracks.engine_combo.combobox.currentData(),
      'Tesseract OCR' in tracks.track_combo.combobox.itemText(1), tracks.track_combo.combobox.currentIndex()),
      ('tesseract', True, 1))

check('no field open as a window of its own', [type(widget).__name__ for widget in app.topLevelWidgets()
      if widget.isVisible() and widget not in (window, box)], [])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All checks passed.')
sys.exit(1 if fails else 0)
