"""A video layer's pile of effects (modules.video_layer_chain), in its
panel (interface.video_layer_panel): each effect a section that opens to
its settings, as a speaker's options do (left_panel_speakers.
CollapsibleSection), with its on/off switch, its moves up and down and its
removal on its header, as the audio effects have them; under them the
button that adds one. Run first to last, top to bottom. Image asks for its
picture as it is added (interface.video_layer_image), Video for its file
(interface.video_layer_video), and Remove green screen for one too on a
layer with no Video for it to work on (interface.video_layer_key).

Every change is one undo step and says `changed`.
"""

import copy
import os

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget

from subtitld.interface.translation import _
from subtitld.modules import history, session, video_layer_builtin, video_layer_chain, video_layer_effects, \
    video_layer_key


def _section():
    # Imported here: left_panel_speakers imports left_panel, which imports the subtitles list,
    # which imports this module.
    from subtitld.interface.left_panel_speakers import CollapsibleSection
    return CollapsibleSection()


def _icon_button(icon, tooltip):
    from subtitld.interface.left_panel_audio import _fx_icon
    button = QPushButton(objectName='audio_fx_icon_button')
    button.setIcon(_fx_icon(icon))
    button.setIconSize(QSize(12, 12))
    button.setFixedSize(20, 20)
    button.setCursor(Qt.PointingHandCursor)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    return button


def settings_widget(effect, settings, on_set, on_preview=None, uid='', cue_id='', on_own_size=None,
                    on_fit_length=None, on_keys=None, on_record=None, video=None, into=None):
    """The settings of `effect` for its section: Fill's, Shapes' or Image's
    own editor, or a control for each field an add-on declares.
    `on_set(settings)` with the whole settings after each change;
    `on_preview(settings or None)` while one is tried before it is kept
    (None: it ended with nothing kept); `on_own_size(settings)` when Image's
    or Video's layer is to take its picture's own size, `on_fit_length(
    settings)` when Video's is to be as long as its file; `on_record()` when
    Video's file is to be one recorded with the camera; `video()`, the
    settings of the Video Remove green screen works on, or None, and
    `into()`, how far the playhead is into the layer, in seconds; `on_keys()`
    after a change to the layer's keys alone (a shape's colour or softness
    keyed)."""
    if effect is not None and effect.id == video_layer_builtin.FILL:
        from subtitld.interface.video_layer_fill import FillEditor
        editor = FillEditor(settings)
        editor.changed.connect(on_set)
        if on_preview is not None:
            editor.previewing.connect(on_preview)
            editor.preview_ended.connect(lambda: on_preview(None))
        return editor
    if effect is not None and effect.id == video_layer_builtin.SHAPES:
        from subtitld.interface.video_layer_shapes import ShapesEditor
        editor = ShapesEditor(settings, uid=uid, cue_id=cue_id)
        editor.changed.connect(on_set)
        if on_keys is not None:
            editor.keys_changed.connect(on_keys)
        if on_preview is not None:
            editor.previewing.connect(on_preview)
            editor.preview_ended.connect(lambda: on_preview(None))
        return editor
    if effect is not None and effect.id == video_layer_builtin.IMAGE:
        from subtitld.interface.video_layer_image import ImageEditor
        editor = ImageEditor(settings)
        editor.changed.connect(on_set)
        if on_own_size is not None:
            editor.own_size_asked.connect(on_own_size)
        return editor
    if effect is not None and effect.id == video_layer_builtin.VIDEO:
        from subtitld.interface.video_layer_video import VideoEditor
        editor = VideoEditor(settings)
        editor.changed.connect(on_set)
        if on_own_size is not None:
            editor.own_size_asked.connect(on_own_size)
        if on_fit_length is not None:
            editor.fit_length_asked.connect(on_fit_length)
        if on_record is not None:
            editor.record_asked.connect(on_record)
        return editor
    if effect is not None and effect.id == video_layer_builtin.KEY:
        from subtitld.interface.video_layer_key import KeyEditor
        editor = KeyEditor(settings, video=video, into=into)
        editor.changed.connect(on_set)
        if on_preview is not None:
            editor.previewing.connect(on_preview)
            editor.preview_ended.connect(lambda: on_preview(None))
        return editor
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(8, 6, 8, 8)
    layout.setSpacing(6)
    if effect is None:
        note = QLabel(_('video_layer.effect_not_here'))
        note.setWordWrap(True)
        layout.addWidget(note)
        return widget
    if not effect.settings:
        note = QLabel(_('video_layer.no_settings'))
        note.setProperty('class', 'widget_label')
        layout.addWidget(note)
        return widget
    from subtitld.interface.subtitle_style_panel import field_control
    values = video_layer_effects.options(effect, settings)
    current = dict(values)

    def set_one(key, value):
        current[key] = value
        on_set(dict(current))
        return value

    for field in effect.settings:
        field = dict(field, type=field.get('type') or 'string')
        value = values.get(field['key'])
        if value is None:
            value = '' if field['type'] == 'string' else (False if field['type'] == 'bool' else 0)
        column, control = field_control(field, value, field.get('label') or field['key'],
                                        lambda option: str(option.get('label') or option.get('value')), set_one,
                                        widget)
        if field.get('help'):
            control.setToolTip(str(field['help']))
        layout.addLayout(column)
    return widget


