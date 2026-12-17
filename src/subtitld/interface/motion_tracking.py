"""Tracking motion, in the interface (MOTION_TRACKING_PLAN.md).

**Track motion…** (in a subtitle's menu on the timeline and in the margins
menu) asks for a box: the preview pauses, a bar above the picture says what
to do, and the user draws a box around what the subtitle should follow, on
a frame where it is clear, and adjusts it by its handles. **Track** sends it
to the tracker (modules.tracking_job); the path is drawn on the picture as
its samples come, and the bar shows how far it has gone, with a way to stop.

Then the link dialog: what the horizontal and the vertical movement drive
(a margin each by default; either may be crossed or drive nothing), the
smoothing and how closely the keys follow the track. The keys show live in
the preview and the timeline; OK keeps them as one step to undo, Cancel
puts the subtitle back as it was. **Edit the tracking…** opens it again
later, and **Remove the tracking** takes the track and the keys it made
away.

The track itself is kept by a guide (modules.guides), a video layer that
is never drawn: Track motion… on a guide tracks it, on a subtitle or a
drawn mask tracks the guide it follows (where the playhead is inside it)
or makes a new one over its span, on the lowest free video layer, and
links the cue to it. **Follow a guide** links a cue to a guide already
tracked; the guide's own menu and panel track it again or remove its
track, and its followers are made again from it each time.

While a tracked cue or a guide is selected and the video paused, its path
is drawn over the picture, the stretches where the tracker lost it dashed.

The preview calls `TrackOverlay.paint()` from its video item's paint and
`TrackOverlay.event()` from its viewport's event filter, first.
"""

import copy

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from subtitld.interface import utils
from subtitld.interface.translation import _
from subtitld.interface.video_layer_region import GRAB, HANDLE, handle_points, resized
from subtitld.modules import (cue_ids, cue_kinds, guides, history, keyframes, session, subtitles, tracking,
                              tracking_job, video_layers)

COLOR = QColor('#ffffb02e')
MIN_SIDE = 0.01         # the smallest box drawn, of the picture's side
_CURSORS = {'tl': Qt.SizeFDiagCursor, 'br': Qt.SizeFDiagCursor, 'tr': Qt.SizeBDiagCursor, 'bl': Qt.SizeBDiagCursor,
            't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor, 'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor}
# What a link may drive, as the link dialog names it: a subtitle's margins,
# a mask's region; any other registered property by its own label.
TARGET_WORDS = {'position.h': 'tracking.target_horizontal', 'position.v': 'tracking.target_vertical',
                'region.x': 'guide.target_across', 'region.y': 'guide.target_down',
                'region.w': 'guide.target_width', 'region.h': 'guide.target_height'}
CHANNEL_WORDS = (('x', 'tracking.source_x'), ('y', 'tracking.source_y'),
                 ('w', 'tracking.source_w'), ('h', 'tracking.source_h'), ('s', 'tracking.source_s'))
PICTURE_PIXELS = 1080   # a tolerance is shown in pixels of a 1080-tall picture


def target_word(target):
    """What the link dialog calls `target`."""
    if target in TARGET_WORDS:
        return _(TARGET_WORDS[target])
    found = keyframes.registered(target)
    label = found.label if found is not None and found.label else target
    words = _(label)
    return words if words else label


def trackable(cue):
    """Whether `cue` can be tracked, there in the project: a guide, or a cue
    that can follow one (a subtitle, a drawn mask)."""
    return isinstance(cue, dict) and (guides.is_guide(cue) or guides.can_follow(cue)) \
        and session.SUBTITLE is not None and cue in session.SUBTITLE.segments


def _safe():
    player = session.CONFIG.get('videoplayer', {}) if isinstance(session.CONFIG, dict) else {}
    return (player.get('safe_margin_title_x', 10) / 100, player.get('safe_margin_title_y', 10) / 100)


def _window(widget):
    from subtitld.interface import keyframe_widgets
    return keyframe_widgets.main_window(widget)


def _preview(window):
    return getattr(window, 'preview_panel_player', None) if window is not None else None


def _redraw(window):
    preview = _preview(window)
    if preview is not None:
        preview._graphics_video_item.update()
    timeline = getattr(window, 'timeline_widget', None)
    if timeline is not None:
        timeline.update()


def _locked(cue):
    from subtitld.modules import collab_service
    return bool(collab_service.locked_by(cue.get('id')))


def _say(window, title, message):
    dialog = utils.SimpleDialog(window, title=_(title))
    label = QLabel(message)
    label.setWordWrap(True)
    dialog.content.layout().addWidget(label)
    dialog.exec()


# --------------------------------------------------------------------------- #
# The menu                                                                    #
# --------------------------------------------------------------------------- #
def add_actions(menu, widget, cue):
    """Track motion…; for a subtitle linked to guides, Unlink from all
    guides (each value is linked from its key button: link_property); for
    a drawn mask, Follow a guide and, once it follows one, Edit the
    tracking… and Remove the tracking; for a tracked guide, Remove the
    track; on `menu`."""
    if not trackable(cue):
        return []
    actions = [menu.addAction(_('tracking.track_motion'))]
    actions[0].triggered.connect(lambda _checked=False: start(widget, cue))
    if cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE:
        if tracking.of(cue, '') is not None:
            # A track of its own, from before guides: its links as they were.
            edit_action = menu.addAction(_('tracking.edit'))
            edit_action.triggered.connect(lambda _checked=False: edit(widget, cue))
            actions.append(edit_action)
        if tracking.tracked(cue):
            remove_action = menu.addAction(_('guide.unlink_all'))
            remove_action.triggered.connect(lambda _checked=False: remove(widget, cue))
            actions.append(remove_action)
    elif guides.can_follow(cue):
        offered = guides.offered(cue, session.SUBTITLE.segments)
        if offered:
            submenu = menu.addMenu(_('guide.follow'))
            followed = guides.guide_of(cue, session.SUBTITLE.segments)
            for guide in offered:
                action = submenu.addAction(guides.label(guide, _))
                action.setCheckable(True)
                action.setChecked(guide is followed)
                action.triggered.connect(lambda _checked=False, guide=guide: follow(widget, cue, guide))
                actions.append(action)
        if tracking.tracked(cue):
            edit_action = menu.addAction(_('tracking.edit'))
            edit_action.triggered.connect(lambda _checked=False: edit(widget, cue))
            remove_action = menu.addAction(_('tracking.remove'))
            remove_action.triggered.connect(lambda _checked=False: remove(widget, cue))
            actions += [edit_action, remove_action]
    elif guides.track_of(cue):
        remove_action = menu.addAction(_('guide.remove_track'))
        remove_action.triggered.connect(lambda _checked=False: remove_guide_track(widget, cue))
        actions.append(remove_action)
    return actions


