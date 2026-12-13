"""The selected video layer's choices (VIDEO_LAYERS_PLAN.md), in the
subtitles panel's editor where a subtitle has its speaker: the layer it is
on, its effect, and a button that lets its effect take the whole picture.
Its text, typed in the editor, is its label; its region is drawn on the
preview (interface.video_layer_region).

With an effect chosen, it also has the effect's settings, where the layer's
render is (not made, being made, made, out of date) and the button that
makes it, or stops it being made (modules.video_layer_render).

The layers offered are those the project has and one more above them. The
effects are those Subtitld and the add-ons installed offer
(modules.video_layer_effects); none chosen ('') until one is.
"""

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QPushButton, QSpinBox, QWidget)

from subtitld.interface import theme, utils
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.translation import _
from subtitld.modules import (cue_kinds, history, session, video_layer_bundles, video_layer_effects,
                              video_layer_render, video_layer_store, video_layers)
from subtitld.modules.addons import schema as _schema

_STATE_TEXT = {video_layer_render.NOT_MADE: 'video_layer.state.not_made',
               video_layer_render.READY: 'video_layer.state.ready',
               video_layer_render.OUT_OF_DATE: 'video_layer.state.out_of_date',
               video_layer_render.RECEIVING: 'video_layer.state.receiving'}
_WHY_NOT = {'no_effect': 'video_layer.effect_not_here', 'no_video': 'video_layer.no_video',
            'below_not_made': 'video_layer.below_not_made'}