def _end_for(cue, length):
    """Where `cue` ends lasting `length` seconds from its start, no later
    than the media's end when it is known."""
    start = float(cue.get('start') or 0.0)
    end = start + float(length)
    duration = float((session.VIDEO or {}).get('duration') or 0) if isinstance(session.VIDEO, dict) else 0.0
    if duration > start:
        end = min(end, duration)
    return round(max(end, start + 0.001), 3)


class EffectPile(QWidget):
    """The pile of the video layer `layer()` gives; `changed` after a change."""

    changed = Signal()

    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_pile')
        self.layer = layer
        self.open = set()           # the uids whose sections are open (this view's, not the project's)
        self.sections = []
        self.built_for = None
        self.camera = None          # the controls of a recording with the camera (interface.camera_recording)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.list = QVBoxLayout()
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(4)
        layout.addLayout(self.list)
        self.add_button = QPushButton(objectName='audio_fx_add_slot')
        self.add_button.setCursor(Qt.PointingHandCursor)
        self.add_menu = QMenu(self.add_button)
        self.add_menu.aboutToShow.connect(self._fill_add_menu)
        self.add_button.setMenu(self.add_menu)
        layout.addWidget(self.add_button)
        layout.addStretch(1)

    # ------------------------------------------------------------ showing
    def refresh(self, force=False):
        """Show the layer's pile (built again when it changed)."""
        cue = self.layer()
        self.add_button.setText('+   ' + _('audio_panel.add_effect').upper())
        self.add_button.setAccessibleName(_('audio_panel.add_effect'))
        if not isinstance(cue, dict):
            return
        shown = self._signature(cue)
        if shown == self.built_for and not force:
            return
        self.built_for = shown
        typing = self.camera is not None and self.camera.isAncestorOf(self.focusWidget() or self)
        if self.camera is not None:         # kept, whatever becomes of its section
            self.camera.hide()
            self.camera.setParent(self)
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget() is not None:
                # Hidden at once: until it is deleted, nothing takes it for shown (the preview's shapes).
                item.widget().hide()
                item.widget().deleteLater()
        self.sections = []
        entries = video_layer_chain.effects_of(cue)
        for index, entry in enumerate(entries):
            section = self._section_for(entry, index, len(entries))
            self.list.addWidget(section)
            self.sections.append(section)
        self._place_camera(cue, typing)

    def _signature(self, cue):
        camera = self.camera
        return id(cue), repr(video_layer_chain.light_entries(video_layer_chain.effects_of(cue))), \
            session.CONFIG.get('language'), \
            (camera.uid if camera is not None and camera.cue_id == cue.get('id') else None)

    def _place_camera(self, cue, focus=False):
        """The camera's controls in the section of their Video; with none yet,
        in a section of their own, which is not in the project."""
        camera = self.camera
        if camera is None or camera.cue_id != cue.get('id'):
            return
        section = next((section for section in self.sections if section.property('uid') == camera.uid), None)
        if section is None:
            section = _section()
            section.setObjectName('video_layer_effect_section')
            section.set_title(_('camera.title'))
            remove = _icon_button('remove', _('title_bar.close'))
            remove.setProperty('role', 'remove')
            remove.clicked.connect(camera.shut)
            section.header.layout().addWidget(remove)
            section.set_expanded(True)
            self.list.addWidget(section)
        else:
            if camera.placed_in != camera.uid:      # just recorded: its own section goes on open
                self.open.add(camera.uid)
                section.set_expanded(True)
            button = section.findChild(QPushButton, 'video_layer_video_record')
            if button is not None:
                button.setEnabled(False)
        section.set_content(camera)
        camera.placed_in = camera.uid
        camera.show()
        if focus:
            camera.accept_button.setFocus()

    def _section_for(self, entry, index, count):
        effect = video_layer_effects.get(entry['id'])
        section = _section()
        section.setObjectName('video_layer_effect_section')
        section.setProperty('uid', entry['uid'])
        name = effect.name if effect is not None else _('video_layer.missing_effect').format(name=entry['id'])
        section.set_title(name)
        header = section.header.layout()
        from subtitld.interface.audio_widgets import PowerButton
        power = PowerButton()
        power.setChecked(entry.get('enabled', True) is not False)
        power.setToolTip(_('audio_panel.effect_power'))
        power.setAccessibleName(_('audio_panel.effect_power'))
        power.toggled.connect(lambda on, uid=entry['uid']: self._set_enabled(uid, on))
        header.insertWidget(0, power)
        place = header.indexOf(section.toggle_button)
        for icon, step, tip, enabled in (('up', -1, 'audio_panel.effect_move_up', index > 0),
                                         ('down', 1, 'audio_panel.effect_move_down', index < count - 1)):
            button = _icon_button(icon, _(tip))
            button.setEnabled(enabled)
            button.clicked.connect(lambda _checked=False, uid=entry['uid'], s=step: self._move(uid, s))
            header.insertWidget(place, button)
            place += 1
        remove = _icon_button('remove', _('audio_panel.effect_remove'))
        remove.setProperty('role', 'remove')
        remove.clicked.connect(lambda _checked=False, uid=entry['uid']: self._remove(uid))
        header.addWidget(remove)
        section.power = power
        section.set_content(settings_widget(effect, entry.get('settings'),
                                            lambda settings, uid=entry['uid']: self._set_settings(uid, settings),
                                            lambda settings, uid=entry['uid']: self._preview(uid, settings),
                                            uid=entry['uid'], cue_id=(self.layer() or {}).get('id', ''),
                                            on_own_size=self._own_size, on_fit_length=self._fit_length,
                                            on_keys=self._keys_changed,
                                            on_record=lambda uid=entry['uid']: self.record(uid),
                                            video=lambda uid=entry['uid']: self._video_of(uid), into=self._into))
        section.set_expanded(entry['uid'] in self.open)
        section.toggle_button.toggled.connect(lambda on, uid=entry['uid']: self._opened(uid, on))
        section.header.clicked.connect(lambda uid=entry['uid'], s=section: self._opened(uid, s.is_expanded()))
        if entry.get('enabled', True) is False:
            section.body.setEnabled(False)
        return section

    def _video_of(self, uid):
        """The settings of the Video that Remove green screen `uid` works on, or None."""
        found = video_layer_key.targets(video_layer_chain.effects_of(self.layer())).get(str(uid))
        return (found.get('settings') or {}) if found is not None else None

    def _into(self):
        """How far the playhead is into the layer, in seconds; None outside it."""
        cue, now = self.layer(), float(getattr(session.SUBTITLE, 'position', 0) or 0)
        if not isinstance(cue, dict) or not float(cue.get('start') or 0) <= now < float(cue.get('end') or 0):
            return None
        return now - float(cue.get('start') or 0)

    def _opened(self, uid, on):
        (self.open.add if on else self.open.discard)(uid)

    def _fill_add_menu(self):
        from subtitld.modules import cue_kinds
        self.add_menu.clear()
        cue = self.layer()
        mask = cue_kinds.is_mask(cue)
        for effect in video_layer_effects.available():
            if effect.makes_mask and not mask:
                continue
            action = self.add_menu.addAction(effect.name, lambda effect_id=effect.id: self.add(effect_id))
            if effect.id == video_layer_builtin.KEY and not video_layer_key.available():
                action.setEnabled(False)
            if effect.id == video_layer_builtin.VIDEO and not mask:
                self.add_menu.addAction(_('camera.record_menu'), self.record)

    # ------------------------------------------------------------ changing
    def _edit(self, change, rebuild=True, region=False, label='', length=None):
        """Change the pile (`change(entries)` on a copy of it) as one undo
        step; its sections built again unless `rebuild` is False (a setting's
        control shows its change already). The layer's region becomes
        `region` too (a dict, or None for the whole picture) unless it is
        False, its label `label` when it has none, and its length `length`
        seconds when given."""
        cue = self.layer()
        if not isinstance(cue, dict):
            return
        entries = copy.deepcopy(video_layer_chain.effects_of(cue))
        if change(entries) is False:
            return
        history.history_append(session.SUBTITLE.segments)
        video_layer_chain.set_effects(cue, entries)
        if region is not False:
            cue['region'] = region
        if label and not str(cue.get('text') or '').strip():
            cue['text'] = label
        if length:
            cue['end'] = _end_for(cue, length)
        if rebuild:
            self.refresh()
        else:
            self.built_for = self._signature(cue)
        self.changed.emit()

    def add(self, effect_id, settings=None, then=None):
        """Put `effect_id` on top of the pile, its section open (and the
        entry `then` on it, in the same undo step). Image asks
        for its picture first (`settings`, when not given) and is not added
        without one; on a layer with no other effect, the layer takes the
        picture's own size. Remove green screen on a layer with no Video for
        it asks for one the same way, and puts both."""
        if effect_id == video_layer_builtin.KEY:
            self._add_key(settings)
            return
        effect = video_layer_effects.get(effect_id)
        region, label, length = False, '', None
        if effect_id in (video_layer_builtin.IMAGE, video_layer_builtin.VIDEO):
            from subtitld.interface import video_layer_image
            if settings is None:
                if effect_id == video_layer_builtin.VIDEO:
                    from subtitld.interface.video_layer_video import ask_video
                    settings = ask_video(self)
                else:
                    settings = video_layer_image.ask_picture(self)
            if not settings:
                return
            # A layer with no label is named after the file.
            label = os.path.splitext(settings.get('name') or '')[0]
            if not video_layer_chain.effects_of(self.layer()):
                region = video_layer_image.own_region(settings)
                if region is None:
                    region = False
            # A video that plays once makes the layer as long as it.
            if effect_id == video_layer_builtin.VIDEO and not settings.get('loop'):
                length = float(settings.get('duration') or 0) or None
        elif effect_id == video_layer_builtin.FILL:
            settings = video_layer_builtin.fill_settings({})
        elif effect_id == video_layer_builtin.BLUR:
            from subtitld.modules import video_layer_blur
            settings = video_layer_blur.blur_settings({})
        elif effect_id == video_layer_builtin.SHAPES:
            settings = {'shapes': [video_layer_builtin.new_shape()]}
        else:
            settings = video_layer_effects.options(effect, {})
        entry = video_layer_chain.new_entry(effect_id, settings)
        self.open.add(entry['uid'])
        more = [then] if then is not None else []
        self._edit(lambda entries: entries.extend([entry] + more), region=region, label=label, length=length)

    def _add_key(self, settings=None):
        """Remove green screen on top of the pile, set to the colour of the
        screen in its Video's file; with the Video, asked for, when the
        layer has none for it: one undo step."""
        entry = video_layer_chain.new_entry(video_layer_builtin.KEY)
        here = video_layer_chain.effects_of(self.layer())
        video = video_layer_key.targets(here + [entry])[entry['uid']]
        asked = None
        if video is None:
            from subtitld.interface.video_layer_video import ask_video
            asked = ask_video(self)
            if not asked:
                return
        from subtitld.interface.video_layer_key import KeyEditor, found_in
        file = asked or video.get('settings') or {}
        color = None if settings else found_in(file, self._into() if asked is None else 0.0)
        entry['settings'] = video_layer_key.clean(settings or ({'color': color} if color else {}))
        self.open.add(entry['uid'])
        if asked:
            self.add(video_layer_builtin.VIDEO, asked, then=entry)
        else:
            self._edit(lambda entries: entries.append(entry))
        if settings or color:
            return
        section = next((section for section in self.sections if section.property('uid') == entry['uid']), None)
        editor = section.findChild(KeyEditor) if section is not None else None
        if editor is not None:
            editor.say_not_found()

    def record(self, uid=''):
        """Video, its file recorded with the camera while the video plays
        (interface.camera_recording): put in the Video `uid`, or one added.
        The controls are in its section."""
        from subtitld.interface import camera_recording
        cue = self.layer()
        if self.camera is not None:
            if self.camera.recording.busy() or (isinstance(cue, dict) and self.camera.cue_id == cue.get('id')
                                                and self.camera.uid == uid):
                return
            self.camera.shut()
        self.camera = camera_recording.open_for(self, cue, uid)
        if self.camera is None:
            return
        self.camera.closed.connect(self._camera_closed)
        if uid:
            self.open.add(uid)
        self.refresh()
        QTimer.singleShot(0, self.camera, self._bring_camera)

    def _bring_camera(self):
        """The controls just opened scrolled to, their button included."""
        area = self.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None and self.camera is not None:
            area.ensureWidgetVisible(self.camera)

    def _camera_closed(self):
        self.camera = None
        self.refresh()

    def _fit_length(self, settings):
        """The layer as long as Video `settings`' file, from where it starts, one undo step."""
        cue = self.layer()
        length = float((settings or {}).get('duration') or 0)
        if length <= 0 or not isinstance(cue, dict):
            return
        end = _end_for(cue, length)
        if abs(float(cue.get('end') or 0) - end) < 1e-6:
            return
        history.history_append(session.SUBTITLE.segments)
        cue['end'] = end
        self.changed.emit()

    def _own_size(self, settings):
        """The layer takes the picture of Image `settings` at its own size, in
        the middle of the video (keys that move it still do), one undo step."""
        from subtitld.interface import video_layer_image
        region = video_layer_image.own_region(settings)
        cue = self.layer()
        if region is None or not isinstance(cue, dict) or cue.get('region') == region:
            return
        history.history_append(session.SUBTITLE.segments)
        cue['region'] = region
        self.changed.emit()

    def _remove(self, uid):
        self.open.discard(uid)
        self._edit(lambda entries: entries.remove(next(item for item in entries if item['uid'] == uid)))
        # A Shapes' shapes' keys go with it, in the same undo step.
        cue = self.layer()
        if isinstance(cue, dict) and video_layer_builtin.shapes_keyed(cue, uid):
            video_layer_builtin.drop_shape_keys(cue, uid)

    def _keys_changed(self):
        """A shape's keys changed (the pile's settings did not): the preview
        and the render's state are told as for any change."""
        from subtitld.interface import video_layer_patches
        session.set_unsaved(True)
        video_layer_patches.live.changed.emit()
        self.changed.emit()

    def _move(self, uid, step):
        def move(entries):
            index = next(i for i, item in enumerate(entries) if item['uid'] == uid)
            other = index + step
            if not 0 <= other < len(entries):
                return False
            entries[index], entries[other] = entries[other], entries[index]
        self._edit(move)

    def _set_enabled(self, uid, on):
        def switch(entries):
            item = next(item for item in entries if item['uid'] == uid)
            if (item.get('enabled', True) is not False) == bool(on):
                return False
            if on:
                item.pop('enabled', None)
            else:
                item['enabled'] = False
        self._edit(switch)

    def _preview(self, uid, settings):
        """Settings tried, not kept yet: the preview draws them (a live pile's), or
        stops (None)."""
        from subtitld.interface import video_layer_patches
        if settings is None:
            video_layer_builtin.end_preview(uid)
        else:
            video_layer_builtin.preview(uid, settings)
        video_layer_patches.live.changed.emit()

    def _set_settings(self, uid, settings):
        video_layer_builtin.end_preview(uid)

        def change(entries):
            item = next(item for item in entries if item['uid'] == uid)
            if item.get('settings') == settings:
                return False
            item['settings'] = dict(settings)
        self._edit(change, rebuild=False)
