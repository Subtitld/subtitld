"""The selected video layer's choices (VIDEO_LAYERS_PLAN.md), in the
subtitles panel's editor. A video layer has no text box: where a subtitle's
text is typed, its pile of effects (interface.video_layer_pile), run
first to last. At the right of the line under it, where a subtitle has its
speaker, its strip (`strip`): its type (a picture layer or a mask) and the
layer it is on; at its left, a picture layer's mask, and once one is
picked its Invert and Feather.

Renders are made by themselves (modules.video_layer_render.Automatic): a
line over the pile says so only while one is made, or when one cannot be.
What they take on disk, and clearing those not used, is in the video's
properties (Proxy).

The layers offered are those the project has and one more above them. The
effects are those Subtitld and the add-ons installed offer
(modules.video_layer_effects).

Masks (modules.video_layer_masks): the type makes the layer a mask, or a
picture layer again. A mask is the alpha of its pile's picture. A picture
layer has the mask it is laid through (none, or one of the project's
masks), Invert and Feather. A layer's region, and the whole picture when
it has none, stay the app's own (no choice of them here).
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from subtitld.interface import theme, utils
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.translation import _
from subtitld.modules import (cue_kinds, history, session, video_layer_chain, video_layer_effects, video_layer_masks,
                              video_layer_render)


class _Choice(utils.LabeledComboBox):
    """A choice among the layer's, in the panels' own look (its label in
    front of it), not the slanted look of the editor's bottom line."""

    def fit(self):
        """As wide as its longest item, padding and arrow too."""
        metrics = self.combobox.fontMetrics()
        widest = max([metrics.horizontalAdvance(self.combobox.itemText(i)) for i in range(self.combobox.count())] + [0])
        self.combobox.setMinimumWidth(widest + 40)