class VideoLayerPanel(QWidget):
    """`layer` gives the video layer shown (the selected cue); `changed`
    after a change to it."""

    changed = Signal()

    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_panel')
        self.layer = layer
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(4)

        self.whole_button = QPushButton()
        self.whole_button.setObjectName('video_layer_whole_picture_button')
        self.whole_button.setProperty('class', 'subtitle_formatting_button')
        self.whole_button.setIcon(theme.icon('video_layer_whole_picture.svg'))
        self.whole_button.clicked.connect(self._whole_picture)
        self.layout().addWidget(self.whole_button, 0, Qt.AlignBottom)

        self.effect_selector = EditorSelector()
        self.effect_selector.setObjectName('video_layer_effect')
        self.effect_selector.combobox.activated.connect(self._effect_picked)
        self.layout().addWidget(self.effect_selector, 0, Qt.AlignBottom)

        self.layer_selector = EditorSelector()
        self.layer_selector.setObjectName('video_layer_number')
        self.layer_selector.combobox.activated.connect(self._layer_picked)
        self.layout().addWidget(self.layer_selector, 0, Qt.AlignBottom)

        self.settings_button = QPushButton()
        self.settings_button.setObjectName('video_layer_settings_button')
        self.settings_button.setProperty('class', 'subtitle_formatting_button')
        self.settings_button.setIcon(theme.icon('video_layer_settings.svg'))
        self.settings_button.clicked.connect(self._settings)
        self.layout().addWidget(self.settings_button, 0, Qt.AlignBottom)

        self.state_label = QLabel()
        self.state_label.setObjectName('video_layer_state')
        self.layout().addWidget(self.state_label, 0, Qt.AlignVCenter)

        self.make_button = QPushButton()
        self.make_button.setObjectName('video_layer_make_button')
        self.make_button.setProperty('class', 'subtitle_formatting_button')
        self.make_button.clicked.connect(self._make)
        self.layout().addWidget(self.make_button, 0, Qt.AlignBottom)

        # The renders as files of their own (modules.video_layer_bundles), and what they take on disk.
        self.renders_button = QPushButton()
        self.renders_button.setObjectName('video_layer_renders_button')
        self.renders_button.setProperty('class', 'subtitle_formatting_button')
        self.renders_button.setIcon(theme.icon('video_layer_renders.svg'))
        self.renders_menu = QMenu(self.renders_button)
        self.renders_menu.aboutToShow.connect(self._fill_renders_menu)
        self.renders_button.setMenu(self.renders_menu)
        self.layout().addWidget(self.renders_button, 0, Qt.AlignBottom)

        # Why the last make did not, until another layer is shown or made.
        self.problem = None
        video_layer_render.hub.changed.connect(self._render_changed)

    def _current(self):
        cue = self.layer()
        if isinstance(cue, dict) and cue_kinds.kind_of(cue) == cue_kinds.VIDEO:
            return cue
        return None

    def refresh(self):
        """Show the selected layer's choices."""
        cue = self._current()
        if cue is None:
            return
        self.whole_button.setToolTip(_('video_layer.whole_picture'))
        self.whole_button.setAccessibleName(_('video_layer.whole_picture'))
        self.whole_button.setEnabled(cue_kinds.clean_region(cue.get('region')) is not None)

        self.layer_selector.setLabel(_('video_layer.layer'))
        combo = self.layer_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        numbers = cue_kinds.layer_numbers(session.SUBTITLE.segments)
        offered = sorted(set(numbers) | {cue_kinds.layer_of(cue)})
        if offered[-1] < cue_kinds.MAX_LAYER:
            offered.append(offered[-1] + 1)
        for number in offered:
            combo.addItem(str(number), number)
        combo.setCurrentIndex(combo.findData(cue_kinds.layer_of(cue)))
        combo.blockSignals(False)
        self.layer_selector.fit()

        self.effect_selector.setLabel(_('video_layer.effect'))
        combo = self.effect_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_('video_layer.no_effect'), '')
        effects = video_layer_effects.available()
        for effect in effects:
            combo.addItem(effect.name, effect.id)
        current = cue.get('effect') or ''
        if current and combo.findData(current) < 0:
            # An effect from an add-on this computer does not have.
            combo.addItem(_('video_layer.missing_effect').format(name=current), current)
        combo.setCurrentIndex(combo.findData(current))
        combo.setToolTip('' if effects else _('video_layer.no_effects_installed'))
        combo.blockSignals(False)
        self.effect_selector.fit()
        self.refresh_state()

    def refresh_state(self):
        """Where the shown layer's render is, and the button for it."""
        cue = self._current()
        if cue is None:
            return
        if self.problem is not None and self.problem[0] != cue.get('id'):
            self.problem = None
        effect = video_layer_effects.get(cue.get('effect'))
        self.settings_button.setVisible(bool(effect and effect.settings))
        self.renders_button.setToolTip(_('video_layer.renders'))
        self.renders_button.setAccessibleName(_('video_layer.renders'))
        self.settings_button.setToolTip(_('video_layer.settings'))
        self.settings_button.setAccessibleName(_('video_layer.settings'))
        state = video_layer_render.state(cue)
        job = video_layer_render.job_for(cue)
        shown = bool(cue.get('effect'))
        self.state_label.setVisible(shown)
        self.make_button.setVisible(shown)
        if not shown:
            return
        if job is not None:
            text = _('video_layer.state.making').format(percent=int(round(job.value * 100)))
            tip = _('video_layer.stop')
            icon = 'video_layer_stop.svg'
        else:
            text = _(_STATE_TEXT.get(state, 'video_layer.state.not_made'))
            tip = _('video_layer.make_again') if state in (video_layer_render.READY,
                                                           video_layer_render.OUT_OF_DATE) else _('video_layer.make')
            icon = 'video_layer_make.svg'
        detail = ''
        if job is None and self.problem is not None:
            detail = self.problem[1]
            text = _('video_layer.state.failed')
        self.state_label.setText(text)
        self.state_label.setToolTip(detail)
        self.make_button.setIcon(theme.icon(icon))
        self.make_button.setToolTip(tip)
        self.make_button.setAccessibleName(tip)
        self.make_button.setEnabled(effect is not None or job is not None)

    def _render_changed(self, cue_id):
        cue = self._current()
        if cue is not None and cue_id in (cue.get('id'), '') and self.isVisible():
            self.refresh_state()

    def _make(self):
        cue = self._current()
        if cue is None:
            return
        if video_layer_render.job_for(cue) is not None:
            video_layer_render.cancel(cue)
            return
        self.problem = None
        job = video_layer_render.make(cue)
        if isinstance(job, str):
            self.problem = (cue.get('id'), _(_WHY_NOT.get(job, 'video_layer.effect_not_here')))
        else:
            cue_id = cue.get('id')
            job.finished.connect(lambda made, message: self._finished(cue_id, made, message))
        self.refresh_state()

    def _finished(self, cue_id, made, message):
        if not made and message:
            self.problem = (cue_id, message)
        self.refresh_state()

    # --------------------------------------------------------------- renders
    def _media(self):
        """(video path, fingerprint, store) of the video open, or Nones."""
        path = (session.VIDEO or {}).get('filepath') if isinstance(session.VIDEO, dict) else None
        fingerprint = video_layers.media_fingerprint(path) if path else ''
        return path, fingerprint, video_layer_store.for_media(fingerprint)

    def _made_keys(self):
        """{render key: label} of the project's layers made for the video open."""
        _path, fingerprint, store = self._media()
        if store is None:
            return {}
        segments = session.SUBTITLE.segments
        out = {}
        for cue in cue_kinds.video_layers(segments):
            if cue.get('effect'):
                key = video_layers.render_key(cue, segments, fingerprint)
                if store.ready(key):
                    out.setdefault(key, cue.get('text') or '')
        return out

    def _fill_renders_menu(self):
        menu = self.renders_menu
        menu.clear()
        cue = self._current()
        _path, fingerprint, store = self._media()
        made = self._made_keys()
        key = video_layers.render_key(cue, session.SUBTITLE.segments, fingerprint) if cue and store else None
        this = menu.addAction(_('video_layer.export_render'))
        this.setEnabled(key in made)
        this.triggered.connect(lambda: self._export([key]))
        every = menu.addAction(_('video_layer.export_renders').format(count=len(made)))
        every.setEnabled(bool(made))
        every.triggered.connect(lambda: self._export(list(made)))
        menu.addAction(_('video_layer.import_renders')).triggered.connect(self._import)
        menu.addSeparator()
        size = video_layer_store.total_size()
        kept = menu.addAction(_('video_layer.renders_size').format(size=_size_text(size)))
        kept.setEnabled(False)
        clear = menu.addAction(_('video_layer.clear_renders'))
        clear.setEnabled(store is not None and len(store.keys()) > len(made))
        clear.triggered.connect(self._clear)

    def _export(self, keys):
        _path, fingerprint, store = self._media()
        if store is None or not keys:
            return
        folder = QFileDialog.getExistingDirectory(self.window(), _('video_layer.export_renders_title'))
        if not folder:
            return
        problems = []
        for key in keys:
            try:
                video_layer_bundles.write(store, key, os.path.join(folder, video_layer_bundles.file_name(key)),
                                          fingerprint)
            except (OSError, video_layer_bundles.BundleError) as error:
                problems.append(str(error))
        if problems:
            self._tell(_('video_layer.renders_not_written').format(reason=problems[0]))

    def _import(self):
        paths, _filter = QFileDialog.getOpenFileNames(self.window(), _('video_layer.import_renders_title'), '',
                                                      f'{_("video_layer.render_files")} (*.{video_layer_bundles.EXTENSION})')
        if not paths:
            return
        _path, fingerprint, _store = self._media()
        problems = []
        for path in paths:
            try:
                video_layer_render.came(video_layer_bundles.bring_in(path, fingerprint))
            except (OSError, video_layer_bundles.BundleError, ValueError) as error:
                problems.append(f'{os.path.basename(path)}: {error}')
        self.refresh_state()
        if problems:
            self._tell(_('video_layer.renders_not_read').format(reason=problems[0]))

    def _clear(self):
        _path, _fingerprint, store = self._media()
        if store is None:
            return
        dialog = utils.SimpleDialog(self.window(), title=_('video_layer.clear_renders'))
        text = QLabel(_('video_layer.clear_renders_text'))
        text.setWordWrap(True)
        dialog.content.layout().addWidget(text)
        dialog.accept_button.setText(_('video_layer.clear'))
        if dialog.exec():
            store.clear(keep=set(self._made_keys()))
            video_layer_render.came('')

    def _tell(self, text):
        dialog = utils.SimpleDialog(self.window(), title=_('video_layer.renders'))
        label = QLabel(text)
        label.setWordWrap(True)
        dialog.content.layout().addWidget(label)
        dialog.reject_button.setVisible(False)
        dialog.exec()

    def _settings(self):
        cue = self._current()
        effect = video_layer_effects.get(cue.get('effect')) if cue is not None else None
        if effect is None or not effect.settings:
            return
        dialog = EffectSettingsDialog(effect, cue.get('effect_settings'), self.window())
        if dialog.exec() and dialog.values() != (cue.get('effect_settings') or {}):
            history.history_append(session.SUBTITLE.segments)
            cue['effect_settings'] = dialog.values()
            video_layer_render.forget_states()
            self.refresh_state()
            self.changed.emit()

    def _layer_picked(self, index):
        cue = self._current()
        number = self.layer_selector.combobox.itemData(index)
        if cue is None or number is None or number == cue_kinds.layer_of(cue):
            return
        history.history_append(session.SUBTITLE.segments)
        cue['layer'] = cue_kinds.layer_number(number)
        self.refresh()
        self.changed.emit()

    def _effect_picked(self, index):
        cue = self._current()
        effect = self.effect_selector.combobox.itemData(index)
        if cue is None or effect is None or effect == (cue.get('effect') or ''):
            return
        history.history_append(session.SUBTITLE.segments)
        cue['effect'] = effect
        # The settings were the other effect's.
        cue['effect_settings'] = {}
        self.refresh_state()
        self.changed.emit()

    def _whole_picture(self):
        cue = self._current()
        if cue is None or cue_kinds.clean_region(cue.get('region')) is None:
            return
        history.history_append(session.SUBTITLE.segments)
        cue['region'] = None
        self.refresh()
        self.changed.emit()