def start(widget, cue):
    """Ask for the box to track `cue` from, on the preview."""
    window = _window(widget)
    preview = _preview(window)
    if preview is None or not trackable(cue) or _locked(cue):
        return False
    if not tracking_job.available():
        _say(window, 'tracking.title', _('tracking.no_tracker'))
        return False
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    if not video.get('filepath'):
        _say(window, 'tracking.title', _('tracking.no_video'))
        return False
    preview.pause()
    now = preview._picture_time()
    if not (cue['start'] <= now < cue['end']):
        preview.set_position(cue['start'])
    session.SUBTITLE.selected = cue
    preview._track_overlay.begin(cue)
    return True


def _refresh_window(window):
    """The timeline, the lists and the panel after a guide or its followers changed."""
    if window is None:
        return
    from subtitld.interface import left_panel
    try:
        left_panel.update(window)
    except Exception:  # a window being built or torn down
        pass
    _redraw(window)


def keep_track(window, cue, target, new, made):
    """The tracker found `made` for the guide `target` (`new`: not in the
    project yet): it goes into the guide, one step to undo, and its
    followers are made again. Nothing is linked to it here: a value is
    linked from its key button (link_property). Returns the guide, or None."""
    segments = session.SUBTITLE.segments
    history.history_append()
    if new:
        if not cue_kinds.shown(cue_kinds.VIDEO):
            cue_kinds.set_shown(cue_kinds.VIDEO, True)
            button = getattr(window, 'timeline_show_videos_button', None)
            if button is not None:
                button.setChecked(True)
        target = subtitles._insert(target)
        timeline = getattr(window, 'timeline_widget', None)
        if timeline is not None:
            timeline._apply_geometry()
    elif target not in segments:
        return None
    kept = dict(made, links=[])
    kept.pop('anchor', None)
    kept.pop('guide', None)
    tracking.store(target, kept)
    guides.refresh(target, segments, _safe())
    session.set_unsaved(True)
    _refresh_window(window)
    return target


# --------------------------------------------------------------------------- #
# A value linked to a guide, from its key button                              #
# --------------------------------------------------------------------------- #
def linkable(cue, path):
    """Whether the value at `path` of `cue` may be linked to a guide: a
    subtitle's value a track can drive."""
    return isinstance(cue, dict) and cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE \
        and path in tracking.targets_for(cue)


def guides_for(cue, path, moment):
    """The guides `link_property` offers: the tracked guides under the
    playhead (`moment`) whose track meets the cue, and the one the value is
    linked to now, first."""
    segments = session.SUBTITLE.segments
    entry, _link = tracking.linked(cue, path)
    current = guides.by_id(tracking.key_of(entry), segments) if entry else None
    found = [current] if current is not None else []
    found += [guide for guide in guides.at(segments, moment)
              if guide is not current and guides.samples_for(guide, cue)]
    return found


def link_property(widget, cue, path, moment=None):
    """The dialog linking the value at `path` of `cue` to a guide. Whether
    OK kept it."""
    window = _window(widget)
    if not linkable(cue, path) or _locked(cue):
        return False
    if moment is None:
        from subtitld.interface import keyframe_widgets
        moment = keyframe_widgets.playhead()
    offered = guides_for(cue, path, moment)
    if not offered:
        return False
    kept = PropertyLinkDialog.edit(cue, path, offered, window)
    _refresh_window(window)
    return kept


def unlink(cue, path, safe=(0.1, 0.1)):
    """The value at `path` of `cue` no longer linked: its keys from the
    guide go, the guide's other links stay."""
    entry, _link = tracking.linked(cue, path)
    if entry is None:
        return cue
    tracking.apply(cue, dict(entry, links=[link for link in entry['links'] if link['property'] != path]), safe)
    return cue


def unlink_property(widget, cue, path):
    """Unlink the value at `path`, one step to undo."""
    if tracking.linked(cue, path)[0] is None or _locked(cue):
        return False
    history.history_append()
    unlink(cue, path, _safe())
    session.set_unsaved(True)
    _refresh_window(_window(widget))
    return True


# What a value is linked to by default: across to across, down to down, a
# size to how much bigger the box is.
DEFAULT_CHANNELS = {'position.h': 'x', 'position.v': 'y', 'region.x': 'x', 'region.y': 'y',
                    'region.w': 'w', 'region.h': 'h', 'scale': 's'}


def follow(widget, cue, guide):
    """Link `cue` to `guide` through the link dialog (already following it:
    the dialog on what it has). Whether OK kept it."""
    window = _window(widget)
    if not guides.can_follow(cue) or _locked(cue):
        return False
    if guides.guide_of(cue, session.SUBTITLE.segments) is guide and tracking.tracked(cue):
        return edit(widget, cue)
    found = guides.follow(cue, guide, links=tracking.default_links(cue))
    if found is None:
        return False
    kept = LinkDialog.edit(cue, found, window, new=True)
    _refresh_window(window)
    return kept