class VideoLayerPanel(QWidget):
    """`layer` gives the video layer shown (the selected cue); `changed`
    after a change to it. The panel is the layer's choices in the text box's
    place: its pile of effects
    (interface.video_layer_pile). `strip` (its type and layer) goes on the
    line under it, at its right, and a picture layer's mask (`mask_box`,
    padded round `mask_selector`) at its left; both shown and hidden with
    it."""

    changed = Signal()

    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_panel')
        self.layer = layer
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(4, 4, 4, 4)
        self.layout().setSpacing(4)

        self.strip = QWidget()
        self.strip.setObjectName('video_layer_strip')
        self.strip.setVisible(False)
        self.strip.setLayout(QHBoxLayout())
        self.strip.layout().setContentsMargins(0, 0, 0, 0)
        self.strip.layout().setSpacing(0)

        # Its type, a picture layer or a mask, then its layer: the strip.
        self.type_selector = EditorSelector()
        self.type_selector.setObjectName('video_layer_type')
        self.type_selector.combobox.activated.connect(self._type_picked)
        self.strip.layout().addWidget(self.type_selector, 0, Qt.AlignBottom)

        self.layer_selector = EditorSelector()
        self.layer_selector.setObjectName('video_layer_number')
        self.layer_selector.combobox.activated.connect(self._layer_picked)
        EditorSelector.join(self.layer_selector, True)
        self.strip.layout().addWidget(self.layer_selector, 0, Qt.AlignBottom)

        # A picture layer's mask: on the line under the choices, at its
        # left, in the choices' look, with room round it (`mask_box`, shown
        # with the panel).
        self.mask_box = QWidget()
        self.mask_box.setObjectName('video_layer_mask_box')
        self.mask_box.setVisible(False)
        self.mask_box.setLayout(QHBoxLayout())
        self.mask_box.layout().setContentsMargins(4, 4, 4, 4)
        self.mask_box.layout().setSpacing(4)
        self.mask_selector = _Choice()
        self.mask_selector.setObjectName('video_layer_mask')
        self.mask_box.layout().addWidget(self.mask_selector)
        self.mask_selector.combobox.activated.connect(self._mask_picked)

        # Its mask's Invert and Feather, beside it, shown once a mask is picked.
        self.invert_button = QPushButton()
        self.invert_button.setObjectName('video_layer_mask_invert_button')
        self.invert_button.setProperty('class', 'subtitle_formatting_button')
        self.invert_button.setCheckable(True)
        self.invert_button.setIcon(theme.icon('video_layer_mask_invert.svg'))
        self.invert_button.clicked.connect(self._invert_clicked)
        self.mask_box.layout().addWidget(self.invert_button)

        self.feather_selector = utils.LabeledDoubleSpinBox()
        self.feather_selector.setObjectName('video_layer_mask_feather')
        # Whole pixels.
        self.feather_spin = self.feather_selector.spinbox
        self.feather_spin.setDecimals(0)
        self.feather_spin.setRange(0, int(video_layer_masks.MAX_FEATHER))
        self.feather_spin.setSuffix(' px')
        self.feather_spin.setKeyboardTracking(False)
        self.feather_spin.valueChanged.connect(self._feather_changed)
        # Narrow, its name on hover: the line also has the layer's type and layer.
        self.feather_selector.label.setVisible(False)
        self.feather_spin.setFixedWidth(64)
        self.mask_box.layout().addWidget(self.feather_selector)

        # Where its render is: said only while it is made, or when it could not be.
        self.state_label = QLabel()
        self.state_label.setObjectName('video_layer_state')
        self.state_label.setVisible(False)
        self.layout().addWidget(self.state_label)

        # Its effects, first to last.
        from subtitld.interface.video_layer_pile import EffectPile
        self.pile = EffectPile(self._current)
        self.pile.changed.connect(self._pile_changed)
        self.pile_scroll = QScrollArea()
        self.pile_scroll.setObjectName('video_layer_pile_scroll')
        self.pile_scroll.setWidgetResizable(True)
        self.pile_scroll.setFrameShape(QScrollArea.NoFrame)
        self.pile_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pile_scroll.setWidget(self.pile)
        self.layout().addWidget(self.pile_scroll, 1)

        video_layer_render.hub.changed.connect(self._render_changed)

    def setVisible(self, visible):
        super().setVisible(visible)
        self.strip.setVisible(visible)
        self.mask_box.setVisible(bool(visible) and self._current() is not None
                                 and not cue_kinds.is_mask(self._current()))

    def _current(self):
        cue = self.layer()
        if isinstance(cue, dict) and cue_kinds.kind_of(cue) == cue_kinds.VIDEO:
            return cue
        return None

    def retranslate(self):
        """The interface language changed: every text again, hidden or not."""
        if self._current() is not None:
            self.refresh()
            self.pile.refresh(force=True)

    def refresh(self):
        """Show the selected layer's choices."""
        cue = self._current()
        if cue is None:
            return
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

        mask = cue_kinds.is_mask(cue)
        self.type_selector.setLabel(_('video_layer.type'))
        combo = self.type_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_('video_layer.type.picture'), False)
        combo.addItem(_('video_layer.mask'), True)
        combo.setCurrentIndex(1 if mask else 0)
        combo.setToolTip(_('video_layer.role_mask'))
        combo.blockSignals(False)
        self.type_selector.fit()
        if not mask:
            self._fill_masks(cue)
        self.mask_box.setVisible(not mask and not self.isHidden())
        self.pile.refresh()
        self.refresh_state()

    def _fill_masks(self, cue):
        """The masks a picture layer may be laid through, by their labels."""
        segments = session.SUBTITLE.segments
        self.mask_selector.setLabel(_('video_layer.mask'))
        combo = self.mask_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_('video_layer.no_mask'), '')
        for mask in video_layer_masks.masks(segments):
            label = str(mask.get('text') or '').strip() or \
                _('video_layer.mask_label').format(layer=cue_kinds.layer_of(mask))
            combo.addItem(label, str(mask.get('id') or ''))
        link = video_layer_masks.link_of(cue) or {}
        current = link.get('id', '')
        if current and combo.findData(current) < 0:
            combo.addItem(_('video_layer.mask_missing'), current)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.setToolTip(_('video_layer.mask_missing') if video_layer_masks.missing_mask(cue, segments) else '')
        combo.blockSignals(False)
        # Shrinks (its text cut short) before the line runs out of room.
        combo.setMinimumWidth(70)
        combo.setMinimumContentsLength(6)
        combo.setSizeAdjustPolicy(combo.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        linked = bool(current)
        self.invert_button.setVisible(linked)
        self.feather_selector.setVisible(linked)
        self.invert_button.blockSignals(True)
        self.invert_button.setChecked(bool(link.get('invert')))
        self.invert_button.blockSignals(False)
        self.invert_button.setToolTip(_('video_layer.invert_mask'))
        self.invert_button.setAccessibleName(_('video_layer.invert_mask'))
        self.feather_spin.blockSignals(True)
        self.feather_spin.setValue(int(round(float(link.get('feather') or 0))))
        self.feather_spin.blockSignals(False)
        self.feather_spin.setToolTip(_('video_layer.feather') + ': ' + _('video_layer.feather_tip'))
        self.feather_spin.setAccessibleName(_('video_layer.feather'))

    def refresh_state(self):
        """Where the shown layer's render is: said while it is made (made by
        itself, modules.video_layer_render.Automatic), or when it cannot be."""
        cue = self._current()
        if cue is None:
            return
        state = video_layer_render.state(cue)
        job = video_layer_render.job_for(cue)
        text, tip = '', ''
        if job is not None:
            text = _('video_layer.state.making').format(percent=int(round(job.value * 100)))
        elif state == video_layer_render.FAILED:
            text, tip = _('video_layer.state.failed'), video_layer_render.failure(cue)
        elif state == video_layer_render.RECEIVING:
            text = _('video_layer.state.receiving')
        elif video_layer_chain.has_effects(cue) and isinstance(video_layer_render.steps_of(cue), str):
            text = _('video_layer.effect_not_here')
        self.state_label.setText(text)
        self.state_label.setToolTip(tip)
        self.state_label.setVisible(bool(text))

    def _render_changed(self, cue_id):
        cue = self._current()
        if cue is not None and cue_id in (cue.get('id'), '') and self.isVisible():
            self.refresh_state()

    def _pile_changed(self):
        video_layer_render.forget_states()
        self.refresh_state()
        self.changed.emit()

    # --------------------------------------------------------------- changes
    def _layer_picked(self, index):
        cue = self._current()
        number = self.layer_selector.combobox.itemData(index)
        if cue is None or number is None or number == cue_kinds.layer_of(cue):
            return
        history.history_append(session.SUBTITLE.segments)
        cue['layer'] = cue_kinds.layer_number(number)
        self.refresh()
        self.changed.emit()

    def _type_picked(self, index):
        self._role_clicked(bool(self.type_selector.combobox.itemData(index)))

    def _role_clicked(self, checked):
        """Make the layer a mask, or a picture layer again; its pile stays
        (but for the effects only a mask has). Layers that used it as a mask
        show unmasked."""
        cue = self._current()
        if cue is None or checked == cue_kinds.is_mask(cue):
            return
        history.history_append(session.SUBTITLE.segments)
        if checked:
            cue['role'] = cue_kinds.MASK_ROLE
            cue.pop('mask', None)
        else:
            for key in ('role', 'mask_shape', 'mask_points'):
                cue.pop(key, None)
            kept = [entry for entry in video_layer_chain.effects_of(cue)
                    if not getattr(video_layer_effects.get(entry['id']), 'makes_mask', False)]
            video_layer_chain.set_effects(cue, kept)
        video_layer_render.forget_states()
        self.refresh()
        self.changed.emit()

    def _set_link(self, change):
        cue = self._current()
        if cue is None or cue_kinds.is_mask(cue):
            return
        link = dict(video_layer_masks.link_of(cue) or {})
        change(link)
        link = video_layer_masks.clean_link(link)
        if link == video_layer_masks.link_of(cue):
            return
        history.history_append(session.SUBTITLE.segments)
        if link:
            cue['mask'] = link
        else:
            cue.pop('mask', None)
        video_layer_render.forget_states()
        self.refresh()
        self.changed.emit()

    def _mask_picked(self, index):
        mask_id = self.mask_selector.combobox.itemData(index)
        if mask_id is not None:
            self._set_link(lambda link: link.update(id=mask_id) if mask_id else link.clear())

    def _invert_clicked(self, checked):
        self._set_link(lambda link: link.update(invert=bool(checked)))

    def _feather_changed(self, value):
        self._set_link(lambda link: link.update(feather=float(value)))