class EffectSettingsDialog(utils.SimpleDialog):
    """An effect's settings for one layer, as its add-on declares them
    (fields as a config_schema has them). A setting left at its default is
    not stored, so the layer's render key stays as it was."""

    def __init__(self, effect, settings, parent=None):
        super().__init__(parent, title=_('video_layer.settings_title').format(effect=effect.name))
        self.effect = effect
        current = video_layer_effects.options(effect, settings)
        form = QFormLayout()
        form.setContentsMargins(15, 12, 15, 12)
        self.readers = []
        for field in effect.settings:
            key, kind = field['key'], str(field.get('type') or 'string').lower()
            value = current.get(key)
            if kind == 'bool':
                widget = QCheckBox()
                widget.setChecked(bool(value))
                read = widget.isChecked
            elif kind == 'select':
                widget = QComboBox()
                for option in field.get('options') or []:
                    if isinstance(option, dict):
                        widget.addItem(str(option.get('label') or option.get('value')), option.get('value'))
                    else:
                        widget.addItem(str(option), option)
                widget.setCurrentIndex(max(0, widget.findData(value)))
                read = widget.currentData
            elif _schema.is_numeric(field):
                integral = _schema.is_integral(field)
                widget = QSpinBox() if integral else QDoubleSpinBox()
                widget.setRange(int(field.get('min', -10**6)) if integral else float(field.get('min', -10**6)),
                                int(field.get('max', 10**6)) if integral else float(field.get('max', 10**6)))
                if field.get('step') is not None:
                    widget.setSingleStep(int(field['step']) if integral else float(field['step']))
                if value is not None:
                    widget.setValue(int(value) if integral else float(value))
                read = widget.value
            else:
                widget = QLineEdit(str(value if value is not None else ''))
                read = widget.text
            if field.get('help'):
                widget.setToolTip(str(field['help']))
            label = str(field.get('label') or key)
            widget.setAccessibleName(label)
            form.addRow(label, widget)
            self.readers.append((field, read))
        self.content.layout().addLayout(form)

    def values(self):
        out = {}
        for field, read in self.readers:
            value = read()
            if value != field.get('default'):
                out[field['key']] = value
        return out


def _size_text(size):
    if size >= 1024 ** 3:
        return f'{size / 1024 ** 3:.1f} GB'
    if size >= 1024 ** 2:
        return f'{size / 1024 ** 2:.1f} MB'
    return f'{max(0, round(size / 1024))} KB'