def remove_guide_track(widget, guide):
    """Take a guide's track away, one step to undo; the cues that followed
    it stop following, their keys from it gone."""
    if not guides.track_of(guide) or _locked(guide):
        return False
    history.history_append()
    guide.pop('tracking', None)
    guides.refresh(guide, session.SUBTITLE.segments, _safe())
    session.set_unsaved(True)
    _refresh_window(_window(widget))
    return True


def edit(widget, cue):
    """The link dialog on a tracked subtitle. Whether OK kept changes."""
    window = _window(widget)
    found = tracking.of(cue)
    if found is None or _locked(cue):
        return False
    return LinkDialog.edit(cue, found, window, new=False)


def remove(widget, cue):
    """Take the tracking and the keys it made away, one step to undo."""
    if not tracking.tracked(cue) or _locked(cue):
        return False
    history.history_append()
    tracking.remove(cue)
    session.set_unsaved(True)
    _redraw(_window(widget))
    return True


# --------------------------------------------------------------------------- #
# The bar, at the top of the subtitle list's bottom area                      #
# --------------------------------------------------------------------------- #
class TrackBar(QFrame):
    """What to do while asking for a box, and how far the tracker has gone:
    the hint, then the tracker, the progress and the buttons under it."""

    def __init__(self, overlay, parent=None):
        super().__init__(parent)
        self.overlay = overlay
        self.setObjectName('tracking_bar')
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 8, 10, 8)
        column.setSpacing(6)
        self.hint = QLabel()
        self.hint.setObjectName('tracking_hint')
        self.hint.setWordWrap(True)
        column.addWidget(self.hint)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        column.addLayout(row)
        self.trackers = QComboBox()
        self.trackers.setObjectName('tracking_trackers')
        row.addWidget(self.trackers, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        row.addWidget(self.progress, 1)
        row.addStretch(1)
        self.track_button = QPushButton()
        self.track_button.setObjectName('tracking_track')
        self.track_button.clicked.connect(overlay.track)
        row.addWidget(self.track_button)
        self.cancel_button = QPushButton()
        self.cancel_button.setObjectName('tracking_cancel')
        self.cancel_button.clicked.connect(overlay.cancel)
        row.addWidget(self.cancel_button)
        self.retranslate()
        self.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_hint()

    def _fit_hint(self):
        """The hint as tall as its wrapped words, so a short area squeezes
        what is under the bar, not the hint."""
        width = self.hint.width()
        if width > 0:
            self.hint.setMinimumHeight(self.hint.heightForWidth(width))

    def retranslate(self):
        """Its words in the interface language, also when it changes live."""
        self.track_button.setText(_('tracking.track'))
        self.cancel_button.setText(_('tracking.cancel'))
        if self.progress.isVisible():
            self.hint.setText(_('tracking.tracking'))
        elif self.isVisible():
            self.hint.setText(_('tracking.draw_hint'))
            for index in range(self.trackers.count()):
                found = tracking_job.get(self.trackers.itemData(index))
                if found is not None:
                    self.trackers.setItemData(index, _('tracking.kind_surface' if found.kind == 'surface'
                                                       else 'tracking.kind_object'), Qt.ToolTipRole)

    def asking(self, trackers, chosen=None, ready=False):
        self.hint.setText(_('tracking.draw_hint'))
        self._fit_hint()
        self.trackers.clear()
        for found in trackers:
            self.trackers.addItem(found.name, found.id)
            self.trackers.setItemData(self.trackers.count() - 1,
                                      _('tracking.kind_surface' if found.kind == 'surface' else 'tracking.kind_object'),
                                      Qt.ToolTipRole)
        index = self.trackers.findData(chosen)
        if index >= 0:
            self.trackers.setCurrentIndex(index)
        # One tracker is nothing to pick.
        self.trackers.setVisible(len(trackers) > 1)
        self.progress.hide()
        self.track_button.show()
        self.track_button.setEnabled(ready)
        self.show()

    def tracking(self):
        self.hint.setText(_('tracking.tracking'))
        self._fit_hint()
        self.trackers.hide()
        self.track_button.hide()
        self.progress.setValue(0)
        self.progress.show()

    def set_progress(self, value):
        self.progress.setValue(int(1000 * min(1.0, max(0.0, value))))


# --------------------------------------------------------------------------- #
# The box and the path, on the preview                                        #
# --------------------------------------------------------------------------- #
class TrackOverlay:
    """The box being drawn, the track coming in, and a tracked subtitle's
    path, on one preview."""

    IDLE, DRAWING, TRACKING = 'idle', 'drawing', 'tracking'

    def __init__(self, preview):
        self.preview = preview
        self.mode = self.IDLE
        self.cue = None
        self.box = None          # [x, y, w, h] in 0..1 of the picture
        self.samples = []        # a track's samples, while tracking
        self.video = None        # the picture's rect at the last paint
        self.drag = None
        self.job = None
        self.target = None       # the guide being tracked, and whether it is new
        self.new_target = False
        self.bar = TrackBar(self, preview)
        layout = preview.layout()
        if layout is not None:
            layout.insertWidget(0, self.bar)

    def _place_bar(self):
        """The bar at the top of the subtitle list's bottom area, where the
        selected cue's own choices are; above the picture without one."""
        window = _window(self.preview)
        panel = getattr(window, 'left_panel_subtitleslist_bottom_panel', None) if window is not None else None
        try:
            layout = panel.layout() if panel is not None else None
        except RuntimeError:
            layout = None
        if layout is None or self.bar.parent() is panel:
            return
        old = self.bar.parentWidget().layout() if self.bar.parentWidget() is not None else None
        if old is not None:
            old.removeWidget(self.bar)
        layout.insertWidget(0, self.bar)

    # ------------------------------------------------------------- the steps
    def begin(self, cue):
        self.cancel()
        self.mode, self.cue, self.samples = self.DRAWING, cue, []
        found = tracking.of(cue)
        self.box = list(found['box']) if found and found.get('box') else None
        chosen = found['tracker'] if found else None
        self._place_bar()
        self.bar.asking(tracking_job.available(), chosen, ready=self.box is not None)
        viewport = self.preview._graphics_view.viewport()
        viewport.setCursor(Qt.CrossCursor)
        # So Esc reaches it.
        viewport.setFocusPolicy(Qt.StrongFocus)
        viewport.setFocus(Qt.OtherFocusReason)
        self._update()

    def track(self):
        if self.mode != self.DRAWING or self.box is None or self.cue not in session.SUBTITLE.segments:
            return
        tracker_id = self.bar.trackers.currentData()
        now = self.preview._picture_time()
        target, new = self.cue, False
        if not guides.is_guide(self.cue):
            # The guide it follows, where the playhead is inside it; else a new one over its span.
            target = guides.guide_of(self.cue, session.SUBTITLE.segments)
            if target is None or not (target['start'] <= now < target['end']):
                start, end = float(self.cue['start']), float(self.cue['end'])
                target = guides.new_guide(start, end, layer=guides.free_layer(session.SUBTITLE.segments, start, end))
                target['id'] = cue_ids.new_id()
                new = True
        into = keyframes.time_in(target, now, video_layers.fps())
        job = tracking_job.track(target, tracker_id, into, self.box, (), _safe())
        if isinstance(job, str):
            _say(_window(self.preview), 'tracking.title',
                 _('tracking.no_tracker' if job == 'no_tracker' else 'tracking.no_video'))
            return
        self.job, self.mode, self.samples = job, self.TRACKING, []
        self.target, self.new_target = target, new
        self.preview._graphics_view.viewport().unsetCursor()
        self.bar.tracking()
        job.progress.connect(lambda value, _step: self.bar.set_progress(value))
        job.samples.connect(self._samples)
        job.finished.connect(self._finished)
        self._update()

    def _samples(self, samples):
        self.samples = samples
        self._update()

    def _finished(self, made, message):
        cue, target, new, self.job = self.cue, self.target, self.new_target, None
        self.end()
        if made is None:
            if message:
                _say(_window(self.preview), 'tracking.title', _('tracking.failed').format(message=message))
            return
        if cue in session.SUBTITLE.segments and target is not None:
            keep_track(_window(self.preview), cue, target, new, made)

    def cancel(self):
        """Stop asking, or stop the tracker; nothing is kept."""
        job, self.job = self.job, None
        if job is not None:
            try:
                job.finished.disconnect(self._finished)
            except (RuntimeError, TypeError):
                pass
            job.cancel()
        self.end()

    def end(self):
        self.mode, self.cue, self.box, self.samples, self.drag = self.IDLE, None, None, [], None
        self.target, self.new_target = None, False
        self.bar.hide()
        try:
            self.preview._graphics_view.viewport().unsetCursor()
        except RuntimeError:
            pass
        self._update()

    def _update(self):
        try:
            self.preview._graphics_video_item.update()
        except RuntimeError:
            pass

    # -------------------------------------------------------------- geometry
    def _rect(self, box):
        video = self.video
        return QRectF(video.x() + box[0] * video.width(), video.y() + box[1] * video.height(),
                      box[2] * video.width(), box[3] * video.height())

    def _box(self, rect):
        video = self.video
        rect = rect.normalized().intersected(video)
        if video.width() <= 0 or video.height() <= 0 or rect.width() < MIN_SIDE * video.width() \
                or rect.height() < MIN_SIDE * video.height():
            return None
        return [round((rect.x() - video.x()) / video.width(), 5), round((rect.y() - video.y()) / video.height(), 5),
                round(rect.width() / video.width(), 5), round(rect.height() / video.height(), 5)]

    def _point(self, x, y):
        return QPointF(self.video.x() + x * self.video.width(), self.video.y() + y * self.video.height())

    # -------------------------------------------------------------- painting
    def _shown_track(self):
        """(cue, samples) of the path to draw: the one coming in, or the
        selected subtitle's while it shows and the video is paused."""
        if self.mode == self.TRACKING:
            return self.target or self.cue, self.samples
        if self.mode == self.DRAWING:
            return None, []
        from PySide6.QtMultimedia import QMediaPlayer
        player = getattr(self.preview, '_media_player', None)
        if player is not None and player.playbackState() == QMediaPlayer.PlayingState:
            return None, []
        selected = session.SUBTITLE.selected if session.SUBTITLE is not None else None
        found = tracking.of(selected) if isinstance(selected, dict) else None
        if found is None or selected not in session.SUBTITLE.segments:
            return None, []
        now = self.preview._picture_time()
        if not (selected['start'] <= now < selected['end']):
            return None, []
        return selected, found['samples']

    def paint(self, painter, video_rect):
        self.video = QRectF(video_rect)
        if self.video.width() <= 0:
            return
        painter.save()
        cue, samples = self._shown_track()
        if samples:
            self._paint_path(painter, cue, samples)
        if self.mode == self.DRAWING:
            self._paint_box(painter)
        painter.restore()

    def _paint_path(self, painter, cue, samples):
        painter.setRenderHint(painter.RenderHint.Antialiasing, True)
        found, lost = QPainterPath(), QPainterPath()
        previous = None
        for sample in samples:
            point = self._point(sample[1], sample[2])
            if previous is not None:
                path = lost if sample[5] <= 0 or previous[1] <= 0 else found
                path.moveTo(previous[0])
                path.lineTo(point)
            previous = (point, sample[5])
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(COLOR, 1.5))
        painter.drawPath(found)
        painter.setPen(QPen(COLOR, 1.5, Qt.DashLine))
        painter.drawPath(lost)
        painter.setPen(Qt.NoPen)
        painter.setBrush(COLOR)
        for sample in samples:
            if sample[5] > 0:
                painter.drawEllipse(self._point(sample[1], sample[2]), 1.6, 1.6)
        # The box where the tracker found it on the frame on screen.
        now = self.preview._picture_time() - float(cue['start']) if cue is not None else None
        if now is not None:
            nearest = min(samples, key=lambda sample: abs(sample[0] - now))
            if abs(nearest[0] - now) < 0.1:
                x, y, w, h = nearest[1], nearest[2], nearest[3], nearest[4]
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(COLOR, 1.5, Qt.SolidLine if nearest[5] > 0 else Qt.DashLine))
                painter.drawRect(self._rect([x - w / 2, y - h / 2, w, h]))

    def _paint_box(self, painter):
        painter.setRenderHint(painter.RenderHint.Antialiasing, False)
        rect = self.drag['rect'] if self.drag is not None and self.drag.get('rect') is not None else (
            self._rect(self.box) if self.box else None)
        if rect is None:
            return
        shade = QColor(0, 0, 0, 90)
        video = self.video
        for part in (QRectF(video.left(), video.top(), video.width(), rect.top() - video.top()),
                     QRectF(video.left(), rect.bottom(), video.width(), video.bottom() - rect.bottom()),
                     QRectF(video.left(), rect.top(), rect.left() - video.left(), rect.height()),
                     QRectF(rect.right(), rect.top(), video.right() - rect.right(), rect.height())):
            if part.width() > 0 and part.height() > 0:
                painter.fillRect(part, shade)
        painter.setPen(QPen(COLOR, 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect)
        painter.setPen(QPen(QColor('#ff2a1d05'), 1))
        painter.setBrush(COLOR)
        for point in handle_points(rect).values():
            painter.drawRect(QRectF(point.x() - HANDLE / 2, point.y() - HANDLE / 2, HANDLE, HANDLE))
        centre = rect.center()
        painter.setPen(QPen(COLOR, 1))
        painter.drawLine(QPointF(centre.x() - 5, centre.y()), QPointF(centre.x() + 5, centre.y()))
        painter.drawLine(QPointF(centre.x(), centre.y() - 5), QPointF(centre.x(), centre.y() + 5))

    # ----------------------------------------------------------------- mouse
    def _what_at(self, point):
        if self.box:
            rect = self._rect(self.box)
            for name, centre in handle_points(rect).items():
                if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                    return name
            if rect.contains(point):
                return 'move'
        return 'draw' if self.video.contains(point) else None

    def event(self, viewport, event):
        """Handles a viewport event; True when it was the tracking's."""
        if self.mode == self.IDLE:
            return False
        etype = event.type()
        if etype == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.cancel()
            return True
        if self.mode != self.DRAWING or self.video is None:
            return False
        if etype not in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease,
                         QEvent.MouseButtonDblClick):
            return False
        point = self.preview._point_on_item(event.position().toPoint())
        drag = self.drag
        if etype == QEvent.MouseButtonPress and event.button() == Qt.RightButton:
            if drag is not None:
                self.drag = None
            else:
                self.cancel()
            self._update()
            return True
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            what = self._what_at(point)
            if what is None:
                return False
            start = self._rect(self.box) if self.box else None
            self.drag = {'mode': what, 'origin': point, 'start': start, 'rect': QRectF(start) if start else None}
            return True
        if etype == QEvent.MouseMove:
            if drag is None:
                what = self._what_at(point)
                viewport.setCursor(Qt.SizeAllCursor if what == 'move' else _CURSORS.get(what, Qt.CrossCursor))
                return what is not None
            mode = drag['mode']
            if mode == 'draw' or drag['start'] is None:
                drag['rect'] = QRectF(drag['origin'], point).normalized().intersected(self.video)
            elif mode == 'move':
                moved = drag['start'].translated(point - drag['origin'])
                dx = max(self.video.left() - moved.left(), 0) - max(moved.right() - self.video.right(), 0)
                dy = max(self.video.top() - moved.top(), 0) - max(moved.bottom() - self.video.bottom(), 0)
                drag['rect'] = moved.translated(dx, dy)
            else:
                drag['rect'] = resized(drag['start'], mode, point).intersected(self.video)
            self._update()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and drag is not None:
            self.drag = None
            box = self._box(drag['rect']) if drag.get('rect') is not None else None
            if box is not None:
                self.box = box
            self.bar.track_button.setEnabled(self.box is not None)
            self._update()
            return True
        return etype == QEvent.MouseButtonDblClick


