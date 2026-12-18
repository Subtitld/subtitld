import os
import subprocess

from PySide6.QtWidgets import QVBoxLayout, QWidget, QLabel, QCheckBox, QStackedWidget, QHBoxLayout, QPushButton, QApplication
from PySide6.QtCore import Qt, QSize, QTimer, Signal

from subtitld.interface import theme
from subtitld.interface import left_panel
from subtitld.interface import utils
from subtitld.interface import spelling_highlighter
from subtitld.interface import translation
from subtitld.interface.translation import _
from subtitld.interface.scope_selector import ScopeFooter, SlantProgressBar
from subtitld.modules import session
from subtitld.modules import translation_memory
from subtitld.modules import markup
from subtitld.modules import history
from subtitld.modules import utils as modules_utils
from subtitld.modules import addons
from subtitld.modules.segment import text_of
from subtitld.modules.addons.provider import TASK_TRANSLATE


# The engine picker's entry while no translation add-on is installed.
_NO_ENGINE = 'no-engine'


class AddonTranslatorPanel(QWidget):
    """Generic panel for any add-on that serves the ``translate.text`` task.

    Add-on translators are subprocesses: ``provider.translate(request_id,
    text, source, target)`` fires one request and the result comes back
    asynchronously via ``translation_ready`` / ``error``. We translate the
    batch one line at a time (advancing when each result lands) so the local
    engine isn't flooded and progress stays accurate. The source language is
    the subtitle language set in the Import panel (default en-US)."""

    translation_started = Signal()
    translation_progress = Signal(int)
    translation_finished = Signal()

    def __init__(widget, provider, parent=None):
        super().__init__(None)
        widget.provider = provider
        widget.setLayout(QVBoxLayout())
        widget.layout().setContentsMargins(0, 0, 0, 0)
        widget.layout().setSpacing(10)
        widget.setProperty('translation_engine', provider.id)
        widget.setProperty('class', 'transparent_panel')
        # Add-on engines are told the source language: the project's
        # subtitle language. See _source_differs_from_target().
        widget.uses_subtitle_language = True

        widget.info_label = QLabel(provider.display_name)
        widget.info_label.setWordWrap(True)
        widget.layout().addWidget(widget.info_label)
        # What it is told besides the line (TranslationProvider's hints).
        widget.features_label = QLabel()
        widget.features_label.setWordWrap(True)
        widget.features_label.setProperty('class', 'units_label')
        widget.layout().addWidget(widget.features_label)

        # Render the provider's config schema inline (model options, etc.).
        try:
            from subtitld.interface.addons_dialog import AddonConfigInlineWidget
            widget.options_widget = AddonConfigInlineWidget.for_provider(provider, parent=widget)
            if widget.options_widget is not None:
                widget.layout().addWidget(widget.options_widget)
        except Exception:
            widget.options_widget = None

        widget.layout().addStretch()

        widget._queue = []
        widget._index = 0
        widget._reqmap = {}
        widget._run_id = 0
        widget._stopped = False
        widget._target_language = 'en-us'
        widget.from_memory = 0

        provider.translation_ready.connect(widget._on_ready)
        provider.error.connect(widget._on_error)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(lambda: setattr(widget, '_stopped', True))

        widget.update_callback = widget.update
        widget.translate_process_callback = widget.translate_process
        widget.translate_callback = widget.translate

    def update(widget):
        pass

    def translate(widget):
        widget.info_label.setText(widget.provider.display_name)
        features = getattr(widget.provider, 'features', [])
        said = [_(f'translation_panel.uses_{name}') for name in ('glossary', 'context') if name in features]
        widget.features_label.setText(' '.join(said))
        widget.features_label.setVisible(bool(said))

    def translate_process(widget, segments_list=None):
        segments = segments_list if segments_list is not None else session.SUBTITLE.segments
        widget._queue = [s for s in segments if isinstance(s, dict) and text_of(s).strip()]
        widget._index = 0
        widget._reqmap = {}
        widget._run_id += 1
        widget._stopped = False
        widget.from_memory = 0
        widget._target_language = session.CONFIG['translation'].get(
            'engine_options', {}).get('target_language', 'en-us')
        widget.translation_started.emit()
        try:
            widget.provider.start()
        except Exception:
            pass
        widget._translate_next()

    def _translate_next(widget):
        if widget._stopped:
            return
        total = len(widget._queue)
        if widget._index >= total:
            widget.translation_finished.emit()
            return
        widget.translation_progress.emit(int((widget._index / total) * 100) if total else 100)
        seg = widget._queue[widget._index]
        request_id = 'run{}_{}'.format(widget._run_id, widget._index)
        source = session.SUBTITLE.language or 'en-us'
        text = markup.plain(text_of(seg))
        # The user's own translation of this line, when the memory has it, before any engine's.
        exact = _memory_exact(text, source, widget._target_language, seg)
        if exact:
            widget._set(seg, exact, machine=False)
            widget.from_memory += 1
            widget._index += 1
            QTimer.singleShot(0, widget._translate_next)
            return
        widget._reqmap[request_id] = seg
        try:
            widget.provider.translate(request_id, text, source, widget._target_language,
                                      hints=_hints(text, source, widget._target_language, seg))
        except Exception as exc:
            widget._reqmap.pop(request_id, None)
            widget._stopped = True
            widget._show_error(str(exc))
            widget.translation_finished.emit()

    def _on_ready(widget, request_id, text):
        seg = widget._reqmap.pop(request_id, None)
        if seg is None:
            return  # stale result / from a different run
        if isinstance(text, str) and text.strip():
            widget._set(seg, text.strip(), machine=True)
        widget._index += 1
        widget._translate_next()

    def _set(widget, seg, text, machine):
        """`text` as the translation of `seg` and of every subtitle with its
        original."""
        original = text_of(seg)
        for s in session.SUBTITLE.segments:
            if text_of(s) == original:
                s.setdefault('translations', {})[widget._target_language] = text
                if machine:
                    # Not the translator's: kept out of the translation memory until changed.
                    translation_memory.mark_machine(s, widget._target_language, text)
        try:
            widget.window().timeline_widget.update()
        except Exception:
            pass
        session.set_unsaved()

    def _on_error(widget, request_id, message):
        if request_id not in widget._reqmap:
            return
        widget._reqmap.pop(request_id, None)
        widget._stopped = True
        widget._show_error(message)
        widget.translation_finished.emit()

    def _show_error(widget, message):
        try:
            error_dialog = utils.SimpleDialog(widget, title=_('translation_panel.error'))
            label = QLabel(str(message))
            error_dialog.content.layout().addWidget(label)
            error_dialog.reject_button.setVisible(False)
            error_dialog.exec()
        except Exception:
            pass


