"""The region of the selected video layer, on the preview (VIDEO_LAYERS_PLAN.md).

While a video layer is selected and the video is paused, its region (the
part of the picture its effect may change, modules.cue_kinds) is outlined
over the picture with a handle at each corner and side. Dragged inside, it
moves; by a handle, it is resized; dragged anywhere else on the picture, a
new one is drawn. Each drag is one undo step. A layer with no region (its
effect finds its own place) shows a dashed frame around the whole picture.

The preview calls `paint()` from its video item's paint and `event()` from
its viewport's event filter, before its own subtitle drag. Positions are in
the video item's coordinates, the region's in 0..1 of the picture.
"""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen

from subtitld.modules import cue_kinds, history, session

HANDLE = 7          # a handle's side, in pixels
GRAB = 9            # how near a handle the pointer takes it
MIN_SIDE = 0.01     # the smallest a region is drawn, of the picture's side
COLOR = QColor('#ff3fa6a0')
_HANDLES = ('tl', 't', 'tr', 'r', 'br', 'b', 'bl', 'l')
_CURSORS = {'tl': Qt.SizeFDiagCursor, 'br': Qt.SizeFDiagCursor, 'tr': Qt.SizeBDiagCursor, 'bl': Qt.SizeBDiagCursor,
            't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor, 'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor}


def selected_layer():
    """The selected cue when it is a video layer, else None."""
    selected = session.SUBTITLE.selected if session.SUBTITLE is not None else None
    if isinstance(selected, dict) and cue_kinds.kind_of(selected) == cue_kinds.VIDEO \
            and selected in session.SUBTITLE.segments:
        return selected
    return None


def to_rect(region, video):
    """A region (0..1) as a rect over `video`, the picture's rect."""
    return QRectF(video.x() + region['x'] * video.width(), video.y() + region['y'] * video.height(),
                  region['w'] * video.width(), region['h'] * video.height())


def to_region(rect, video):
    """A rect over `video` as a region, clipped to the picture; None when
    nothing of it is left."""
    if video.width() <= 0 or video.height() <= 0:
        return None
    rect = rect.normalized().intersected(video)
    return cue_kinds.clean_region({'x': (rect.x() - video.x()) / video.width(),
                                   'y': (rect.y() - video.y()) / video.height(),
                                   'w': rect.width() / video.width(), 'h': rect.height() / video.height()})


def handle_points(rect):
    """{handle: its centre} of a rect."""
    x0, y0, x1, y1, cx, cy = rect.left(), rect.top(), rect.right(), rect.bottom(), rect.center().x(), rect.center().y()
    return {'tl': QPointF(x0, y0), 't': QPointF(cx, y0), 'tr': QPointF(x1, y0), 'r': QPointF(x1, cy),
            'br': QPointF(x1, y1), 'b': QPointF(cx, y1), 'bl': QPointF(x0, y1), 'l': QPointF(x0, cy)}


def resized(rect, handle, point):
    """`rect` with the side(s) `handle` names moved to `point`."""
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    if 'l' in handle:
        left = point.x()
    if 'r' in handle:
        right = point.x()
    if handle.startswith('t'):
        top = point.y()
    if handle.startswith('b'):
        bottom = point.y()
    return QRectF(QPointF(left, top), QPointF(right, bottom)).normalized()


