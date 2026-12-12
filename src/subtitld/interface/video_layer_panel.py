"""The selected video layer's choices (VIDEO_LAYERS_PLAN.md), in the
subtitles panel's editor where a subtitle has its speaker: the layer it is
on, its effect, and a button that lets its effect take the whole picture.
Its text, typed in the editor, is its label; its region is drawn on the
preview (interface.video_layer_region).

The layers offered are those the project has and one more above them. The
effects are those Subtitld and the add-ons installed offer
(modules.video_layer_effects); none chosen ('') until one is.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from subtitld.interface import theme
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.translation import _
from subtitld.modules import cue_kinds, history, session, video_layer_effects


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
        self.changed.emit()

    def _whole_picture(self):
        cue = self._current()
        if cue is None or cue_kinds.clean_region(cue.get('region')) is None:
            return
        history.history_append(session.SUBTITLE.segments)
        cue['region'] = None
        self.refresh()
        self.changed.emit()