def _memory_exact(text, source, target, seg):
    """The memory's translation of `text` when it is exact (100 or 101), if
    the memory is on; else ''."""
    try:
        if not translation_memory.settings()['enabled']:
            return ''
        found = translation_memory.best_exact(
            text, source, target, translation_memory.previous_original(session.SUBTITLE.segments, seg),
            translation_memory.project_name())
    except Exception:
        return ''
    return found['target'] if found else ''


def _hints(text, source, target, seg):
    """translate.text's hints for `text`: the project's glossary terms in it
    and the subtitles around it (TranslationProvider)."""
    from subtitld.modules import glossary
    hints = {}
    try:
        hints['glossary'] = glossary.hints(text, glossary.entries_for(source, target))
    except Exception:
        pass
    try:
        hints['context'] = translation_memory.neighbours(session.SUBTITLE.segments, seg)
    except Exception:
        pass
    return hints


def load(self):
    tab_name = 'translation'
    
    left_panel_translation_panel = left_panel.left_panel(
        parent=self,
        tab_name=tab_name,
        update_callback=update,
        translate_callback=translate
    )

    # The panel's 10px padding lives on this content column, not on the
    # panel layout: the footer band below reaches both panel edges, and a
    # padded panel layout would inset its hairline and gradient.
    left_panel_translation_panel.layout().setContentsMargins(0, 10, 0, 0)
    content = QWidget()
    content_layout = QVBoxLayout(content)
    content_layout.setContentsMargins(10, 0, 10, 0)
    content_layout.setSpacing(left_panel_translation_panel.layout().spacing())
    left_panel_translation_panel.layout().addWidget(content, 1)

    self.global_panel_translation_show_translations_button = QCheckBox()
    self.global_panel_translation_show_translations_button.setObjectName('global_panel_translation_show_translations_button')
    self.global_panel_translation_show_translations_button.clicked.connect(lambda: global_panel_translation_show_translations_button_clicked(self))
    content_layout.addWidget(self.global_panel_translation_show_translations_button)

    self.global_panel_translation_target_language_combobox = utils.LabeledComboBox()
    # Named in the interface's language, the code as each one's data.
    translation.fill_language_combobox(self.global_panel_translation_target_language_combobox.combobox)
    self.global_panel_translation_target_language_combobox.activated.connect(lambda: global_panel_translation_target_language_combobox_activated(self))
    content_layout.addWidget(self.global_panel_translation_target_language_combobox, 1)

    self.global_panel_translation_engine_combobox = utils.LabeledComboBox()
    self.global_panel_translation_engine_combobox.setProperty('class', 'button')
    self.global_panel_translation_engine_combobox.activated.connect(lambda: global_panel_translation_engine_combobox_activated(self))
    content_layout.addWidget(self.global_panel_translation_engine_combobox)

    # There is no built-in engine: with no translation add-on installed,
    # this says where to get one.
    self.global_panel_translation_no_engine_label = QLabel()
    self.global_panel_translation_no_engine_label.setWordWrap(True)
    content_layout.addWidget(self.global_panel_translation_no_engine_label)

    self.global_panel_translation_tabwidget = QStackedWidget()

    # The translation engines: every add-on serving `translate.text`, kept
    # current: installing, removing, enabling or disabling an add-on fires
    # `providers_changed`, as the Import and Dubbing panels already handle.
    self.global_panel_translation_addon_widgets = {}
    _populate_translation_addons(self)
    addons.get_manager().providers_changed.connect(lambda: _populate_translation_addons(self))

    content_layout.addWidget(self.global_panel_translation_tabwidget, 1)

    # After a run: how many lines were the user's own, from the translation memory.
    self.global_panel_translation_memory_label = QLabel()
    self.global_panel_translation_memory_label.setWordWrap(True)
    self.global_panel_translation_memory_label.setVisible(False)
    content_layout.addWidget(self.global_panel_translation_memory_label)

    # The same footer the transcription panel ends with: the SCOPE chip +
    # bar, a hairline, and the action row under it. See
    # interface/scope_selector.py.
    self.translation_footer = ScopeFooter('translation', parent=left_panel_translation_panel)
    self.translation_scope = self.translation_footer.selector
    self.translation_footer.changed.connect(lambda: _reconcile_start_button(self))
    left_panel_translation_panel.layout().addWidget(self.translation_footer)

    self.global_panel_translation_invert_translation_button = QPushButton()
    # The footer's quieter action: text on the band, like REPLACE in the
    # Find & Replace footer, so only START TRANSLATION reads as the action.
    self.global_panel_translation_invert_translation_button.setProperty('class', 'scope_action_quiet')
    # Set here as well as in the stylesheet: a QSS icon paints but does not
    # count towards the button's size hint, which would clip the label.
    self.global_panel_translation_invert_translation_button.setIcon(
        theme.icon('invert_translation_icon.svg'))
    self.global_panel_translation_invert_translation_button.setIconSize(QSize(12, 12))
    self.global_panel_translation_invert_translation_button.clicked.connect(lambda: global_panel_translation_invert_translation_button_clicked(self))
    # Bottom-aligned, so it sits on the same line as START TRANSLATION.
    self.translation_footer.add_action(self.global_panel_translation_invert_translation_button,
                                      Qt.AlignLeft | Qt.AlignBottom)

    self.global_panel_translation_start_translation_progress = SlantProgressBar()
    self.global_panel_translation_start_translation_progress.setProperty('class', 'secondary')
    self.translation_footer.set_progress_bar(self.global_panel_translation_start_translation_progress)

    # INVERT at the left end, START at the right.
    self.translation_footer.add_stretch()

    self.global_panel_translation_start_translation_button = QPushButton()
    self.global_panel_translation_start_translation_button.clicked.connect(lambda: global_panel_translation_start_translation_button_clicked(self))
    self.translation_footer.add_action(self.global_panel_translation_start_translation_button,
                                      Qt.AlignRight, primary=True)

    update(self)

    