class RegionEditor:
    """The selected layer's region on one preview."""

    def __init__(self, preview):
        self.preview = preview
        self.video = None       # the picture's rect at the last paint
        self.drag = None        # {'mode': 'move'|'draw'|<handle>, 'origin', 'start', 'rect', 'layer'}

    def active(self):
        """A layer to edit, the picture painted, and the video paused."""
        from PySide6.QtMultimedia import QMediaPlayer
        player = getattr(self.preview, '_media_player', None)
        if player is not None and player.playbackState() == QMediaPlayer.PlayingState:
            return None
        if self.video is None or self.video.width() <= 0:
            return None
        return selected_layer()

    def current_rect(self, layer):
        if self.drag is not None and self.drag['layer'] is layer and self.drag['rect'] is not None:
            return self.drag['rect']
        region = cue_kinds.clean_region(layer.get('region'))
        return to_rect(region, self.video) if region else None

    # ---------------------------------------------------------------- painting
    def paint(self, painter, video_rect):
        self.video = QRectF(video_rect)
        layer = self.active()
        if layer is None:
            return
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing, False)
        rect = self.current_rect(layer)
        if rect is None:
            # No region: the effect may change any of the picture.
            pen = QPen(COLOR, 1, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.video.adjusted(1, 1, -2, -2))
            painter.restore()
            return
        # The rest of the picture a little darker, the region clear.
        shade = QColor(0, 0, 0, 70)
        for part in (QRectF(self.video.left(), self.video.top(), self.video.width(), rect.top() - self.video.top()),
                     QRectF(self.video.left(), rect.bottom(), self.video.width(), self.video.bottom() - rect.bottom()),
                     QRectF(self.video.left(), rect.top(), rect.left() - self.video.left(), rect.height()),
                     QRectF(rect.right(), rect.top(), self.video.right() - rect.right(), rect.height())):
            if part.width() > 0 and part.height() > 0:
                painter.fillRect(part, shade)
        painter.setPen(QPen(COLOR, 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect)
        painter.setPen(QPen(QColor('#ff0b2a28'), 1))
        painter.setBrush(COLOR)
        for point in handle_points(rect).values():
            painter.drawRect(QRectF(point.x() - HANDLE / 2, point.y() - HANDLE / 2, HANDLE, HANDLE))
        painter.restore()

    # ------------------------------------------------------------------ mouse
    def _what_at(self, layer, point):
        rect = self.current_rect(layer)
        if rect is not None:
            for name, centre in handle_points(rect).items():
                if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                    return name
            if rect.contains(point):
                return 'move'
        return 'draw' if self.video.contains(point) else None

    def event(self, viewport, event):
        """Handles a viewport event; True when it was the region's."""
        etype = event.type()
        if etype not in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        layer = self.active()
        if layer is None:
            if self.drag is not None:
                self.drag = None
            return False
        from subtitld.modules import collab_service
        if collab_service.locked_by(layer.get('id')):
            return False
        point = self.preview._point_on_item(event.position().toPoint())
        drag = self.drag
        if etype == QEvent.MouseButtonPress and event.button() == Qt.RightButton and drag is not None:
            self.drag = None
            viewport.unsetCursor()
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            what = self._what_at(layer, point)
            if what is None:
                return False
            rect = self.current_rect(layer)
            self.drag = {'mode': what, 'origin': point, 'start': QRectF(rect) if rect is not None else None,
                         'rect': QRectF(rect) if rect is not None else None, 'layer': layer}
            return True
        if etype == QEvent.MouseMove:
            if drag is None:
                what = self._what_at(layer, point)
                if what == 'move':
                    viewport.setCursor(Qt.SizeAllCursor)
                elif what in _CURSORS:
                    viewport.setCursor(_CURSORS[what])
                elif what == 'draw':
                    viewport.setCursor(Qt.CrossCursor)
                else:
                    viewport.unsetCursor()
                return what is not None
            mode = drag['mode']
            if mode == 'draw':
                drag['rect'] = QRectF(drag['origin'], point).normalized().intersected(self.video)
            elif mode == 'move':
                delta = point - drag['origin']
                moved = drag['start'].translated(delta)
                # Kept inside the picture, its size unchanged.
                dx = max(self.video.left() - moved.left(), 0) - max(moved.right() - self.video.right(), 0)
                dy = max(self.video.top() - moved.top(), 0) - max(moved.bottom() - self.video.bottom(), 0)
                drag['rect'] = moved.translated(dx, dy)
            else:
                drag['rect'] = resized(drag['start'], mode, point).intersected(self.video)
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and drag is not None:
            self.drag = None
            rect = drag['rect']
            small = rect is None or rect.width() < MIN_SIDE * self.video.width() \
                or rect.height() < MIN_SIDE * self.video.height()
            if not small and drag['layer'] in session.SUBTITLE.segments:
                region = to_region(rect, self.video)
                if region is not None and region != cue_kinds.clean_region(drag['layer'].get('region')):
                    history.history_append()
                    drag['layer']['region'] = region
                    session.set_unsaved(True)
                    changed = getattr(self.preview, 'video_layer_region_changed', None)
                    if changed is not None:
                        changed.emit()
            self.preview._graphics_video_item.update()
            return True
        return False
