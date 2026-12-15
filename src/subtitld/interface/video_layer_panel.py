"""The selected video layer's choices (VIDEO_LAYERS_PLAN.md), in the
subtitles panel's editor. A video layer has no text box: where a subtitle's
text is typed, its choices wrap from the top left (its effect, and a button
that lets its effect take the whole picture); at the right of the line
under it, where a subtitle has its speaker, its strip (`strip`): its type
(a picture layer or a mask) and the layer it is on; at its left, a picture
layer's mask. Its region is drawn on
the preview (interface.video_layer_region).

With an effect chosen, it also has the effect's settings, where the layer's
render is (not made, being made, made, out of date) and the button that
makes it, or stops it being made (modules.video_layer_render).

The layers offered are those the project has and one more above them. The
effects are those Subtitld and the add-ons installed offer
(modules.video_layer_effects); none chosen ('') until one is.

Masks (modules.video_layer_masks): the type makes the layer a mask, or a
picture layer again. A mask has its shape in place of an effect
(rectangle, ellipse or polygon, or an effect that makes a mask) and the key
button of its region. A picture layer has the mask it is laid through
(none, or one of the project's masks), Invert and Feather.
"""

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QPushButton, QSizePolicy, QSpinBox, QWidget)

from subtitld.interface import theme, utils
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.keyframe_widgets import KeyframeButton
from subtitld.interface.flow_layout import FlowLayout
from subtitld.interface.translation import _
from subtitld.modules import (cue_kinds, history, session, video_layer_effects, video_layer_masks, video_layer_render,
                              video_layer_store, video_layers)

_SHAPE_TEXT = {video_layer_masks.RECT: 'video_layer.shape.rect', video_layer_masks.ELLIPSE: 'video_layer.shape.ellipse',
               video_layer_masks.POLYGON: 'video_layer.shape.polygon'}
SHAPE = 'shape:'
from subtitld.modules.addons import schema as _schema

_STATE_TEXT = {video_layer_render.NOT_MADE: 'video_layer.state.not_made',
               video_layer_render.READY: 'video_layer.state.ready',
               video_layer_render.OUT_OF_DATE: 'video_layer.state.out_of_date',
               video_layer_render.RECEIVING: 'video_layer.state.receiving'}
_WHY_NOT = {'no_effect': 'video_layer.effect_not_here', 'no_video': 'video_layer.no_video',
            'below_not_made': 'video_layer.below_not_made'}


class _Choice(utils.LabeledComboBox):
    """A choice among the layer's, in the panels' own look (its label in
    front of it), not the slanted look of the editor's bottom line."""

    def fit(self):
        """As wide as its longest item, padding and arrow too."""
        metrics = self.combobox.fontMetrics()
        widest = max([metrics.horizontalAdvance(self.combobox.itemText(i)) for i in range(self.combobox.count())] + [0])
        self.combobox.setMinimumWidth(widest + 40)


class _Flow(FlowLayout):
    """Left to right from the top left, wrapping when the panel is narrow;
    on each line its items stand on one floor (a button beside a labelled
    selector is level with its box)."""

    def _arrange(self, rect, apply):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        lines, line, width = [], [], 0
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            if line and width + hint.width() > area.width():
                lines.append(line)
                line, width = [], 0
            line.append((item, hint))
            width += hint.width() + self._spacing
        if line:
            lines.append(line)
        y = area.y()
        for line in lines:
            height = max(hint.height() for _item, hint in line)
            x = area.x()
            for item, hint in line:
                if apply:
                    item.setGeometry(QRect(QPoint(x, y + height - hint.height()), hint))
                x += hint.width() + self._spacing
            y += height + self._spacing
        return max(0, y - self._spacing - rect.y()) + m.bottom()