def show(self):
    update(self)
    

def update(self):
    combobox = self.global_panel_translation_target_language_combobox.combobox
    combobox.setCurrentIndex(max(0, combobox.findData(session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us'))))
    self.global_panel_translation_show_translations_button.setChecked(session.CONFIG['translation'].get('engine_options', {}).get('show_translations', False))

    target_language = session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us')
    has_translations = any(
        isinstance(seg.get('translations'), dict) and seg['translations'].get(target_language)
        for seg in session.SUBTITLE.segments
    )
    self.global_panel_translation_invert_translation_button.setVisible(has_translations)

    # The timeline calls left_panel.update() on every selection change, so
    # refreshing here is what keeps scope "selection" (its times, its hint,
    # and the Start button) in step with what's selected.
    self.translation_scope.refresh()
    _reconcile_start_button(self)

    global_panel_translation_tabwidget_update(self)


def global_panel_translation_start_translation_progress_start(self):
    self.global_panel_translation_memory_label.setVisible(False)
    # The footer swaps its buttons for the bar, which fills the row edge to
    # edge (see ScopeFooter.show_progress).
    self.global_panel_translation_start_translation_progress.setValue(0)
    self.global_panel_translation_start_translation_progress.setMaximum(100)
    self.translation_footer.show_progress(True)


def global_panel_translation_start_translation_progress_update(self, value):
    self.global_panel_translation_start_translation_progress.setValue(value)


def global_panel_translation_start_translation_progress_finish(self, panel=None):
    self.translation_footer.show_progress(False)
    count = getattr(panel, 'from_memory', 0)
    self.global_panel_translation_memory_label.setText(_('translation_panel.from_memory').format(count=count))
    self.global_panel_translation_memory_label.setVisible(bool(count))
    update(self)


def _populate_translation_addons(self):
    """(Re)build the add-on engines in the picker and the panel stack.

    Runs at load and on every `providers_changed`, so an add-on installed,
    removed, enabled or disabled while the app runs appears (or goes)
    without a restart. An add-on whose provider is unchanged keeps its
    panel, so a translation running through it is left alone.
    """
    try:
        providers = {p.id: p for p in addons.get_manager().providers_for_task(TASK_TRANSLATE)}
    except Exception:
        providers = {}
    combobox = self.global_panel_translation_engine_combobox.combobox
    stack = self.global_panel_translation_tabwidget
    panels = self.global_panel_translation_addon_widgets

    for engine_id, panel in list(panels.items()):
        if providers.get(engine_id) is panel.provider:
            continue
        index = combobox.findText(engine_id)
        if index >= 0:
            combobox.removeItem(index)
        # removeWidget() leaves the panel a child of the stack until the
        # deferred delete runs, so a lookup by engine (findChildren) could
        # still reach it. Detach it now; hidden first, or a parentless
        # widget would show as a window of its own.
        stack.removeWidget(panel)
        panel.hide()
        panel.setParent(None)
        panel.deleteLater()
        del panels[engine_id]

    for engine_id, provider in providers.items():
        if engine_id in panels:
            continue
        panel = AddonTranslatorPanel(provider)
        panel.translation_started.connect(lambda: global_panel_translation_start_translation_progress_start(self))
        panel.translation_progress.connect(lambda value: global_panel_translation_start_translation_progress_update(self, value))
        panel.translation_finished.connect(
            lambda panel=panel: global_panel_translation_start_translation_progress_finish(self, panel))
        panel.translate_callback()
        stack.addWidget(panel)
        combobox.addItem(engine_id)
        panels[engine_id] = panel

    _sync_no_engine(self)
    # The engine the user picked last, whenever it is (back) in the list;
    # otherwise whatever the combobox fell back to when its item went.
    saved = session.CONFIG['translation'].get('engine')
    if saved and combobox.findText(saved) >= 0:
        self.global_panel_translation_engine_combobox.setCurrentText(saved)
    global_panel_translation_tabwidget_update(self)
    _reconcile_start_button(self)


def _sync_no_engine(self):
    """With no translation add-on installed there is nothing to pick: the
    picker holds a disabled "No translation engine" entry, and the panel
    says where to get one."""
    combobox = self.global_panel_translation_engine_combobox.combobox
    has_engines = bool(self.global_panel_translation_addon_widgets)
    placeholder = combobox.findData(_NO_ENGINE)
    if has_engines and placeholder >= 0:
        combobox.removeItem(placeholder)
    elif not has_engines:
        if placeholder < 0:
            combobox.addItem('', _NO_ENGINE)
            placeholder = combobox.count() - 1
        combobox.setItemText(placeholder, _('translation_panel.no_engine_available'))
    combobox.setEnabled(has_engines)
    self.global_panel_translation_no_engine_label.setText(_('translation_panel.no_engine'))
    self.global_panel_translation_no_engine_label.setVisible(not has_engines)


def global_panel_translation_tabwidget_update(self):
    for widget in self.global_panel_translation_tabwidget.findChildren(QWidget):
        if widget.property('translation_engine') == self.global_panel_translation_engine_combobox.currentText():
            self.global_panel_translation_tabwidget.setCurrentWidget(widget)
            widget.update_callback()
            break


def global_panel_translation_show_translations_button_clicked(self):
    if not 'engine_options' in session.CONFIG['translation']:
        session.CONFIG['translation']['engine_options'] = {}
    session.CONFIG['translation']['engine_options']['show_translations'] = self.global_panel_translation_show_translations_button.isChecked()
    self.timeline_widget.update()


def global_panel_translation_target_language_combobox_activated(self):
    if not 'engine_options' in session.CONFIG['translation']:
        session.CONFIG['translation']['engine_options'] = {}
    session.CONFIG['translation']['engine_options']['target_language'] = self.global_panel_translation_target_language_combobox.combobox.currentData()
    # The translation box is checked in the new language.
    spelling_highlighter.refresh()
    self.timeline_widget.update()
    # Re-evaluate the "Invert translation" button for the newly selected
    # language — it's shown only when at least one subtitle already has a
    # translation into that language.
    update(self)
    

def global_panel_translation_engine_combobox_activated(self):
    session.CONFIG['translation']['engine'] = self.global_panel_translation_engine_combobox.currentText()
    global_panel_translation_tabwidget_update(self)


def global_panel_translation_invert_translation_button_clicked(self):
    confirm_dialog = utils.SimpleDialog(self, title=_('translation_panel.invert_translation'))
    label = QLabel(_('translation_panel.invert_translation_text'))
    confirm_dialog.content.layout().addWidget(label)
    confirm_dialog.exec()
    confirm_translation = bool(confirm_dialog.result() == 1)
    if confirm_translation:
        history.history_append()
        target_language = session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us')
        original_language = session.SUBTITLE.language or 'en-us'
        # Lock `source_language` to the pre-invert language *before* we
        # flip `SUBTITLE.language`. Legacy projects (transcribed under
        # a Subtitld version that didn't write `source_language`) would
        # otherwise lose the audio-language reference forever once
        # `language` swaps to the translation target. clone_ref reads
        # this field to pick the audio-matching ref_text for clone-
        # capable TTS addons (qwen3-clone, xtts-clone, f5-clone).
        if not session.SUBTITLE.source_language:
            session.SUBTITLE.source_language = original_language
        for segment in session.SUBTITLE.segments:
            translations = segment.get('translations') if isinstance(segment.get('translations'), dict) else None
            if not translations or not translations.get(target_language):
                continue
            original_text = text_of(segment)
            translated_text = str(translations[target_language])
            segment['text'] = translated_text
            segment.setdefault('translations', {})[original_language] = original_text

        session.SUBTITLE.language = target_language
        if session.SUBTITLE.translations is None:
            session.SUBTITLE.translations = {}
        session.CONFIG['translation']['engine_options']['target_language'] = original_language

        session.set_unsaved(True)
        update(self)
        spelling_highlighter.refresh()

        self.timeline_widget.update()


def _reconcile_start_button(self):
    """The Start button is only live when there is an engine to translate
    with and the current scope can actually be satisfied — scope "selection"
    with nothing selected has nothing to translate, and the scope selector
    shows the hint that says so."""
    button = getattr(self, 'global_panel_translation_start_translation_button', None)
    scope = getattr(self, 'translation_scope', None)
    if button is None or scope is None:
        return
    button.setEnabled(_current_engine_panel(self) is not None and scope.is_ready())


def global_panel_translation_start_translation_button_clicked(self):
    if _current_engine_panel(self) is None:
        return
    scoped = self.translation_scope.scoped_segments()
    if not scoped:
        return
    if not _source_differs_from_target(self):
        return

    confirm_translation = False
    if scoped:
        confirm_dialog = utils.SimpleDialog(self, title=_('translation_panel.start_translation'))
        label = QLabel(_('translation_panel.start_translation_text'))
        confirm_dialog.content.layout().addWidget(label)
        confirm_dialog.exec()
        confirm_translation = bool(confirm_dialog.result() == 1)

    if confirm_translation:
        if not self.global_panel_translation_show_translations_button.isChecked():
            self.global_panel_translation_show_translations_button.setChecked(True)
            global_panel_translation_show_translations_button_clicked(self)
        self.timeline_widget.update()
        for widget in self.global_panel_translation_tabwidget.findChildren(QWidget):
            if widget.property('translation_engine') == self.global_panel_translation_engine_combobox.currentText():
                widget.translate_process_callback(scoped)
                break


def _current_engine_panel(self):
    """The options panel of the engine picked in the combobox, or None."""
    engine = self.global_panel_translation_engine_combobox.currentText()
    for widget in self.global_panel_translation_tabwidget.findChildren(QWidget):
        if widget.property('translation_engine') == engine:
            return widget
    return None


def _source_differs_from_target(self):
    """False when the job would hand the subtitles back unchanged — having
    said why — so Start translation does not quietly copy them.

    Only engines that are TOLD the source language can hit this, which every
    add-on engine is: they use the project's subtitle language, and a project
    marked with the target language (say an English one labelled Portuguese)
    asks them to translate Portuguese into Portuguese.
    """
    panel = _current_engine_panel(self)
    if not getattr(panel, 'uses_subtitle_language', False):
        return True
    source = (session.SUBTITLE.language or 'en-us').lower()
    target = (session.CONFIG['translation'].get('engine_options', {}).get('target_language') or 'en-us').lower()
    if source.split('-')[0] != target.split('-')[0]:
        return True

    where = _('translation_panel.same_language_fix').format(field=_('transcription_panel.language'))
    dialog = utils.SimpleDialog(self, title=_('translation_panel.same_language_title'))
    if source == target:
        text = _('translation_panel.same_language_text').format(
            language=translation.language_name(target))
        dialog.content.layout().addWidget(QLabel(text + '\n\n' + where))
        dialog.reject_button.setVisible(False)
        dialog.exec()
        return False
    # Two variants of one language (en-us / en-gb, zh-cn / zh-tw): some
    # engines treat them as one and return the text as-is, so ask.
    text = _('translation_panel.same_language_variant_text').format(
        source=translation.language_name(source), target=translation.language_name(target))
    dialog.content.layout().addWidget(QLabel(text + '\n\n' + where))
    dialog.accept_button.setText(_('translation_panel.translate_anyway'))
    dialog.exec()
    return dialog.result() == 1


def hide(self):
    pass

    
def translate(self):
    self.global_panel_translation_start_translation_button.setText(_('translation_panel.start_translation'))
    self.global_panel_translation_target_language_combobox.setLabel(_('translation_panel.target_language'))
    translation.fill_language_combobox(self.global_panel_translation_target_language_combobox.combobox)
    self.global_panel_translation_target_language_combobox.setToolTip(_('translation_panel.target_language'))
    self.global_panel_translation_engine_combobox.setLabel(_('translation_panel.engine'))
    self.global_panel_translation_show_translations_button.setText(_('translation_panel.show_translations'))
    self.global_panel_translation_show_translations_button.setToolTip(_('translation_panel.show_translations'))
    self.global_panel_translation_invert_translation_button.setText(_('translation_panel.invert_translation'))
    self.global_panel_translation_invert_translation_button.setToolTip(_('translation_panel.invert_translation'))
    self.translation_scope.retranslate()
    _sync_no_engine(self)
    _reconcile_start_button(self)
    for widget in self.global_panel_translation_tabwidget.findChildren(QWidget):
        if 'translate_callback' in dir(widget):
            widget.translate_callback()
