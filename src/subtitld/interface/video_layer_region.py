"""The region of the selected video layer, on the preview (VIDEO_LAYERS_PLAN.md).

While a video layer is selected and the video is paused, its region (the
part of the picture its effect may change, modules.cue_kinds) is outlined
over the picture with a handle at each corner and side. Dragged inside, it
moves; by a handle, it is resized (around its middle with Alt or Ctrl held:
the opposite side moves as much the other way); dragged anywhere else on
the picture, a new one is drawn. Each drag is one undo step. A layer with no region (its
effect finds its own place) shows a dashed frame around the whole picture.

A mask (modules.video_layer_masks) shows its shape in its region, tinted. A
polygon's points have handles of their own: dragged, they move (inside the
region); a double-click on the outline adds one there, a double-click on a
point takes it away (three are always left). A layer whose placement
moves (modules.video_layer_place: its region's x, y, width and height,
and its turn) shows it where it is at the frame on screen, turned, and a
change to a value that moves is a key there (modules.keyframes).

While the layer's Shapes effect is open in its pile
(interface.video_layer_shapes.editing), its shapes are edited instead of
the region: each rectangle, ellipse, polygon and drawing brought in
outlined, the selected one with handles (and a polygon's points), moved,
resized or drawn again the same way; a press on another selects it. What
else its SVG has is drawn, not edited. A drag is shown on the preview as it goes and kept when
let go, one undo step. They are shown where they are drawn at the frame on
screen: a layer whose placement moves (its keys, a guide it follows)
carries its shapes with it, and they are edited there.

The preview calls `paint()` from its video item's paint and `event()` from
its viewport's event filter, before its own subtitle drag. Positions are in
the video item's coordinates, the region's in 0..1 of the picture.
"""

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF

from subtitld.modules import cue_kinds, history, keyframes, session, video_layer_masks, video_layer_place, video_layers

HANDLE = 7          # a handle's side, in pixels
GRAB = 9            # how near a handle the pointer takes it
MIN_SIDE = 0.01     # the smallest a region is drawn, of the picture's side
COLOR = QColor('#ff3fa6a0')
_HANDLES = ('tl', 't', 'tr', 'r', 'br', 'b', 'bl', 'l')
CENTRED = Qt.AltModifier | Qt.ControlModifier     # held while a handle is dragged: resized around the middle
_CURSORS = {'tl': Qt.SizeFDiagCursor, 'br': Qt.SizeFDiagCursor, 'tr': Qt.SizeBDiagCursor, 'bl': Qt.SizeBDiagCursor,
            't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor, 'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor}


def selected_layer():
    """The selected cue when it is a video layer with a place on the picture
    (not a guide, which is never drawn), else None."""
    selected = session.SUBTITLE.selected if session.SUBTITLE is not None else None
    if isinstance(selected, dict) and cue_kinds.kind_of(selected) == cue_kinds.VIDEO \
            and not cue_kinds.is_guide(selected) and selected in session.SUBTITLE.segments:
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


def centred(event):
    """Whether a mouse event asks for a resize around the middle (Alt, or
    Ctrl where the desktop keeps Alt and a drag for moving windows)."""
    return bool(event.modifiers() & CENTRED)


