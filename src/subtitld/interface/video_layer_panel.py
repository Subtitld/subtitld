"""The selected video layer's choices (VIDEO_LAYERS_PLAN.md), in the
subtitles panel's editor. A video layer has no text box: where a subtitle's
text is typed, its pile of effects (interface.video_layer_pile), run
first to last. At the right of the line under it, where a subtitle has its
speaker, its strip (`strip`): its type (a picture layer or a mask) and the
layer it is on; at its left, a picture layer's mask, only while the
timeline has one, with Invert inside it before its label once one is
picked.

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
masks) and Invert. Feather has no control: a file's is kept. A layer's region, and the whole picture when
it has none, stay the app's own (no choice of them here).

Placement (modules.video_layer_place): under the pile, where a picture
layer or a mask is laid, as it stands at the playhead: its region's x, y,
width and height in percent of the picture, and its turn in degrees, each
with its key button (interface.keyframe_widgets), so each may move and be
linked to a guide from the button's menu. A change is a key at the
playhead for a value that moves, else the layer's own; changes in a row
are one step to undo.

Guides (modules.guides): the type makes the layer a guide, never drawn. In
the pile's place, what it holds (a motion track, or nothing yet), how many
cues follow it, Track motion… and Remove the track. Its pile, if it had
one, waits unused until it is a picture layer or a mask again.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from subtitld.interface import keyframe_widgets, theme, utils
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.translation import _
from subtitld.modules import (cue_kinds, guides, history, keyframes, session, tracking, video_layer_chain,
                              video_layer_effects, video_layer_masks, video_layer_place, video_layer_render)

PICTURE, MASK, GUIDE = 'picture', 'mask', 'guide'
# The placement's fields: (its key, path, unit shown, suffix, lowest, highest), in rows.
PLACE_FIELDS = (
    (('x', video_layer_place.X, 100.0, ' %', -400.0, 500.0), ('y', video_layer_place.Y, 100.0, ' %', -400.0, 500.0),
     ('rotation', video_layer_place.ROTATION, 1.0, ' °', -3600.0, 3600.0)),
    (('w', video_layer_place.W, 100.0, ' %', 0.1, 400.0), ('h', video_layer_place.H, 100.0, ' %', 0.1, 400.0),
     ('opacity', video_layer_place.OPACITY, 100.0, ' %', 0.0, 100.0)),
)


class _Choice(utils.LabeledComboBox):
    """A choice among the layer's, in the panels' own look (its label in
    front of it), not the slanted look of the editor's bottom line."""

    def __init__(self, parent=None):
        self.lead = None
        super().__init__(parent)

    def set_lead(self, widget):
        """`widget` inside the field, before the label, on the label's own
        darker segment (which widens to take it)."""
        self.lead = widget
        self.layout().insertWidget(0, widget, 0, Qt.AlignVCenter)
        self._fit_label()

    def _fit_label(self):
        super()._fit_label()
        if self.lead is not None and not self.lead.isHidden():
            self.lead.ensurePolished()
            self._label_width += self.lead.sizeHint().width()

    def lead_shown(self, shown):
        self.lead.setVisible(shown)
        self._fit_label()
        self.update()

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

        # Its mask's Invert, inside the mask's choice, before its label,
        # shown once a mask is picked.
        self.invert_button = QPushButton()
        self.invert_button.setObjectName('video_layer_mask_invert_button')
        self.invert_button.setCheckable(True)
        self.invert_button.setIcon(theme.icon('video_layer_mask_invert.svg'))
        self.invert_button.clicked.connect(self._invert_clicked)
        self.invert_button.setVisible(False)
        self.mask_selector.set_lead(self.invert_button)

        # Where its render is: said only while it is made, or when it could not be.
        self.state_label = QLabel()
        self.state_label.setObjectName('video_layer_state')
        self.state_label.setVisible(False)
        self.layout().addWidget(self.state_label)

        # Where it is laid, each value with its key button.
        self.place_box = QWidget()
        self.place_box.setObjectName('video_layer_place_box')
        place_grid = QGridLayout(self.place_box)
        place_grid.setContentsMargins(4, 0, 4, 2)
        place_grid.setHorizontalSpacing(4)
        place_grid.setVerticalSpacing(2)
        self.place_labels, self.place_spins, self.place_keys, self.place_paths = {}, {}, {}, {}
        for row, fields in enumerate(PLACE_FIELDS):
            for column, (key, path, unit, suffix, low, high) in enumerate(fields):
                label = QLabel()
                spin = QDoubleSpinBox()
                spin.setObjectName(f'video_layer_place_{key}')
                spin.setDecimals(1)
                spin.setSuffix(suffix)
                spin.setKeyboardTracking(False)
                spin.blockSignals(True)
                spin.setRange(low, high)
                spin.blockSignals(False)
                spin.valueChanged.connect(lambda _value=0, k=key: self._set_place(k))
                label.setBuddy(spin)
                button = keyframe_widgets.KeyframeButton(path, self._placed_layer)
                button.changed.connect(self._place_keys_changed)
                place_grid.addWidget(label, row, column * 3)
                place_grid.addWidget(spin, row, column * 3 + 1)
                place_grid.addWidget(button, row, column * 3 + 2)
                self.place_labels[key], self.place_spins[key], self.place_keys[key] = label, spin, button
                self.place_paths[key] = (path, unit)
        place_grid.setColumnStretch(1, 1)
        place_grid.setColumnStretch(4, 1)
        place_grid.setColumnStretch(7, 1)
        self._place_step = None
        self._place_cue = None
        self._place_follows = None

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
        # Not the desktop's own colour behind it: on a light one, the dark theme's words were lost.
        self.pile.setAutoFillBackground(False)
        self.pile_scroll.viewport().setAutoFillBackground(False)
        self.layout().addWidget(self.pile_scroll, 1)
        # Under it, where the layer is laid.
        self.layout().addWidget(self.place_box)

        # A guide's: what it holds, and tracking it, in the pile's place.
        self.guide_box = QWidget()
        self.guide_box.setObjectName('video_layer_guide_box')
        self.guide_box.setVisible(False)
        guide_column = QVBoxLayout(self.guide_box)
        guide_column.setContentsMargins(4, 4, 4, 4)
        guide_column.setSpacing(6)
        self.guide_state = QLabel()
        self.guide_state.setObjectName('video_layer_guide_state')
        self.guide_state.setWordWrap(True)
        guide_column.addWidget(self.guide_state)
        guide_row = QHBoxLayout()
        guide_row.setSpacing(6)
        self.guide_track_button = QPushButton()
        self.guide_track_button.setObjectName('video_layer_guide_track')
        self.guide_track_button.clicked.connect(self._track_guide)
        guide_row.addWidget(self.guide_track_button)
        self.guide_remove_button = QPushButton()
        self.guide_remove_button.setObjectName('video_layer_guide_remove')
        self.guide_remove_button.clicked.connect(self._remove_guide_track)
        guide_row.addWidget(self.guide_remove_button)
        guide_row.addStretch(1)
        guide_column.addLayout(guide_row)
        self.guide_hint = QLabel()
        self.guide_hint.setObjectName('video_layer_guide_hint')
        self.guide_hint.setWordWrap(True)
        guide_column.addWidget(self.guide_hint)
        guide_column.addStretch(1)
        self.layout().addWidget(self.guide_box, 1)

        video_layer_render.hub.changed.connect(self._render_changed)

    def setVisible(self, visible):
        super().setVisible(visible)
        self.strip.setVisible(visible)
        self.mask_box.setVisible(bool(visible) and self._offers_masks())

    def _offers_masks(self):
        """A picture layer has a mask's choice only while the timeline has a
        mask (or it is still laid through one that is gone)."""
        cue = self._current()
        if cue is None or cue_kinds.is_mask(cue) or cue_kinds.is_guide(cue):
            return False
        return bool(video_layer_masks.masks(session.SUBTITLE.segments)) or bool(video_layer_masks.link_of(cue))

    def _current(self):
        cue = self.layer()
        if isinstance(cue, dict) and cue_kinds.kind_of(cue) == cue_kinds.VIDEO:
            return cue
        return None

    def _placed_layer(self):
        cue = self._current()
        return cue if video_layer_place.placeable(cue) else None

    def showEvent(self, event):
        super().showEvent(event)
        self._follow_playhead()
        self.refresh_place()

    def _follow_playhead(self):
        """Its placement shows the layer at the playhead: refreshed as it moves."""
        preview = getattr(self.window(), 'preview_panel_player', None)
        signal = getattr(preview, 'position_changed_signal', None)
        if signal is not None and self._place_follows is not preview:
            signal.connect(self.refresh_place)
            self._place_follows = preview

    def _into(self, cue):
        return keyframes.time_in(cue, keyframe_widgets.playhead(), keyframe_widgets.frame_rate())

    def refresh_place(self):
        """The placement's fields as the shown layer stands at the playhead."""
        cue = self._placed_layer()
        self.place_box.setVisible(cue is not None)
        if cue is None or not self.isVisible():
            return
        if cue is not self._place_cue:
            self._place_cue, self._place_step = cue, None
        into = self._into(cue)
        for key, spin in self.place_spins.items():
            path, unit = self.place_paths[key]
            if spin.hasFocus() and spin.lineEdit().isModified():
                continue
            spin.blockSignals(True)
            spin.setValue(video_layer_place.value_at(cue, path, into) * unit)
            spin.blockSignals(False)
        for button in self.place_keys.values():
            button.refresh()

    def _set_place(self, key):
        cue = self._placed_layer()
        if cue is None:
            return
        path, unit = self.place_paths[key]
        value = self.place_spins[key].value() / unit
        into = self._into(cue)
        if abs(video_layer_place.value_at(cue, path, into) - value) < 1e-7:
            return
        if self._place_step is None or self._place_step is not history.top_snapshot():
            history.history_append(session.SUBTITLE.segments)
            self._place_step = history.top_snapshot()
        video_layer_place.set_value(cue, path, into, value)
        self.refresh_place()
        self.changed.emit()

    def _place_keys_changed(self):
        self._place_step = None
        self.refresh_place()
        self.changed.emit()

    def retranslate(self):
        """The interface language changed: every text again, hidden or not."""
        for button in self.place_keys.values():
            button.refresh()                # its words too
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
        guide = cue_kinds.is_guide(cue)
        self.type_selector.setLabel(_('video_layer.type'))
        combo = self.type_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_('video_layer.type.picture'), PICTURE)
        combo.setItemData(0, _('video_layer.type.picture_tip'), Qt.ToolTipRole)
        combo.addItem(_('video_layer.mask'), MASK)
        combo.setItemData(1, _('video_layer.role_mask'), Qt.ToolTipRole)
        combo.addItem(_('guide.type'), GUIDE)
        combo.setItemData(2, _('guide.type_tip'), Qt.ToolTipRole)
        combo.setCurrentIndex(2 if guide else 1 if mask else 0)
        combo.setToolTip(combo.itemData(combo.currentIndex(), Qt.ToolTipRole))
        combo.blockSignals(False)
        self.type_selector.fit()
        if not mask and not guide:
            self._fill_masks(cue)
        self.mask_box.setVisible(not self.isHidden() and self._offers_masks())
        self.pile_scroll.setVisible(not guide)
        self.guide_box.setVisible(guide)
        for key, label in self.place_labels.items():
            label.setText(_(f'video_layer.place_{key}'))
            self.place_spins[key].setToolTip(_('video_layer.opacity_tip' if key == 'opacity' else 'video_layer.place_tip'))
        self.refresh_place()
        if guide:
            self.refresh_guide()
        else:
            self.pile.refresh()
        self.refresh_state()

    def refresh_guide(self):
        """What the shown guide holds, and how many cues follow it."""
        cue = self._current()
        if cue is None or not cue_kinds.is_guide(cue):
            return
        found = guides.track_of(cue)
        if found:
            first, last = tracking.span(found)
            text = _('guide.tracked').format(seconds=f'{max(0.0, last - first):.1f}')
            count = len(guides.followers(cue, session.SUBTITLE.segments))
            text += ' ' + (_('guide.followers').format(count=count) if count else _('guide.no_followers'))
        else:
            text = _('guide.empty')
        self.guide_state.setText(text)
        self.guide_track_button.setText(_('tracking.track_motion'))
        self.guide_remove_button.setText(_('guide.remove_track'))
        self.guide_remove_button.setVisible(bool(found))
        self.guide_hint.setText(_('guide.hint'))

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
        self.invert_button.blockSignals(True)
        self.invert_button.setChecked(bool(link.get('invert')))
        self.invert_button.blockSignals(False)
        self.invert_button.setToolTip(_('video_layer.invert_mask'))
        self.invert_button.setAccessibleName(_('video_layer.invert_mask'))
        self.mask_selector.lead_shown(linked)

    def refresh_state(self):
        """Where the shown layer's render is: said while it is made (made by
        itself, modules.video_layer_render.Automatic), or when it cannot be."""
        cue = self._current()
        if cue is None:
            return
        if cue_kinds.is_guide(cue):
            self.state_label.setVisible(False)
            return
        state = video_layer_render.shown_state(cue)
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
        self._set_type(self.type_selector.combobox.itemData(index))

    def _role_clicked(self, checked):
        self._set_type(MASK if checked else PICTURE)

    def _set_type(self, kind):
        """Make the layer a picture layer, a mask or a guide; its pile stays
        (but for the effects only a mask has, when it is no longer one).
        Layers that used it as a mask show unmasked; cues that followed it
        as a guide keep their keys, following nothing."""
        cue = self._current()
        if cue is None or kind not in (PICTURE, MASK, GUIDE):
            return
        now = GUIDE if cue_kinds.is_guide(cue) else MASK if cue_kinds.is_mask(cue) else PICTURE
        if kind == now:
            return
        history.history_append(session.SUBTITLE.segments)
        if now == MASK:
            for key in ('mask_shape', 'mask_points'):
                cue.pop(key, None)
            kept = [entry for entry in video_layer_chain.effects_of(cue)
                    if not getattr(video_layer_effects.get(entry['id']), 'makes_mask', False)]
            video_layer_chain.set_effects(cue, kept)
        if now == GUIDE:
            cue.pop('tracking', None)
        elif tracking.tracked(cue):
            # A mask that followed a guide: its keys stay, following nothing.
            cue.pop('tracking', None)
        if kind == PICTURE:
            cue.pop('role', None)
        else:
            cue['role'] = cue_kinds.MASK_ROLE if kind == MASK else cue_kinds.GUIDE_ROLE
            cue.pop('mask', None)
        video_layer_render.forget_states()
        self.refresh()
        self.changed.emit()

    def _track_guide(self):
        cue = self._current()
        if cue is not None and cue_kinds.is_guide(cue):
            from subtitld.interface import motion_tracking
            motion_tracking.start(self, cue)

    def _remove_guide_track(self):
        cue = self._current()
        if cue is not None and cue_kinds.is_guide(cue):
            from subtitld.interface import motion_tracking
            if motion_tracking.remove_guide_track(self, cue):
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