# --------------------------------------------------------------------------- #
# The link dialog                                                             #
# --------------------------------------------------------------------------- #
class LinkDialog(utils.SimpleDialog):
    """What a track's channels drive, its smoothing and tolerance; the keys
    live in the preview, OK keeps them (one step to undo), Cancel puts the
    subtitle back."""

    def __init__(self, cue, found, window=None, new=False, parent=None):
        super().__init__(parent, title=_('tracking.links_title'))
        self.setObjectName('tracking_dialog')
        self.cue = cue
        self.host = window
        self.found = copy.deepcopy(found)
        self.new = new
        self.original = {key: copy.deepcopy(cue[key]) for key in ('tracking', 'animation') if key in cue}
        self.was_unsaved = session.UNSAVED
        self.step = None
        self.removed = False

        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(15, 10, 15, 10)
        column.setSpacing(10)
        self.offered = tracking.targets_for(cue)
        self.rows = []
        self.links_box = QWidget()
        self.links_box.setObjectName('tracking_links')
        self.links_grid = QGridLayout(self.links_box)
        self.links_grid.setContentsMargins(0, 0, 0, 0)
        self.links_grid.setHorizontalSpacing(8)
        self.links_grid.setVerticalSpacing(6)
        for place, word in enumerate(('tracking.column_source', 'tracking.column_target', 'tracking.column_amount')):
            header = QLabel(_(word))
            header.setProperty('class', 'widget_label')
            self.links_grid.addWidget(header, 0, place)
        self.links_grid.setColumnStretch(0, 1)
        self.links_grid.setColumnStretch(1, 1)
        column.addWidget(self.links_box)
        for link in self.found['links']:
            self._add_row(link['channel'], link['property'], tracking.factor_of(link))
        self.empty = QLabel(_('tracking.no_links'))
        self.empty.setObjectName('tracking_no_links')
        self.empty.setProperty('class', 'units_label')
        column.addWidget(self.empty)
        self.add_button = QPushButton(_('tracking.add_link'))
        self.add_button.setObjectName('tracking_add_link')
        self.add_button.clicked.connect(self._add_clicked)
        add_row = QHBoxLayout()
        add_row.addWidget(self.add_button)
        add_row.addStretch(1)
        column.addLayout(add_row)
        self._layout_rows()
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        smoothing_label = QLabel(_('tracking.smoothing'))
        smoothing_label.setProperty('class', 'widget_label')
        grid.addWidget(smoothing_label, 0, 0)
        self.smoothing = QSlider(Qt.Horizontal)
        self.smoothing.setObjectName('tracking_smoothing')
        self.smoothing.setRange(0, 100)
        self.smoothing.setValue(int(round(self.found['smoothing'] * 100)))
        self.smoothing.valueChanged.connect(self._changed)
        grid.addWidget(self.smoothing, 0, 1)
        tolerance_label = QLabel(_('tracking.tolerance'))
        tolerance_label.setProperty('class', 'widget_label')
        grid.addWidget(tolerance_label, 1, 0)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setObjectName('tracking_tolerance')
        self.tolerance.setDecimals(1)
        self.tolerance.setRange(0.5, 20.0)
        self.tolerance.setSingleStep(0.5)
        self.tolerance.setSuffix(' px')
        self.tolerance.setKeyboardTracking(False)
        self.tolerance.setValue(round(self.found['tolerance'] * PICTURE_PIXELS, 1))
        self.tolerance.valueChanged.connect(self._changed)
        grid.addWidget(self.tolerance, 1, 1)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        self.summary = QLabel()
        self.summary.setObjectName('tracking_summary')
        self.summary.setWordWrap(True)
        self.summary.setProperty('class', 'units_label')
        column.addWidget(self.summary)
        if not new:
            self.remove_button = QPushButton(_('tracking.remove'))
            self.remove_button.setObjectName('tracking_remove')
            self.remove_button.clicked.connect(self._remove)
            row = QHBoxLayout()
            row.addWidget(self.remove_button)
            row.addStretch(1)
            column.addLayout(row)
        self.content.layout().addWidget(body)
        self.resize(560, 340)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._apply)
        self._apply()

    # -- The links' rows ----------------------------------------------------

    def _add_row(self, channel, target, factor=1.0):
        """A row for one link: what of the track, what it drives, how much."""
        row = {}
        row['channel'] = QComboBox()
        row['channel'].setObjectName('tracking_link_channel')
        row['channel'].setAccessibleName(_('tracking.column_source'))
        for value, word in CHANNEL_WORDS:
            row['channel'].addItem(_(word), value)
        row['channel'].setCurrentIndex(max(0, row['channel'].findData(channel)))
        row['target'] = QComboBox()
        row['target'].setObjectName('tracking_link_target')
        row['target'].setAccessibleName(_('tracking.column_target'))
        for value in self.offered:
            row['target'].addItem(target_word(value), value)
        if row['target'].findData(target) < 0:
            row['target'].addItem(target_word(target), target)
        row['target'].setCurrentIndex(max(0, row['target'].findData(target)))
        row['factor'] = QDoubleSpinBox()
        row['factor'].setObjectName('tracking_link_factor')
        row['factor'].setAccessibleName(_('tracking.column_amount'))
        row['factor'].setToolTip(_('tracking.amount_tip'))
        row['factor'].setDecimals(2)
        row['factor'].setRange(-tracking.FACTOR_LIMIT, tracking.FACTOR_LIMIT)
        row['factor'].setSingleStep(0.1)
        row['factor'].setPrefix('× ')
        row['factor'].setKeyboardTracking(False)
        row['factor'].setValue(factor)
        row['remove'] = QPushButton('×')
        row['remove'].setObjectName('tracking_link_remove')
        row['remove'].setToolTip(_('tracking.remove_link'))
        row['remove'].setAccessibleName(_('tracking.remove_link'))
        row['remove'].setFixedWidth(28)
        row['channel'].currentIndexChanged.connect(self._changed)
        row['target'].currentIndexChanged.connect(self._changed)
        row['factor'].valueChanged.connect(self._changed)
        row['remove'].clicked.connect(lambda _checked=False, held=row: self._remove_row(held))
        self.rows.append(row)
        return row

    def _layout_rows(self):
        for index, row in enumerate(self.rows):
            for place, key in enumerate(('channel', 'target', 'factor', 'remove')):
                self.links_grid.addWidget(row[key], index + 1, place)
        self.empty.setVisible(not self.rows)
        self.links_box.setVisible(bool(self.rows))

    def _add_clicked(self):
        """A new link: a channel and a property no link joins yet."""
        used = {(row['channel'].currentData(), row['target'].currentData()) for row in self.rows}
        driven = {target for _channel, target in used}
        for channel, _word in CHANNEL_WORDS:
            free = [target for target in self.offered if target not in driven and (channel, target) not in used]
            if free:
                break
        else:
            channel, free = 'x', [target for target in self.offered if ('x', target) not in used] or list(self.offered)
        if not free:
            return
        self._add_row(channel, free[0])
        self._layout_rows()
        self._changed()

    def _remove_row(self, row):
        self.rows.remove(row)
        for key in ('channel', 'target', 'factor', 'remove'):
            self.links_grid.removeWidget(row[key])
            row[key].deleteLater()
        self._layout_rows()
        self._changed()

    def links(self):
        """The links as the rows say them."""
        return tracking.clean_links([{'channel': row['channel'].currentData(), 'property': row['target'].currentData(),
                                      'factor': row['factor'].value()} for row in self.rows])

    def current(self):
        """The track as the dialog says it now."""
        return dict(self.found, links=self.links(), smoothing=self.smoothing.value() / 100.0,
                    tolerance=self.tolerance.value() / PICTURE_PIXELS)

    def _changed(self, *_args):
        self.timer.start()

    def _apply(self):
        if self.step is None:
            history.history_append()
            self.step = history.top_snapshot()
        tracking.apply(self.cue, self.current(), _safe())
        session.set_unsaved(True)
        found = tracking.of(self.cue)
        animation = keyframes.of(self.cue) or {}
        count = sum(len(animation.get(target, []))
                    for target in {tracking.property_of(link['property']) for link in found['links']})
        lost = sum(last - first for first, last, bridged in tracking.gaps(found) if not bridged)
        words = _('tracking.summary').format(keys=count, samples=len(found['samples']))
        if lost > 0:
            words += ' ' + _('tracking.summary_lost').format(seconds=f'{lost:.1f}')
        self.summary.setText(words)
        _redraw(self.host)

    def _remove(self):
        self.timer.stop()
        tracking.remove(self.cue)
        self.removed = True
        session.set_unsaved(True)
        _redraw(self.host)
        super().accept()

    def accept(self):
        if self.timer.isActive():
            self.timer.stop()
            self._apply()
        _redraw(self.host)
        super().accept()

    def reject(self):
        """The subtitle as it was before the dialog, and no step to undo."""
        self.timer.stop()
        if self.step is not None:
            for key in ('tracking', 'animation'):
                if key in self.original:
                    self.cue[key] = copy.deepcopy(self.original[key])
                else:
                    self.cue.pop(key, None)
            session.capture_changes()
            if history.top_snapshot() is self.step:
                history.ALL_HISTORY.pop()
            session.set_unsaved(self.was_unsaved)
            self.step = None
            _redraw(self.host)
        super().reject()

    def _restyle(self, _name=None):
        try:
            if self.host is not None:
                self.setStyleSheet(self.host.styleSheet())
        except RuntimeError:
            pass

    @classmethod
    def edit(cls, cue, found, window=None, new=False):
        """Open it on `cue` with the track `found`. Whether OK kept it."""
        from subtitld.interface import animation_dialog
        dialog = cls(cue, found, window, new)
        return animation_dialog.run(dialog, window)