def resized(rect, handle, point, centred=False, within=None):
    """`rect` with the side(s) `handle` names moved to `point`. `centred`:
    the opposite side(s) move as much the other way, so its middle stays
    where it is; `within`, a rect it is to stay inside, then holds both
    sides back alike."""
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    if centred:
        middle = rect.center()
        if 'l' in handle or 'r' in handle:
            half = abs(point.x() - middle.x())
            if within is not None:
                half = max(0.0, min(half, middle.x() - within.left(), within.right() - middle.x()))
            left, right = middle.x() - half, middle.x() + half
        if handle.startswith('t') or handle.startswith('b'):
            half = abs(point.y() - middle.y())
            if within is not None:
                half = max(0.0, min(half, middle.y() - within.top(), within.bottom() - middle.y()))
            top, bottom = middle.y() - half, middle.y() + half
        return QRectF(QPointF(left, top), QPointF(right, bottom))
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
        self.rest = None        # QTimer: the pointer resting while a selection is dragged
        self.frame = None       # the rect the edited shapes' picture stands at, and its turn (`_frame`)
        self.frame_turn = 0.0
        self.frame_pivot = QPointF()

    # A selection dragged: once the pointer rests this long, the frame on
    # screen is made with it there (video_layer_render.draft).
    REST_MS = 80

    def _rested(self):
        """The pointer rests in a drag: a glimpse of the frame on screen with the selection where it is now."""
        from subtitld.modules import video_layer_render
        drag = self.drag
        if drag is None or drag['rect'] is None or drag['mode'].startswith('point') \
                or drag['layer'] not in session.SUBTITLE.segments:
            return
        region = to_region(drag['rect'], self.video)
        if region is None:
            return
        now = self._now()
        key = video_layer_render.draft(drag['layer'], region, now)
        painter = getattr(self.preview, '_video_layer_patches', None)
        if painter is not None:
            painter.draft = (drag['layer'].get('id'), video_layer_render.draft_cue(drag['layer'], region, now), key) \
                if key else None
            self.preview._graphics_video_item.update()

    def _carry(self):
        """A layer drawn from what it is, not from a render (a mask that
        is a shape or a live pile, a live pile, a pile the engine works out
        on the frame), shows where its selection is dragged at once, on
        every move of the pointer: the preview's painter is told
        (`moving`). False for any other layer, which waits for a glimpse
        (`_rested`)."""
        from subtitld.modules import video_layer_builtin, video_layer_render
        drag = self.drag
        painter = getattr(self.preview, '_video_layer_patches', None)
        if drag is None or painter is None or drag['rect'] is None or drag['layer'] not in session.SUBTITLE.segments:
            return False
        layer = drag['layer']
        if cue_kinds.is_guide(layer):
            return False
        if cue_kinds.is_mask(layer):
            as_it_is = not video_layer_masks.generated(layer) or video_layer_builtin.live(layer)
        else:
            as_it_is = video_layer_builtin.live(layer) or video_layer_builtin.on_frame(layer)
        region = to_region(drag['rect'], self.video) if as_it_is else None
        if region is None:
            return False
        painter.moving = (layer.get('id'), video_layer_render.draft_cue(layer, region, self._now()))
        painter.changed.emit()
        return True

    def _rest_later(self):
        from PySide6.QtCore import QTimer
        if self.rest is None:
            self.rest = QTimer()
            self.rest.setSingleShot(True)
            self.rest.setInterval(self.REST_MS)
            self.rest.timeout.connect(self._rested)
        self.rest.start()

    def _drag_ended(self, layer, keep=False):
        """The drag is over: its draft stops unless let go where it was made (`keep`)."""
        from subtitld.modules import video_layer_render
        if self.rest is not None:
            self.rest.stop()
        painter = getattr(self.preview, '_video_layer_patches', None)
        if painter is not None:
            painter.draft = None
            if getattr(painter, 'moving', None) is not None:
                painter.moving = None
                painter.changed.emit()
        if not keep and layer is not None:
            video_layer_render.stop_draft(layer)

    def active(self):
        """A layer to edit, the picture painted, and the video paused."""
        playing = getattr(self.preview, 'is_playing', None)
        if playing is not None and playing():
            return None
        if self.video is None or self.video.width() <= 0:
            return None
        return selected_layer()

    def _now(self):
        """The media time of the frame on screen."""
        picture_time = getattr(self.preview, '_picture_time', None)
        return picture_time() if picture_time is not None else (session.SUBTITLE.position or 0.0)

    def _into(self, layer):
        return self._now() - float(layer.get('start') or 0.0)

    def region_of(self, layer):
        """The layer's region as it stands on screen (its placement may move)."""
        if video_layer_place.animates(layer):
            return video_layer_place.region_at(layer, self._into(layer))
        return cue_kinds.clean_region(layer.get('region'))

    def turn_of(self, layer):
        """The layer's turn on screen, in degrees."""
        return video_layer_place.rotation_at(layer, self._into(layer))

    def _local(self, layer, point, centre=None):
        """`point` in the layer's own unturned frame: turned back about
        `centre` (its rect's, by default)."""
        turn = self.turn_of(layer)
        if abs(turn) < 1e-9:
            return point
        if centre is None:
            rect = self.current_rect(layer)
            if rect is None:
                return point
            centre = rect.center()
        angle = math.radians(-turn)
        dx, dy = point.x() - centre.x(), point.y() - centre.y()
        return QPointF(centre.x() + dx * math.cos(angle) - dy * math.sin(angle),
                       centre.y() + dx * math.sin(angle) + dy * math.cos(angle))

    def current_rect(self, layer):
        if self.drag is not None and self.drag['layer'] is layer and self.drag['rect'] is not None:
            return self.drag['rect']
        region = self.region_of(layer)
        return to_rect(region, self.video) if region else None

    def current_points(self, layer):
        """A polygon mask's points over the picture, as dragged; [] for any other layer."""
        if video_layer_masks.shape_of(layer) != video_layer_masks.POLYGON:
            return []
        if self.drag is not None and self.drag['layer'] is layer and self.drag.get('points') is not None:
            points = self.drag['points']
        else:
            points = video_layer_masks.points_of(layer)
        box = self.current_rect(layer) or self.video
        return [QPointF(box.x() + x * box.width(), box.y() + y * box.height()) for x, y in points]

    def _shape_path(self, layer, rect):
        """The mask's shape over the picture, or None (not a drawn mask)."""
        shape = video_layer_masks.shape_of(layer)
        box = rect if rect is not None else self.video
        path = QPainterPath()
        if shape == video_layer_masks.RECT:
            path.addRect(box)
        elif shape == video_layer_masks.ELLIPSE:
            path.addEllipse(box)
        elif shape == video_layer_masks.POLYGON:
            path.addPolygon(QPolygonF(self.current_points(layer)))
            path.closeSubpath()
        else:
            return None
        return path

    # ---------------------------------------------------------------- painting
    def paint(self, painter, video_rect):
        self.video = QRectF(video_rect)
        layer = self.active()
        if layer is None:
            return
        shapes = self._shapes_editor(layer)
        if shapes is not None:
            self._paint_shapes(painter, shapes, layer)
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
        turn = self.turn_of(layer)
        if abs(turn) > 1e-9:
            # Turned about its centre, as it is laid.
            painter.translate(rect.center())
            painter.rotate(turn)
            painter.translate(-rect.center())
        # The rest of the picture a little darker, the region clear (unturned).
        shade = QColor(0, 0, 0, 70 if abs(turn) < 1e-9 else 0)
        for part in (QRectF(self.video.left(), self.video.top(), self.video.width(), rect.top() - self.video.top()),
                     QRectF(self.video.left(), rect.bottom(), self.video.width(), self.video.bottom() - rect.bottom()),
                     QRectF(self.video.left(), rect.top(), rect.left() - self.video.left(), rect.height()),
                     QRectF(rect.right(), rect.top(), self.video.right() - rect.right(), rect.height())):
            if part.width() > 0 and part.height() > 0:
                painter.fillRect(part, shade)
        mask = cue_kinds.is_mask(layer)
        path = self._shape_path(layer, rect) if mask else None
        if path is not None:
            # The mask's shape, tinted; its region a dashed frame around it.
            painter.setRenderHint(painter.RenderHint.Antialiasing, True)
            tint = QColor(COLOR)
            tint.setAlpha(60)
            painter.setPen(QPen(COLOR, 1.5))
            painter.setBrush(tint)
            painter.drawPath(path)
            painter.setRenderHint(painter.RenderHint.Antialiasing, False)
        painter.setPen(QPen(COLOR, 1 if path is not None else 1.5, Qt.DashLine if path is not None else Qt.SolidLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect)
        painter.setPen(QPen(QColor('#ff0b2a28'), 1))
        painter.setBrush(COLOR)
        for point in handle_points(rect).values():
            painter.drawRect(QRectF(point.x() - HANDLE / 2, point.y() - HANDLE / 2, HANDLE, HANDLE))
        painter.setRenderHint(painter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor('#ffffffff'))
        painter.setPen(QPen(COLOR, 1.5))
        for point in self.current_points(layer):
            painter.drawEllipse(point, HANDLE / 2 + 1, HANDLE / 2 + 1)
        painter.restore()

    # ------------------------------------------------------------------ mouse
    def _what_at(self, layer, point):
        for index, centre in enumerate(self.current_points(layer)):
            if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                return f'point{index}'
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
        if etype not in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease,
                         QEvent.MouseButtonDblClick):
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
        shapes = self._shapes_editor(layer)
        if shapes is not None:
            return self._shapes_event(viewport, event, shapes, point, layer)
        drag = self.drag
        # Handles and points are found, and dragged, in the layer's own
        # unturned frame; a move goes as the pointer does.
        raw = point
        point = self._local(layer, point, drag['start'].center() if drag is not None and drag.get('start') else None)
        if etype == QEvent.MouseButtonDblClick:
            return event.button() == Qt.LeftButton and self._edit_point(layer, point)
        if etype == QEvent.MouseButtonPress and event.button() == Qt.RightButton and drag is not None:
            self.drag = None
            self._drag_ended(drag['layer'])
            viewport.unsetCursor()
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            what = self._what_at(layer, point)
            if what is None:
                return False
            rect = self.current_rect(layer)
            self.drag = {'mode': what, 'origin': point, 'raw': raw, 'start': QRectF(rect) if rect is not None else None,
                         'rect': QRectF(rect) if rect is not None else None, 'layer': layer, 'points': None}
            if what.startswith('point'):
                self.drag['points'] = [list(p) for p in video_layer_masks.points_of(layer)]
                self.drag['rect'] = None
            return True
        if etype == QEvent.MouseMove:
            if drag is None:
                what = self._what_at(layer, point)
                if what == 'move' or (what or '').startswith('point'):
                    viewport.setCursor(Qt.SizeAllCursor)
                elif what in _CURSORS:
                    viewport.setCursor(_CURSORS[what])
                elif what == 'draw':
                    viewport.setCursor(Qt.CrossCursor)
                else:
                    viewport.unsetCursor()
                return what is not None
            mode = drag['mode']
            if mode.startswith('point'):
                box = self.current_rect(layer) or self.video
                if box.width() > 0 and box.height() > 0:
                    drag['points'][int(mode[5:])] = [min(max((point.x() - box.x()) / box.width(), 0.0), 1.0),
                                                     min(max((point.y() - box.y()) / box.height(), 0.0), 1.0)]
            elif mode == 'draw':
                drag['rect'] = QRectF(drag['raw'], raw).normalized().intersected(self.video)
            elif mode == 'move':
                delta = raw - drag['raw']
                moved = drag['start'].translated(delta)
                # Kept inside the picture, its size unchanged.
                dx = max(self.video.left() - moved.left(), 0) - max(moved.right() - self.video.right(), 0)
                dy = max(self.video.top() - moved.top(), 0) - max(moved.bottom() - self.video.bottom(), 0)
                drag['rect'] = moved.translated(dx, dy)
            else:
                drag['rect'] = resized(drag['start'], mode, point, centred(event), self.video).intersected(self.video)
            if not mode.startswith('point') and not self._carry():
                self._rest_later()
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and drag is not None:
            self.drag = None
            if drag['mode'].startswith('point'):
                points = video_layer_masks.clean_points(drag['points'])
                if points and points != video_layer_masks.points_of(drag['layer']) \
                        and drag['layer'] in session.SUBTITLE.segments:
                    self._set_points(drag['layer'], points)
                self.preview._graphics_video_item.update()
                return True
            rect = drag['rect']
            small = rect is None or rect.width() < MIN_SIDE * self.video.width() \
                or rect.height() < MIN_SIDE * self.video.height()
            # A draft let go where it was made is the glimpse the layer
            # needs now; the render's next steps start at once.
            self._drag_ended(drag['layer'], keep=True)
            if not small and drag['layer'] in session.SUBTITLE.segments:
                region = to_region(rect, self.video)
                if region is not None and region != self.region_of(drag['layer']):
                    history.history_append()
                    set_region(drag['layer'], region, self._now())
                    self._changed()
                    from subtitld.modules import video_layer_render
                    video_layer_render.automatic.poke()
            self.preview._graphics_video_item.update()
            return True
        return False

    # ------------------------------------------------------------- shapes
    @staticmethod
    def _shapes_editor(layer):
        from subtitld.interface import video_layer_shapes
        return video_layer_shapes.editing(layer)

    def _frame(self, layer):
        """Where `layer`'s shapes stand at the frame on screen: they are
        drawn on the picture, and the layer's picture is carried where the
        layer is laid (modules.video_layer_place.transform: moved, sized
        and turned by its keys or the guide it follows). `self.frame` is
        the rect the whole picture stands at over the video (the video's
        own for a layer laid where it was made), turned `self.frame_turn`
        degrees about `self.frame_pivot`."""
        self.frame, self.frame_turn, self.frame_pivot = QRectF(self.video), 0.0, self.video.center()
        placed = video_layer_place.placement_at(layer, self._into(layer)) if isinstance(layer, dict) else None
        if placed is None:
            return
        made, laid, turn = placed
        across, down = laid['w'] / made['w'], laid['h'] / made['h']
        self.frame = to_rect({'x': laid['x'] + laid['w'] / 2 - across * (made['x'] + made['w'] / 2),
                              'y': laid['y'] + laid['h'] / 2 - down * (made['y'] + made['h'] / 2),
                              'w': across, 'h': down}, self.video)
        self.frame_turn, self.frame_pivot = turn, to_rect(laid, self.video).center()

    def _unturned(self, point):
        """`point` over the video in the shapes' own unturned frame."""
        if abs(self.frame_turn) < 1e-9:
            return point
        angle = math.radians(-self.frame_turn)
        dx, dy = point.x() - self.frame_pivot.x(), point.y() - self.frame_pivot.y()
        return QPointF(self.frame_pivot.x() + dx * math.cos(angle) - dy * math.sin(angle),
                       self.frame_pivot.y() + dx * math.sin(angle) + dy * math.cos(angle))

    def _box(self, shape):
        return to_rect(shape, self.frame if self.frame is not None else self.video)

    def _points(self, shape, box=None):
        box = box if box is not None else self._box(shape)
        return [QPointF(box.x() + x * box.width(), box.y() + y * box.height()) for x, y in shape.get('points') or []]

    def _path(self, shape, box=None):
        box = box if box is not None else self._box(shape)
        path = QPainterPath()
        if shape['kind'] in ('rect', 'drawing'):
            path.addRect(box)
        elif shape['kind'] == 'ellipse':
            path.addEllipse(box)
        else:
            path.addPolygon(QPolygonF(self._points(shape, box)))
            path.closeSubpath()
        return path

    def _shown_shapes(self, editor):
        """The shapes as they stand on screen, a drag going on included."""
        shapes = editor.shapes()
        drag = self.drag
        if drag is not None and drag.get('editor') is editor and 0 <= drag['index'] < len(shapes):
            shapes[drag['index']] = drag['shape']
        return shapes

    def _paint_shapes(self, painter, editor, layer=None):
        self._frame(layer)
        painter.save()
        if abs(self.frame_turn) > 1e-9:
            # Turned about the layer's middle, as its picture is laid.
            painter.translate(self.frame_pivot)
            painter.rotate(self.frame_turn)
            painter.translate(-self.frame_pivot)
        painter.setRenderHint(painter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.NoBrush)
        selected = editor.selected if editor.editable(editor.selected) else -1
        shapes = self._shown_shapes(editor)
        for index, shape in enumerate(shapes):
            if index != selected and editor.editable(index):
                painter.setPen(QPen(COLOR, 1, Qt.DashLine))
                painter.drawPath(self._path(shape))
        if 0 <= selected < len(shapes):
            shape = shapes[selected]
            box = self._box(shape)
            painter.setPen(QPen(COLOR, 1.5))
            painter.drawPath(self._path(shape, box))
            painter.setRenderHint(painter.RenderHint.Antialiasing, False)
            if shape['kind'] != 'rect':
                painter.setPen(QPen(COLOR, 1, Qt.DashLine))
                painter.drawRect(box)
            painter.setPen(QPen(QColor('#ff0b2a28'), 1))
            painter.setBrush(COLOR)
            for point in handle_points(box).values():
                painter.drawRect(QRectF(point.x() - HANDLE / 2, point.y() - HANDLE / 2, HANDLE, HANDLE))
            painter.setRenderHint(painter.RenderHint.Antialiasing, True)
            painter.setBrush(QColor('#ffffffff'))
            painter.setPen(QPen(COLOR, 1.5))
            for point in self._points(shape, box):
                painter.drawEllipse(point, HANDLE / 2 + 1, HANDLE / 2 + 1)
        painter.restore()

    def _shape_at(self, editor, point):
        """(index, what) under `point`: the selected shape's point, handle or
        inside first, then another shape's inside; (None, 'draw') on the
        picture elsewhere; (None, None) off it."""
        shapes = self._shown_shapes(editor)
        selected = editor.selected if editor.editable(editor.selected) else -1
        if 0 <= selected < len(shapes):
            shape = shapes[selected]
            box = self._box(shape)
            for number, centre in enumerate(self._points(shape, box)):
                if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                    return selected, f'point{number}'
            for name, centre in handle_points(box).items():
                if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                    return selected, name
            if self._path(shape, box).contains(point) or box.contains(point):
                return selected, 'move'
        for index in reversed(range(len(shapes))):
            if index != selected and editor.editable(index) and self._path(shapes[index]).contains(point):
                return index, 'move'
        if self.frame.contains(point) and (abs(self.frame_turn) > 1e-9 or self.video.contains(point)):
            return (selected if selected >= 0 else None), 'draw'
        return None, None

    def _shape_from(self, shape, rect):
        """`shape` with its box at `rect` (over the video, in the shapes'
        frame: inside the picture they are drawn on)."""
        frame = self.frame
        rect = rect.normalized().intersected(frame)
        return dict(shape, x=(rect.x() - frame.x()) / frame.width(), y=(rect.y() - frame.y()) / frame.height(),
                    w=max(rect.width() / frame.width(), 0.01), h=max(rect.height() / frame.height(), 0.01))

    def _shapes_event(self, viewport, event, editor, point, layer=None):
        etype = event.type()
        drag = self.drag
        self._frame(drag['layer'] if drag is not None and drag.get('editor') is not None else layer)
        point = self._unturned(point)
        if etype == QEvent.MouseButtonDblClick:
            return event.button() == Qt.LeftButton and self._edit_shape_point(editor, point)
        if etype == QEvent.MouseButtonPress and event.button() == Qt.RightButton and drag is not None:
            self.drag = None
            editor.end_try()
            viewport.unsetCursor()
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            index, what = self._shape_at(editor, point)
            if what is None:
                return False
            if what == 'draw' and index is None:
                # No shape to edit yet: one drawn where the pointer goes.
                editor.add()
                editor = self._shapes_editor(selected_layer()) or editor
                index = editor.selected
            if index != editor.selected:
                editor.select(index)
            shape = dict(editor.shapes()[index])
            self.drag = {'editor': editor, 'index': index, 'mode': what, 'origin': point, 'start': self._box(shape),
                         'shape': shape, 'first': dict(shape), 'layer': selected_layer()}
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseMove:
            if drag is None:
                _index, what = self._shape_at(editor, point)
                if what == 'move' or (what or '').startswith('point'):
                    viewport.setCursor(Qt.SizeAllCursor)
                elif what in _CURSORS:
                    viewport.setCursor(_CURSORS[what])
                elif what == 'draw':
                    viewport.setCursor(Qt.CrossCursor)
                else:
                    viewport.unsetCursor()
                return what is not None
            mode, shape = drag['mode'], drag['first']
            if mode.startswith('point'):
                box = drag['start']
                points = [list(p) for p in shape.get('points') or []]
                if box.width() > 0 and box.height() > 0:
                    points[int(mode[5:])] = [min(max((point.x() - box.x()) / box.width(), 0.0), 1.0),
                                             min(max((point.y() - box.y()) / box.height(), 0.0), 1.0)]
                drag['shape'] = dict(shape, points=points)
            elif mode == 'draw':
                drag['shape'] = self._shape_from(shape, QRectF(drag['origin'], point))
            elif mode == 'move':
                moved = drag['start'].translated(point - drag['origin'])
                frame = self.frame
                dx = max(frame.left() - moved.left(), 0) - max(moved.right() - frame.right(), 0)
                dy = max(frame.top() - moved.top(), 0) - max(moved.bottom() - frame.bottom(), 0)
                drag['shape'] = self._shape_from(shape, moved.translated(dx, dy))
            else:
                drag['shape'] = self._shape_from(shape, resized(drag['start'], mode, point, centred(event),
                                                                 self.frame))
            editor.try_shape(drag['index'], drag['shape'])
            self.preview._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and drag is not None:
            self.drag = None
            shape = drag['shape']
            small = drag['mode'] == 'draw' and (shape['w'] < MIN_SIDE * 2 or shape['h'] < MIN_SIDE * 2)
            if small or drag['layer'] not in session.SUBTITLE.segments:
                editor.end_try()
            else:
                editor.keep_shape(drag['index'], shape)
            self.preview._graphics_video_item.update()
            return True
        return False

    def _edit_shape_point(self, editor, point):
        """A double-click on the selected polygon: a point there taken away,
        or one added on its outline there. True when it was one of those."""
        shapes = editor.shapes()
        index = editor.selected
        if not 0 <= index < len(shapes) or shapes[index]['kind'] != 'polygon' \
                or not editor.editable(index):
            return False
        shape = shapes[index]
        box = self._box(shape)
        points = self._points(shape, box)
        stored = shape['points']
        for number, centre in enumerate(points):
            if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                if len(stored) > 3:
                    editor.keep_shape(index, dict(shape, points=stored[:number] + stored[number + 1:]))
                    self.preview._graphics_video_item.update()
                return True
        best = None
        for number, start in enumerate(points):
            distance = _distance_to_segment(point, start, points[(number + 1) % len(points)])
            if distance <= GRAB and (best is None or distance < best[0]):
                best = (distance, number)
        if best is None or box.width() <= 0 or box.height() <= 0:
            return False
        added = [min(max((point.x() - box.x()) / box.width(), 0.0), 1.0),
                 min(max((point.y() - box.y()) / box.height(), 0.0), 1.0)]
        editor.keep_shape(index, dict(shape, points=stored[:best[1] + 1] + [added] + stored[best[1] + 1:]))
        self.preview._graphics_video_item.update()
        return True

    def _changed(self):
        session.set_unsaved(True)
        changed = getattr(self.preview, 'video_layer_region_changed', None)
        if changed is not None:
            changed.emit()

    def _set_points(self, layer, points):
        history.history_append()
        layer['mask_points'] = points
        self._changed()

    def _edit_point(self, layer, point):
        """A double-click on a polygon mask: a point there taken away, or one
        added on the outline there. True when it was one of those."""
        points = self.current_points(layer)
        if not points:
            return False
        stored = video_layer_masks.points_of(layer)
        for index, centre in enumerate(points):
            if abs(centre.x() - point.x()) <= GRAB and abs(centre.y() - point.y()) <= GRAB:
                if len(stored) > 3:
                    self._set_points(layer, stored[:index] + stored[index + 1:])
                    self.preview._graphics_video_item.update()
                return True
        best = None
        for index, start in enumerate(points):
            end = points[(index + 1) % len(points)]
            distance = _distance_to_segment(point, start, end)
            if distance <= GRAB and (best is None or distance < best[0]):
                best = (distance, index)
        if best is None:
            return False
        box = self.current_rect(layer) or self.video
        if box.width() <= 0 or box.height() <= 0:
            return False
        added = [min(max((point.x() - box.x()) / box.width(), 0.0), 1.0),
                 min(max((point.y() - box.y()) / box.height(), 0.0), 1.0)]
        self._set_points(layer, stored[:best[1] + 1] + [added] + stored[best[1] + 1:])
        self.preview._graphics_video_item.update()
        return True