class VideoLayerPanel(QWidget):
    """`layer` gives the video layer shown (the selected cue); `changed`
    after a change to it. The panel is the choices in the text box's place;
    `strip` (its type and layer) goes on the line under it, at its right, and
    a picture layer's mask (`mask_box`, padded round `mask_selector`) at its
    left; both shown and hidden with
    it."""

    changed = Signal()

    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_panel')
        self.layer = layer
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.setLayout(_Flow(spacing=4))
        self.layout().setContentsMargins(4, 4, 4, 4)

        self.strip = QWidget()
        self.strip.setObjectName('video_layer_strip')
        self.strip.setVisible(False)
        self.strip.setLayout(QHBoxLayout())
        self.strip.layout().setContentsMargins(0, 0, 0, 0)
        self.strip.layout().setSpacing(0)

        self.whole_button = QPushButton()
        self.whole_button.setObjectName('video_layer_whole_picture_button')
        self.whole_button.setProperty('class', 'subtitle_formatting_button')
        self.whole_button.setIcon(theme.icon('video_layer_whole_picture.svg'))
        self.whole_button.clicked.connect(self._whole_picture)
        self.layout().addWidget(self.whole_button)

        # Its type, a picture layer or a mask, then its layer: the strip.
        self.type_selector = EditorSelector()
        self.type_selector.setObjectName('video_layer_type')
        self.type_selector.combobox.activated.connect(self._type_picked)
        self.strip.layout().addWidget(self.type_selector, 0, Qt.AlignBottom)

        self.effect_selector = _Choice()
        self.effect_selector.setObjectName('video_layer_effect')
        self.effect_selector.combobox.activated.connect(self._effect_picked)
        self.layout().addWidget(self.effect_selector)

        # A mask's region may be keyframed: it follows what it masks.
        self.region_key = KeyframeButton('region', self._current_mask,
                                         value=lambda: cue_kinds.clean_region((self._current() or {}).get('region')))
        self.region_key.setObjectName('video_layer_region_key')
        self.region_key.changed.connect(self.changed)
        self.layout().addWidget(self.region_key)
        self.key_timer = QTimer(self)
        self.key_timer.setInterval(200)
        self.key_timer.timeout.connect(self._refresh_key)

        # A picture layer's mask, Invert and Feather.
        # A picture layer's mask: on the line under the choices, at its
        # left, in the choices' look, with room round it (`mask_box`, shown
        # with the panel).
        self.mask_box = QWidget()
        self.mask_box.setObjectName('video_layer_mask_box')
        self.mask_box.setVisible(False)
        self.mask_box.setLayout(QHBoxLayout())
        self.mask_box.layout().setContentsMargins(4, 4, 4, 4)
        self.mask_selector = _Choice()
        self.mask_selector.setObjectName('video_layer_mask')
        self.mask_box.layout().addWidget(self.mask_selector)
        self.mask_selector.combobox.activated.connect(self._mask_picked)

        self.invert_button = QPushButton()
        self.invert_button.setObjectName('video_layer_mask_invert_button')
        self.invert_button.setProperty('class', 'subtitle_formatting_button')
        self.invert_button.setCheckable(True)
        self.invert_button.setIcon(theme.icon('video_layer_mask_invert.svg'))
        self.invert_button.clicked.connect(self._invert_clicked)
        self.layout().addWidget(self.invert_button)

        self.feather_selector = utils.LabeledDoubleSpinBox()
        self.feather_selector.setObjectName('video_layer_mask_feather')
        # Whole pixels.
        self.feather_spin = self.feather_selector.spinbox
        self.feather_spin.setDecimals(0)
        self.feather_spin.setRange(0, int(video_layer_masks.MAX_FEATHER))
        self.feather_spin.setSuffix(' px')
        self.feather_spin.setKeyboardTracking(False)
        self.feather_spin.valueChanged.connect(self._feather_changed)
        self.layout().addWidget(self.feather_selector)

        self.layer_selector = EditorSelector()
        self.layer_selector.setObjectName('video_layer_number')
        self.layer_selector.combobox.activated.connect(self._layer_picked)
        EditorSelector.join(self.layer_selector, True)
        self.strip.layout().addWidget(self.layer_selector, 0, Qt.AlignBottom)

        self.settings_button = QPushButton()
        self.settings_button.setObjectName('video_layer_settings_button')
        self.settings_button.setProperty('class', 'subtitle_formatting_button')
        self.settings_button.setIcon(theme.icon('video_layer_settings.svg'))
        self.settings_button.clicked.connect(self._settings)
        self.layout().addWidget(self.settings_button)

        self.state_label = QLabel()
        self.state_label.setObjectName('video_layer_state')
        self.layout().addWidget(self.state_label)

        self.make_button = QPushButton()
        self.make_button.setObjectName('video_layer_make_button')
        self.make_button.setProperty('class', 'subtitle_formatting_button')
        self.make_button.clicked.connect(self._make)
        self.layout().addWidget(self.make_button)

        # The renders as files of their own (modules.video_layer_bundles), and what they take on disk.
        self.renders_button = QPushButton()
        self.renders_button.setObjectName('video_layer_renders_button')
        self.renders_button.setProperty('class', 'subtitle_formatting_button')
        self.renders_button.setIcon(theme.icon('video_layer_renders.svg'))
        self.renders_menu = QMenu(self.renders_button)
        self.renders_menu.aboutToShow.connect(self._fill_renders_menu)
        self.renders_button.setMenu(self.renders_menu)
        self.layout().addWidget(self.renders_button)

        # Why the last make did not, until another layer is shown or made.
        self.problem = None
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

    def _current_mask(self):
        cue = self._current()
        return cue if cue_kinds.is_mask(cue) else None

    def retranslate(self):
        """The interface language changed: every text again, hidden or not."""
        self.region_key.refresh()
        if self._current() is not None:
            self.refresh()

    def _refresh_key(self):
        if self.isVisible() and self._current_mask() is not None:
            self.region_key.refresh()
        else:
            self.key_timer.stop()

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
        if mask:
            self._fill_shapes(cue)
        else:
            self._fill_effects(cue)
            self._fill_masks(cue)
        for widget in (self.invert_button, self.feather_selector):
            widget.setVisible(not mask)
        self.mask_box.setVisible(not mask and not self.isHidden())
        self.region_key.setVisible(mask)
        if mask:
            self.region_key.refresh()
            self.key_timer.start()
        else:
            self.key_timer.stop()
        self.refresh_state()

    def _fill_effects(self, cue):
        self.effect_selector.setLabel(_('video_layer.effect'))
        combo = self.effect_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_('video_layer.no_effect'), '')
        effects = [effect for effect in video_layer_effects.available() if not effect.makes_mask]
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

    def _fill_shapes(self, cue):
        """A mask's shape: drawn ones, then the installed effects that make masks."""
        self.effect_selector.setLabel(_('video_layer.mask_shape'))
        combo = self.effect_selector.combobox
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_('video_layer.shape.none'), SHAPE)
        for shape in video_layer_masks.SHAPES:
            combo.addItem(_(_SHAPE_TEXT[shape]), SHAPE + shape)
        for effect in video_layer_effects.available():
            if effect.makes_mask:
                combo.addItem(effect.name, effect.id)
        current = cue.get('effect') or ''
        if current and combo.findData(current) < 0:
            combo.addItem(_('video_layer.missing_effect').format(name=current), current)
        if not current:
            current = SHAPE + (video_layer_masks.clean_shape(cue.get('mask_shape')) or '')
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.setToolTip(_('video_layer.polygon_hint')
                         if video_layer_masks.shape_of(cue) == video_layer_masks.POLYGON else '')
        combo.blockSignals(False)
        self.effect_selector.fit()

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
        self.mask_selector.fit()
        linked = bool(current)
        self.invert_button.blockSignals(True)
        self.invert_button.setChecked(bool(link.get('invert')))
        self.invert_button.blockSignals(False)
        self.invert_button.setEnabled(linked)
        self.invert_button.setToolTip(_('video_layer.invert_mask'))
        self.invert_button.setAccessibleName(_('video_layer.invert_mask'))
        self.feather_selector.setLabel(_('video_layer.feather'))
        self.feather_spin.blockSignals(True)
        self.feather_spin.setValue(int(round(float(link.get('feather') or 0))))
        self.feather_spin.blockSignals(False)
        self.feather_spin.setEnabled(linked)
        self.feather_spin.setToolTip(_('video_layer.feather_tip'))
        self.feather_spin.setAccessibleName(_('video_layer.feather'))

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
        _path, _fingerprint, store = self._media()
        made = self._made_keys()
        size = video_layer_store.total_size()
        kept = menu.addAction(_('video_layer.renders_size').format(size=_size_text(size)))
        kept.setEnabled(False)
        clear = menu.addAction(_('video_layer.clear_renders'))
        clear.setEnabled(store is not None and len(store.keys()) > len(made))
        clear.triggered.connect(self._clear)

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
        if cue is None or effect is None:
            return
        if cue_kinds.is_mask(cue):
            self._shape_picked(cue, effect)
            return
        if effect == (cue.get('effect') or ''):
            return
        history.history_append(session.SUBTITLE.segments)
        cue['effect'] = effect
        # The settings were the other effect's.
        cue['effect_settings'] = {}
        self.refresh_state()
        self.changed.emit()

    def _shape_picked(self, cue, choice):
        """A mask's shape (SHAPE + its name) or the effect that makes it."""
        if choice.startswith(SHAPE):
            shape = video_layer_masks.clean_shape(choice[len(SHAPE):])
            if not cue.get('effect') and shape == video_layer_masks.clean_shape(cue.get('mask_shape')):
                return
            history.history_append(session.SUBTITLE.segments)
            cue['effect'], cue['effect_settings'] = '', {}
            if shape:
                cue['mask_shape'] = shape
            else:
                cue.pop('mask_shape', None)
        else:
            if choice == (cue.get('effect') or ''):
                return
            history.history_append(session.SUBTITLE.segments)
            cue['effect'], cue['effect_settings'] = choice, {}
        self.refresh()
        self.changed.emit()

    def _type_picked(self, index):
        self._role_clicked(bool(self.type_selector.combobox.itemData(index)))

    def _role_clicked(self, checked):
        """Make the layer a mask, or a picture layer again. Its effect is the
        other role's, so it goes; layers that used it as a mask show unmasked."""
        cue = self._current()
        if cue is None or checked == cue_kinds.is_mask(cue):
            return
        history.history_append(session.SUBTITLE.segments)
        cue['effect'], cue['effect_settings'] = '', {}
        if checked:
            cue['role'] = cue_kinds.MASK_ROLE
            cue['mask_shape'] = video_layer_masks.RECT
            cue.pop('mask', None)
        else:
            for key in ('role', 'mask_shape', 'mask_points'):
                cue.pop(key, None)
        video_layer_render.forget_states()
        self.problem = None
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