class PropertyLinkDialog(utils.SimpleDialog):
    """One value of a cue linked to a guide: which guide, what of its
    track, how much, and the smoothing and tolerance of the cue's copy of
    that guide's track (shared by its other values linked to it). The keys
    live in the preview, OK keeps them (one step to undo), Cancel puts the
    cue back; Unlink takes the link away."""

    def __init__(self, cue, path, offered, window=None, parent=None):
        super().__init__(parent, title=_('guide.link_title'))
        self.setObjectName('guide_link_dialog')
        self.cue = cue
        self.path = path
        self.host = window
        self.offered = list(offered)
        self.original = {key: copy.deepcopy(cue[key]) for key in ('tracking', 'animation') if key in cue}
        self.was_unsaved = session.UNSAVED
        self.step = None
        self.unlinked = False
        entry, link = tracking.linked(cue, path)
        self.was_linked = entry is not None
        if entry is None and self.offered:
            # Not linked yet: the smoothing and tolerance of the cue's copy
            # of the first guide offered, when it follows it for another value.
            entry = tracking.of(cue, str(self.offered[0].get('id') or ''))

        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(15, 10, 15, 10)
        column.setSpacing(10)
        what = QLabel(_('guide.link_what').format(value=target_word(path)))
        what.setObjectName('guide_link_what')
        what.setWordWrap(True)
        column.addWidget(what)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        def row(number, word, widget):
            label = QLabel(_(word))
            label.setProperty('class', 'widget_label')
            label.setBuddy(widget)
            grid.addWidget(label, number, 0)
            grid.addWidget(widget, number, 1)

        self.guide_box = QComboBox()
        self.guide_box.setObjectName('guide_link_guide')
        for guide in self.offered:
            self.guide_box.addItem(guides.label(guide, _), str(guide.get('id') or ''))
        row(0, 'guide.type', self.guide_box)
        self.channel_box = QComboBox()
        self.channel_box.setObjectName('guide_link_channel')
        for value, word in CHANNEL_WORDS:
            self.channel_box.addItem(_(word), value)
        channel = link['channel'] if link else DEFAULT_CHANNELS.get(path, 'x')
        self.channel_box.setCurrentIndex(max(0, self.channel_box.findData(channel)))
        row(1, 'tracking.column_source', self.channel_box)
        self.factor = QDoubleSpinBox()
        self.factor.setObjectName('guide_link_amount')
        self.factor.setToolTip(_('tracking.amount_tip'))
        self.factor.setDecimals(2)
        self.factor.setRange(-tracking.FACTOR_LIMIT, tracking.FACTOR_LIMIT)
        self.factor.setSingleStep(0.1)
        self.factor.setPrefix('× ')
        self.factor.setKeyboardTracking(False)
        self.factor.setValue(tracking.factor_of(link) if link else 1.0)
        row(2, 'tracking.column_amount', self.factor)
        self.smoothing = QSlider(Qt.Horizontal)
        self.smoothing.setObjectName('guide_link_smoothing')
        self.smoothing.setRange(0, 100)
        self.smoothing.setValue(int(round((entry or {}).get('smoothing', tracking.DEFAULT_SMOOTHING) * 100)))
        row(3, 'tracking.smoothing', self.smoothing)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setObjectName('guide_link_tolerance')
        self.tolerance.setDecimals(1)
        self.tolerance.setRange(0.5, 20.0)
        self.tolerance.setSingleStep(0.5)
        self.tolerance.setSuffix(' px')
        self.tolerance.setKeyboardTracking(False)
        self.tolerance.setValue(round((entry or {}).get('tolerance', tracking.DEFAULT_TOLERANCE) * PICTURE_PIXELS, 1))
        row(4, 'tracking.tolerance', self.tolerance)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        hint = QLabel(_('guide.link_hint'))
        hint.setObjectName('guide_link_hint')
        hint.setWordWrap(True)
        hint.setProperty('class', 'units_label')
        column.addWidget(hint)
        self.summary = QLabel()
        self.summary.setObjectName('guide_link_summary')
        self.summary.setWordWrap(True)
        self.summary.setProperty('class', 'units_label')
        column.addWidget(self.summary)
        if self.was_linked:
            self.unlink_button = QPushButton(_('keyframes.unlink_guide'))
            self.unlink_button.setObjectName('guide_link_unlink')
            self.unlink_button.clicked.connect(self._unlink)
            buttons = QHBoxLayout()
            buttons.addWidget(self.unlink_button)
            buttons.addStretch(1)
            column.addLayout(buttons)
        self.content.layout().addWidget(body)
        self.resize(480, 360)
        for widget in (self.guide_box, self.channel_box):
            widget.currentIndexChanged.connect(self._changed)
        for widget in (self.factor, self.tolerance, self.smoothing):
            widget.valueChanged.connect(self._changed)
        self.guide_box.currentIndexChanged.connect(self._guide_changed)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._apply)
        self._apply()

    def guide(self):
        return self.offered[self.guide_box.currentIndex()] if self.offered else None

    def _guide_changed(self, *_args):
        """Another guide: its smoothing and tolerance, if the cue follows it already."""
        entry = tracking.of({'tracking': self.original.get('tracking')}, self.guide_box.currentData() or '')
        if entry is None:
            return
        for widget, value in ((self.smoothing, int(round(entry['smoothing'] * 100))),
                              (self.tolerance, round(entry['tolerance'] * PICTURE_PIXELS, 1))):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)

    def _changed(self, *_args):
        self.timer.start()

    def _restore(self):
        for key in ('tracking', 'animation'):
            if key in self.original:
                self.cue[key] = copy.deepcopy(self.original[key])
            else:
                self.cue.pop(key, None)

    def _apply(self):
        """The link as the dialog says it, from the cue as it was."""
        if self.step is None:
            history.history_append()
            self.step = history.top_snapshot()
        self._restore()
        unlink(self.cue, self.path, _safe())
        guide = self.guide()
        if guide is not None:
            current = tracking.of(self.cue, str(guide.get('id') or ''))
            links = [link for link in (current or {}).get('links', []) if link['property'] != self.path]
            links.append({'channel': self.channel_box.currentData(), 'property': self.path,
                          'factor': self.factor.value()})
            made = guides.follow(self.cue, guide, links=links, smoothing=self.smoothing.value() / 100.0,
                                 tolerance=self.tolerance.value() / PICTURE_PIXELS)
            if made is not None:
                tracking.apply(self.cue, made, _safe())
        session.set_unsaved(True)
        entry, _link = tracking.linked(self.cue, self.path)
        animation = keyframes.of(self.cue) or {}
        if entry is not None:
            words = _('tracking.summary').format(keys=len(animation.get(tracking.property_of(self.path), [])),
                                                 samples=len(entry['samples']))
            lost = sum(last - first for first, last, bridged in tracking.gaps(entry) if not bridged)
            if lost > 0:
                words += ' ' + _('tracking.summary_lost').format(seconds=f'{lost:.1f}')
            self.summary.setText(words)
        else:
            self.summary.setText('')
        _redraw(self.host)

    def _unlink(self):
        self.timer.stop()
        self._restore()
        unlink(self.cue, self.path, _safe())
        self.unlinked = True
        session.set_unsaved(True)
        _redraw(self.host)
        super().accept()

    def accept(self):
        if self.timer.isActive():
            self.timer.stop()
            self._apply()
        _redraw(self.host)
        super().accept()

    def reject(self):
        """The cue as it was before the dialog, and no step to undo."""
        self.timer.stop()
        if self.step is not None:
            self._restore()
            session.capture_changes()
            if history.top_snapshot() is self.step:
                history.ALL_HISTORY.pop()
            session.set_unsaved(self.was_unsaved)
            self.step = None
            _redraw(self.host)
        super().reject()

    def _restyle(self, _name=None):
        try:
            if self.host is not None:
                self.setStyleSheet(self.host.styleSheet())
        except RuntimeError:
            pass

    @classmethod
    def edit(cls, cue, path, offered, window=None):
        """Open it on the value at `path` of `cue`. Whether OK kept it."""
        from subtitld.interface import animation_dialog
        dialog = cls(cue, path, offered, window)
        return animation_dialog.run(dialog, window)