def set_region(layer, region, now):
    """Set a layer's region with the playhead at `now` (seconds of the
    video): each of its x, y, width and height that moves (by keys, or a
    guide it is linked to) keyed there or moved all along, as Record says
    (modules.recording); the region itself for the others."""
    from subtitld.modules import recording
    at = keyframes.time_in(layer, now, video_layers.fps())
    base = video_layer_place.base_region(layer) if layer.get('region') else dict(region)
    current = video_layer_place.region_at(layer, at)
    for path, axis in zip(video_layer_place.REGION_PATHS, ('x', 'y', 'w', 'h')):
        if recording.moves(layer, path):
            if abs(region[axis] - current[axis]) > 1e-7:
                recording.set_value(layer, path, at, round(region[axis], 6))
        else:
            base[axis] = region[axis]
    layer['region'] = cue_kinds.clean_region(base) or layer.get('region')


def _distance_to_segment(point, start, end):
    dx, dy = end.x() - start.x(), end.y() - start.y()
    length = dx * dx + dy * dy
    if length <= 0:
        return math.hypot(point.x() - start.x(), point.y() - start.y())
    share = min(max(((point.x() - start.x()) * dx + (point.y() - start.y()) * dy) / length, 0.0), 1.0)
    return math.hypot(point.x() - start.x() - share * dx, point.y() - start.y() - share * dy)
