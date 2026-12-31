import logging
import math
import os
import threading
import time

from PySide6.QtWidgets import QApplication, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget, QGraphicsScene, QGraphicsView, QFrame, QGraphicsOpacityEffect, QSizePolicy, QRubberBand
from PySide6.QtCore import QPropertyAnimation, QEasingCurve, Qt, QRect, QRectF, QPoint, QPointF, QSize, QMargins, QMarginsF, Signal, QTimer, QEvent, QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor, QFont, QBrush, QImage, QPolygonF
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QMediaMetaData
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem

from subtitld.interface import canvas_picture
from subtitld.interface import subtitle_renderer
from subtitld.interface import utils
from subtitld.interface import video_layer_patches
from subtitld.interface import video_layer_region
from subtitld.interface import motion_tracking
from subtitld.interface import scrub_frames
from subtitld.interface import video_frames
from subtitld.interface.translation import _

from subtitld.modules import canvas
from subtitld.modules import cue_kinds
from subtitld.modules import console
from subtitld.modules import history
from subtitld.modules import markup
from subtitld.modules import position as subtitle_position
from subtitld.modules import session
from subtitld.modules import stacking
from subtitld.modules import subtitles
from subtitld.modules import subtitle_styles
from subtitld.modules import audioengine #AudaspaceAudioDevice
from subtitld.modules import appearance
from subtitld.modules import video_engine
from subtitld.modules import video_layer_bakes
from subtitld.modules import video_layers
from subtitld.modules.segment import text_of
    

# The playhead this many seconds on from where the subtitles ahead were last
# rendered from: they are rendered from here (`update_subtitle_layer`).
PREFETCH_STEP = 0.5


def frame_step_position(position, fps, frames=1):
    """Where a step of `frames` frames from `position` lands: the start of
    that frame, a millisecond in. The player seeks to whole milliseconds,
    cutting the rest off, so a seek to the exact start would show the frame
    before it."""
    fps = float(fps) if fps and fps > 0 else 25.0
    shown = math.floor(position * fps + 1e-6)
    frame = shown + frames
    if frame <= 0:
        return 0.0
    return frame / fps + 0.001


class PlayerWidget(QWidget):
    position_changed_signal = Signal()
    # The selected video layer's region was drawn, moved or resized on the picture.
    video_layer_region_changed = Signal()
    # The player reached the end of a video without showing a single frame:
    # it cannot decode the picture here (AV1 with no GPU to decode it, say).
    # Once per video loaded.
    picture_unavailable_signal = Signal()
    # The picture started or stopped playing: True or False.
    playing_changed = Signal(bool)
    # On the video engine: the file's own sound was opened (on a thread).
    _file_sound_opened = Signal(int, object)
    def __init__(widget, parent=None):
        super().__init__(parent)
        widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum)
        widget.setLayout(QVBoxLayout())
        widget.layout().setContentsMargins(0, 0, 0, 0)

        # The picture's player: our own engine, or, where its library is not,
        # QMediaPlayer, which answers the same calls (modules.video_engine)
        # and paints a frame with whichever video layers have come.
        # The engine plays no sound: it follows the sound engine's clock.
        widget._engine = video_engine.enabled()
        logging.getLogger(__name__).debug("The preview's player: %s", video_engine.said())
        if widget._engine:
            from subtitld.modules.video_engine import player as engine_player
            widget._media_player = engine_player.Player(widget)
            widget._media_player.clock = widget._sound_clock
            widget._media_player.length = lambda: (session.VIDEO or {}).get('duration')
            # Its frames come whole, the video layers on them. What is laid
            # over each is worked out on the engine's own thread, from the
            # scene asked for here when something may have changed.
            widget._media_player.scene = widget._scene_over
            widget._media_player.frame_rate = video_layers.fps
            widget._media_player.loop_start = widget._repeat_start
            widget._audio_output = None
            QApplication.instance().aboutToQuit.connect(widget._media_player.close)
        else:
            widget._media_player = QMediaPlayer()
            console.quiet_video_player()

            # Parented, so that Qt deletes it (see `hand_sound_to_engine`).
            widget._audio_output = QAudioOutput(widget)
            widget._media_player.setAudioOutput(widget._audio_output)
            # Direct: the seek must come before the new pipeline shows a frame.
            widget._media_player.audioOutputChanged.connect(widget._sound_handed_over, Qt.DirectConnection)

        widget._audio_device = audioengine.SoundDeviceAudioEngine()
        # On the engine, the file's own sound played by the sound engine
        # until it has it extracted (`_play_file_sound`): its track, clip
        # and source.
        widget._file_sound = None
        widget._file_sound_token = 0
        widget._file_sound_opened.connect(widget._on_file_sound_opened)

        # play() starts the picture when the sound starts being heard; this
        # timer waits for that moment (see `_start_picture`).
        widget._video_start_timer = QTimer(widget)
        widget._video_start_timer.setSingleShot(True)
        widget._video_start_timer.timeout.connect(widget._start_picture)
        widget._picture_at = None
        widget._picture_polls = 0
        # A dragged playhead's frames, from a small copy of the video
        # (interface.scrub_frames); and where the subtitles ahead were
        # last rendered from (`update_subtitle_layer`).
        widget._scrubber = scrub_frames.Scrubber(widget)
        widget._prefetched = None
        # The player's frames, made ready to draw off this thread
        # (interface.video_frames). The engine's come ready.
        widget._frames = None if widget._engine else video_frames.Scaler(widget)

        # Bridge USFX Phase 2 per-member completion to the engine: when a
        # deferred dub WAV lands on disk, ask the engine to preload it
        # right away instead of waiting for an audio-callback miss.
        # The signal is emitted from the extractor worker thread, but
        # `subtitle_clips` is main-thread-only — so we explicitly request
        # a QueuedConnection. Auto-promote relies on the receiver being
        # a QObject; a plain closure has no affinity, so we say it out
        # loud. Because `connect()` runs here on the main thread,
        # QueuedConnection dispatches the slot through the main event
        # loop, which is what we want.
        try:
            from subtitld.modules.signals import SIGNALS as _SESSION_SIGNALS

            def _on_member_ready(arcname, target_path):
                if hasattr(widget, '_audio_device'):
                    widget._audio_device.on_usfx_member_ready(arcname, target_path)

            widget._usfx_member_ready_slot = _on_member_ready  # keep ref so Qt doesn't drop the connection
            _SESSION_SIGNALS.usfx_member_ready.connect(_on_member_ready, Qt.QueuedConnection)
        except Exception:
            pass

        widget._graphics_scene = QGraphicsScene()
        widget._graphics_view = QGraphicsView(widget._graphics_scene)
        widget._graphics_view.setFrameShadow(QFrame.Plain)
        widget._graphics_view.setFrameShape(QFrame.NoFrame)
        widget._graphics_view.setRenderHints(QPainter.Antialiasing)
        widget._graphics_view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        widget._graphics_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
       
        outer = widget

        class graphicsvideoitem(QGraphicsVideoItem):
            def __init__(self):
                super().__init__()

            def nativeSize(self):
                if outer._engine:
                    return outer._media_player.native_size()
                return super().nativeSize()

            def paint(self, painter, option, widget):
                # The playhead dragged, the copy's frame covers the player's
                # (the item is the picture's rectangle, no bars): it is not
                # drawn under it.
                # Else the player's frame, made ready to draw on a thread of
                # its own (interface.video_frames; the one before, for the
                # moment a new one takes to be made); the item draws it
                # itself only when there is none.
                scrub_image = outer._scrubber.image
                made = outer._made_image() if scrub_image is None else None
                if scrub_image is None and made is None and not outer._engine and outer._qt_may_draw():
                    super().paint(painter, option, widget)

                # If the QMediaPlayer has nothing in its sink right now (which
                # happens when playback hits EndOfMedia and Qt clears the last
                # frame to black), overpaint the cached `_last_video_frame`
                # so the picture stays visible.
                sink = self.videoSink()
                current = sink.videoFrame() if sink is not None else None
                cached = outer._last_video_frame
                if (scrub_image is None and made is None and (current is None or not current.isValid())
                        and cached is not None and cached.isValid()):
                    try:
                        image = video_frames.image(cached)
                    except Exception:
                        image = None
                    if image is not None and not image.isNull():
                        item_rect = self.boundingRect()
                        scale = min(item_rect.width() / image.width(), item_rect.height() / image.height())
                        vw = image.width() * scale
                        vh = image.height() * scale
                        vx = item_rect.x() + (item_rect.width() - vw) / 2.0
                        vy = item_rect.y() + (item_rect.height() - vh) / 2.0
                        painter.drawImage(QRectF(vx, vy, vw, vh), image)

                painter.setRenderHint(QPainter.Antialiasing)

                # Actual video content rect inside the item (letterboxed).
                item_rect = self.boundingRect()
                native = self.nativeSize()
                shown_canvas = session.SUBTITLE.canvas if canvas.is_audio() else None
                if outer._engine:
                    # Sound alone: the engine lays the video layers over the
                    # canvas as over a video's frames, and its frame is drawn.
                    outer._tell_canvas()
                if shown_canvas:
                    # Sound alone: its canvas where the picture would be
                    # (modules.canvas), over whatever the player shows of it.
                    picture = canvas_picture.image(shown_canvas)
                    scale = min(item_rect.width() / picture.width(), item_rect.height() / picture.height())
                    vw = picture.width() * scale
                    vh = picture.height() * scale
                    video_rect = QRectF(item_rect.x() + (item_rect.width() - vw) / 2.0,
                                        item_rect.y() + (item_rect.height() - vh) / 2.0, vw, vh)
                    painter.fillRect(item_rect, Qt.black)
                    if not (outer._engine and made is not None):
                        painter.setRenderHint(QPainter.SmoothPixmapTransform)
                        painter.drawImage(video_rect, picture)
                elif native is not None and native.width() > 0 and native.height() > 0:
                    scale = min(item_rect.width() / native.width(), item_rect.height() / native.height())
                    vw = native.width() * scale
                    vh = native.height() * scale
                    vx = item_rect.x() + (item_rect.width() - vw) / 2.0
                    vy = item_rect.y() + (item_rect.height() - vh) / 2.0
                    video_rect = QRectF(vx, vy, vw, vh)
                else:
                    video_rect = QRectF(item_rect)

                # The playhead dragged: the copy's frame of where it is, until
                # the player's own comes (interface.scrub_frames).
                ratio = widget.devicePixelRatioF() if widget is not None else 1.0
                wanted = outer._scrubber.draw_size(video_rect.width() * ratio, video_rect.height() * ratio)
                outer._draw_size(video_rect.width() * ratio, video_rect.height() * ratio)
                picture = scrub_image if scrub_image is not None else made
                if picture is not None and (not shown_canvas or outer._engine):
                    if picture.size().toTuple() == wanted:
                        # Made at the size it is drawn: put on whole pixels
                        # as it is, which is ten times quicker than scaled.
                        picture.setDevicePixelRatio(ratio)
                        painter.drawImage(QPointF(round(video_rect.x() * ratio) / ratio,
                                                  round(video_rect.y() * ratio) / ratio), picture)
                    else:
                        painter.save()
                        painter.setRenderHint(QPainter.SmoothPixmapTransform)
                        painter.drawImage(video_rect, picture)
                        painter.restore()

                # The video layers' patches for the very frame painted, lowest
                # layer first, under the titles and subtitles. The engine's
                # frame has them on it already (modules.video_engine): it is
                # only asked whether they are still what they were.
                patches = None
                if outer._engine and picture is made and made is not None:
                    outer._media_player.check()
                else:
                    patches = outer._video_layer_patches.layers(
                        outer._picture_time(), playing=outer.is_playing(),
                        shown=(video_rect.width() * ratio, video_rect.height() * ratio))
                if patches:
                    painter.save()
                    painter.setRenderHint(QPainter.SmoothPixmapTransform)
                    for area, image in patches:
                        painter.drawImage(QRectF(video_rect.x() + area.x() * video_rect.width(),
                                                 video_rect.y() + area.y() * video_rect.height(),
                                                 area.width() * video_rect.width(),
                                                 area.height() * video_rect.height()), image)
                    painter.restore()

                # What the camera sees, where its recording goes (interface.camera_recording).
                if outer._live_camera is not None:
                    outer._live_camera.paint_live(painter, video_rect)

                # The subtitles of the very frame painted, as their styles render them.
                renderer = outer._subtitle_renderer
                if renderer is not None:
                    ratio = widget.devicePixelRatioF() if widget is not None else 1.0
                    renderer.set_size(video_rect.width() * ratio, video_rect.height() * ratio)
                    at = outer._picture_time()
                    # The playhead moving, this frame may not be painted
                    # again: the renderer asks its helper for less, and for
                    # the frame the playhead will be at when it comes.
                    playing = (outer._media_player.playbackRate() or 1.0) if outer.is_playing() else 0.0
                    moving = playing > 0 or outer._scrubber.active()
                    every = cue_kinds.subtitles(session.SUBTITLE.segments)
                    showing = stacking.showing(every, at)
                    painter.setRenderHint(QPainter.SmoothPixmapTransform)
                    # The titles showing, each as its theme draws it, under
                    # the subtitles (modules.cue_kinds).
                    titles = [item for item in cue_kinds.titles(session.SUBTITLE.segments)
                              if item['start'] <= at < item['end']]
                    for area, image in renderer.layers(titles, at, moving=moving, rate=playing):
                        painter.drawImage(QRectF(video_rect.x() + area.x() * video_rect.width(),
                                                 video_rect.y() + area.y() * video_rect.height(),
                                                 area.width() * video_rect.width(),
                                                 area.height() * video_rect.height()), image)
                    hits = []
                    drag, moved = outer._subtitle_drag, outer._subtitle_moved
                    # Those on screen at once, one that would cover another
                    # moved clear of it (modules.stacking).
                    stacked = renderer.shifts(showing, every) if showing else {}
                    for segment, area, image in [(segment, *layer) for segment in showing
                                                 for layer in renderer.layers([segment], at, moving=moving, rate=playing)]:
                        if stacked[id(segment)] is None:
                            continue            # where it goes is not known yet: drawn once it is
                        stack = QPointF(stacked[id(segment)][0] * video_rect.width(),
                                        stacked[id(segment)][1] * video_rect.height())
                        target = QRectF(video_rect.x() + area.x() * video_rect.width(),
                                        video_rect.y() + area.y() * video_rect.height(),
                                        area.width() * video_rect.width(),
                                        area.height() * video_rect.height())
                        # Dragged, it follows the pointer; dropped, it stays
                        # where it was let go until it is drawn there.
                        shift = QPointF(stack)
                        if drag is not None and drag['segment'] is segment:
                            shift = drag['stack'] + drag['delta']
                        elif moved is not None and moved['segment'] is segment and moved['image'] is image \
                                and moved.get('area') in (None, area):
                            # The picture it was dropped with, where it was
                            # then: not drawn at its new place yet. (One
                            # moved by its offset is the same picture
                            # somewhere else, at once.)
                            shift = moved['delta']
                        elif moved is not None and moved['segment'] is segment:
                            outer._subtitle_moved = moved = None
                        target.translate(shift)
                        painter.drawImage(target, image)
                        hits.append({'segment': segment, 'rect': target, 'video': QRectF(video_rect), 'image': image,
                                     'area': QRectF(area), 'shift': QPointF(shift), 'stack': stack})
                        if drag is not None and drag['segment'] is segment:
                            painter.setPen(QPen(QColor('#b8cee0'), 1, Qt.DashLine))
                            painter.setBrush(Qt.NoBrush)
                            painter.drawRect(target)
                    # The selected subtitle moved or sized off the picture's
                    # own place and size: the picture as it is drawn on it,
                    # all around it darkened.
                    outer._subtitle_hits = hits
                    hit = next((hit for hit in hits if hit['segment'] is session.SUBTITLE.selected), None)
                    if hit is not None and not outer.is_playing():
                        outer._paint_picture_frame(painter, renderer, hit, at, item_rect, video_rect)

                title_safe_margin_qrect = video_rect - QMarginsF(
                    (session.CONFIG.get('videoplayer', {}).get('safe_margin_title_x', 10) / 100) * video_rect.width(),
                    (session.CONFIG.get('videoplayer', {}).get('safe_margin_title_y', 10) / 100) * video_rect.height(),
                    (session.CONFIG.get('videoplayer', {}).get('safe_margin_title_x', 10) / 100) * video_rect.width(),
                    (session.CONFIG.get('videoplayer', {}).get('safe_margin_title_y', 10) / 100) * video_rect.height()
                )

                if session.CONFIG.get('videoplayer', {}).get('safe_margin_action_enabled', False):
                    action_safe_margin_qrect = video_rect - QMarginsF(
                        (session.CONFIG.get('videoplayer', {}).get('safe_margin_action_x', 5) / 100) * video_rect.width(),
                        (session.CONFIG.get('videoplayer', {}).get('safe_margin_action_y', 5) / 100) * video_rect.height(),
                        (session.CONFIG.get('videoplayer', {}).get('safe_margin_action_x', 5) / 100) * video_rect.width(),
                        (session.CONFIG.get('videoplayer', {}).get('safe_margin_action_y', 5) / 100) * video_rect.height()
                    )

                    painter.setPen(QPen(QColor(session.CONFIG.get('videoplayer', {}).get('safe_margin_action_color', '#dd67FF4D')), 1, Qt.SolidLine))
                    painter.drawRect(action_safe_margin_qrect)

                    center_x = video_rect.center().x()
                    center_y = video_rect.center().y()

                    painter.drawLine(
                        center_x,
                        action_safe_margin_qrect.y(),
                        center_x,
                        action_safe_margin_qrect.y() + (video_rect.height() * .025)
                    )
                    painter.drawLine(
                        center_x,
                        action_safe_margin_qrect.y() + action_safe_margin_qrect.height(),
                        center_x,
                        action_safe_margin_qrect.y() + action_safe_margin_qrect.height() - (video_rect.height() * .025)
                    )
                    painter.drawLine(
                        action_safe_margin_qrect.x(),
                        center_y,
                        action_safe_margin_qrect.x() + (video_rect.width() * .025),
                        center_y
                    )
                    painter.drawLine(
                        action_safe_margin_qrect.x() + action_safe_margin_qrect.width(),
                        center_y,
                        action_safe_margin_qrect.x() + action_safe_margin_qrect.width() - (video_rect.width() * .025),
                        center_y
                    )

                if session.CONFIG.get('videoplayer', {}).get('safe_margin_title_enabled', False):
                    painter.setPen(QPen(QColor(session.CONFIG.get('videoplayer', {}).get('safe_margin_title_color', '#ddff0000')), 1, Qt.SolidLine))
                    painter.drawRect(title_safe_margin_qrect)

                # The selected video layer's region, on top of everything.
                outer._region_editor.paint(painter, video_rect)
                # The box to track from, or a tracked subtitle's path.
                outer._track_overlay.paint(painter, video_rect)

        widget._live_camera = None      # the controls of a recording with the camera, while they are open
        widget._graphics_video_item = graphicsvideoitem()
        # The subtitles on screen, where they were drawn (for the pointer to
        # take them), and one being dragged to a place of its own or just dropped.
        widget._subtitle_hits = []
        widget._subtitle_drag = None
        widget._subtitle_moved = None
        widget._region_editor = video_layer_region.RegionEditor(widget)
        widget._track_overlay = motion_tracking.TrackOverlay(widget)
        widget._video_layer_patches = video_layer_patches.PatchPainter(widget)
        widget._video_layer_patches.ready.connect(widget._graphics_video_item.update)
        QApplication.instance().aboutToQuit.connect(widget._video_layer_patches.close)
        if widget._engine:
            # The engine waits for a frame's layers: it is told when one
            # comes, and when what they are may have changed.
            widget._video_layer_patches.for_engine()
            widget._video_layer_patches.wake = widget._media_player.poke
            widget._video_layer_patches.ready.connect(widget._media_player.nudge)
            widget._video_layer_patches.came.connect(widget._media_player.nudge)
            widget._video_layer_patches.changed.connect(widget._media_player.changed)
            # Stretches with layers are baked in the background, and played from there.
            widget._video_layer_patches.baker = video_layer_bakes.Baker(
                widget._video_layer_patches.scene, lambda: not widget.is_paused(), widget)
        widget._subtitle_renderer = None
        if subtitle_renderer.available():
            widget._subtitle_renderer = subtitle_renderer.SubtitleRenderer(widget)
            widget._subtitle_renderer.layer_ready.connect(widget._graphics_video_item.update)
            QApplication.instance().aboutToQuit.connect(widget._subtitle_renderer.close)
            # Chromium takes most of a second to start: once the window is
            # up, so even the first subtitle of a project is not late.
            QTimer.singleShot(1000, widget._subtitle_renderer.warm_up)
            renderer = widget._subtitle_renderer

            def render_project():
                # A moment after it opens, once the preview has slid in at
                # its size: every cue the disk lacks, while nothing else waits.
                def start():
                    try:
                        renderer.render_all(session.SUBTITLE.segments)
                    except RuntimeError:        # this preview is gone
                        pass
                QTimer.singleShot(1500, start)
            session._document_loaded_callbacks.append(render_project)
        # Any edit (a merge, a split, a retime, undo) can change the subtitle
        # on screen: draw it again. Qt folds repeated requests into one paint.
        item = widget._graphics_video_item

        def repaint_subtitle():
            widget._prefetched = None       # what is ahead may have changed
            try:
                item.update()
                if widget._engine:
                    widget._media_player.changed()      # a video layer may be what changed
            except RuntimeError:            # this preview is gone
                session._document_change_callbacks.remove(repaint_subtitle)
        session._document_change_callbacks.append(repaint_subtitle)
        widget._graphics_scene.addItem(widget._graphics_video_item)
        widget._media_player.positionChanged.connect(lambda position: widget.position_changed(position))
        widget._media_player.mediaStatusChanged.connect(widget._on_media_status_changed)
        widget._media_player.playbackStateChanged.connect(
            lambda state: widget.playing_changed.emit(state == QMediaPlayer.PlayingState))

        widget._last_video_frame = None
        widget._picture_seen = False
        widget._picture_unavailable_sent = False
        if widget._engine:
            widget._media_player.frameChanged.connect(widget._on_engine_frame)
            widget._media_player.pictureFailed.connect(widget._on_picture_failed)
        else:
            widget._media_player.setVideoOutput(widget._graphics_video_item)
            widget._graphics_video_item.videoSink().videoFrameChanged.connect(widget._on_video_frame)
            widget._frames.ready.connect(widget._graphics_video_item.update)

        widget._fallback_notice = None if widget._engine else widget._make_fallback_notice()
        widget.layout().addWidget(widget._graphics_view, 1)

        # The subtitle on screen can be dragged where it should be.
        viewport = widget._graphics_view.viewport()
        viewport.setMouseTracking(True)
        viewport.installEventFilter(widget)

        QTimer.singleShot(0, widget._force_resize_update)
    
    # -- playing without the video engine ----------------------------------
    def _make_fallback_notice(widget):
        """A line over the picture where the preview is QMediaPlayer's and
        nobody asked for it, shown once the project has a video layer (the
        ones it may miss a frame of): None when it is not. Not a dialog: it
        is in nobody's way, and its button puts it away."""
        why = video_engine.fallback()
        if why is None:
            return None
        logging.getLogger(__name__).warning("The preview plays with Qt's player: %s", why)
        notice = QWidget(widget)
        notice.setObjectName('preview_fallback_notice')
        notice.setAttribute(Qt.WA_StyledBackground)
        notice.setLayout(QHBoxLayout())
        notice.layout().setContentsMargins(12, 6, 6, 6)
        text = QLabel(_('preview.fallback_player'), notice)
        text.setWordWrap(True)
        text.setToolTip(why)
        notice.layout().addWidget(text, 1)
        hide = QPushButton(_('title_bar.close'), notice)
        hide.setCursor(Qt.PointingHandCursor)
        hide.clicked.connect(widget._drop_fallback_notice)
        notice.layout().addWidget(hide, 0, Qt.AlignVCenter)
        notice.hide()
        widget.layout().addWidget(notice)
        return notice

    def _drop_fallback_notice(widget):
        notice, widget._fallback_notice = widget._fallback_notice, None
        if notice is not None:
            notice.hide()
            notice.deleteLater()

    def _look_at_fallback(widget):
        """The notice shown once there is a video layer to miss."""
        notice = widget._fallback_notice
        if notice is not None and notice.isHidden() \
                and cue_kinds.picture_layers(getattr(session.SUBTITLE, 'segments', None) or []):
            notice.show()

    # -- the picture's player, for the rest of the app --------------------
    def is_playing(widget):
        """Whether the picture is playing (between play() and the picture
        starting it is not yet: see `is_paused`)."""
        return widget._media_player.playbackState() == QMediaPlayer.PlayingState

    def picture_position(widget):
        """Where the picture is, in seconds."""
        return widget._media_player.position() / 1000.0

    def set_picture_position(widget, seconds):
        """Send the picture alone to `seconds`: the sound and the playhead
        stay (`seek` moves all three)."""
        widget._media_player.setPosition(int(seconds * 1000))

    def metadata(widget):
        """What the player knows of the file, asked with QMediaMetaData's keys."""
        return widget._media_player.metaData()

    def unload(widget):
        """Let go of the file."""
        from PySide6.QtCore import QUrl
        widget._media_player.setSource(QUrl())
        if widget._engine:
            widget._drop_file_sound()
            widget._last_video_frame = None

    def _tell_canvas(widget):
        """On the video engine: the canvas of a file with sound alone is
        the picture its layers are laid over (None for a video). Said when
        a file is opened and at every paint: a canvas changed is seen then."""
        shown = session.SUBTITLE.canvas if session.SUBTITLE is not None and canvas.is_audio() else None
        widget._media_player.set_canvas(canvas_picture.image(shown) if shown else None)

    # -- the file's own sound, until the sound engine has it (the engine) --
    def _play_file_sound(widget, path):
        """On the video engine, which has no sound of its own: the file's
        sound through the sound engine, read from the file itself
        (modules.video_engine.sound), until the sound engine has it
        extracted (`hand_sound_to_engine`). Opened on a thread."""
        widget._drop_file_sound()
        device = widget._audio_device
        if getattr(device, 'original_track', None) is not None:
            return          # the sound engine has this video's sound (a proxy took the video's place)
        token, rate = widget._file_sound_token, device.samplerate
        length = (session.VIDEO or {}).get('duration') or 0.0

        def work():
            from subtitld.modules.video_engine import sound
            try:
                source = sound.Source(path, rate, length)
            except Exception:           # no sound, or none that can be read
                return
            try:
                widget._file_sound_opened.emit(token, source)
            except RuntimeError:        # this preview is gone
                source.close()

        threading.Thread(target=work, name='video-engine-sound', daemon=True).start()

    def _on_file_sound_opened(widget, token, source):
        device = widget._audio_device
        if token != widget._file_sound_token or getattr(device, 'original_track', None) is not None:
            threading.Thread(target=source.close, daemon=True).start()
            return
        clip = device.load_clip(source)
        track = device.generate_track()
        track.add_clip(clip)
        device.add_track(track)
        widget._file_sound = (track, clip, source)

    def _drop_file_sound(widget):
        """The file's own sound out of the sound engine; one being opened is let go."""
        widget._file_sound_token += 1
        held, widget._file_sound = widget._file_sound, None
        if held is None:
            return
        track, clip, source = held
        device = widget._audio_device
        # A list of its own: the mixer's thread may be going through the old one.
        device.tracks = [other for other in device.tracks if other is not track]

        def close():
            clip.shutdown()
            source.close()

        threading.Thread(target=close, daemon=True).start()

    def _sound_clock(widget):
        """The engine's clock: the position being heard, or None with no
        sound device playing (time is the clock then)."""
        device = widget._audio_device
        if device.stream is None or not device.playing:
            return None
        return device.heard_position

    def _scene_over(widget):
        """What the video layers lay over the picture, as they stand: the
        engine's question (`Player.scene`), asked when they may have
        changed. The engine's own thread asks it for each frame."""
        return widget._video_layer_patches.scene()

    def _layers_over(widget, number, playing, size):
        """What the video layers lay over frame `number` of the picture,
        drawn `size`: the engine's question (`Player.layers`)."""
        return widget._video_layer_patches.plan(number, playing=playing, shown=size)

    def _repeat_start(widget):
        """Where playback is about to go back to: the start of the stretch
        being repeated, in its last second; else None."""
        stretches = session.REPEAT_DURATION_BUFFER
        if not session.CONFIG.get('repeat_activated') or len(stretches) < 2 or session.SUBTITLE is None:
            return None
        start, end = stretches[0]
        return start if 0.0 <= end - (session.SUBTITLE.position or 0.0) < 1.0 else None

    def _made_image(widget):
        """The player's frame ready to draw, or None."""
        if widget._engine:
            frame = widget._last_video_frame
            return frame.image if frame is not None else None
        return widget._frames.image

    def _draw_size(widget, width, height):
        """The picture is drawn `width` × `height` device pixels: the
        player's frames are made that size."""
        if widget._engine:
            widget._media_player.set_size(width, height)
        else:
            widget._frames.resize(width, height)

    def _on_engine_frame(widget, frame):
        widget._last_video_frame = frame
        widget._picture_seen = True
        widget._scrubber.frame_shown(frame)
        widget._graphics_video_item.update()

    def _on_picture_failed(widget):
        """The engine cannot decode the file's picture."""
        if canvas.is_audio() or widget._picture_unavailable_sent:
            return
        widget._picture_unavailable_sent = True
        widget.picture_unavailable_signal.emit()

    def position_changed(widget, position):
        session.SUBTITLE.position = position / 1000.0
        widget._look_at_fallback()
        widget.update_subtitle_layer()
        if canvas.is_audio():
            # No frames come to paint the subtitles of the moment: the canvas is drawn again.
            widget._graphics_video_item.update()
        widget.position_changed_signal.emit()

        # Stop ~1 frame before the end so QMediaPlayer never reaches EndOfMedia
        # — once it does, the QGraphicsVideoItem clears the last frame to black
        # and the picture vanishes. Pausing pre-emptively keeps the final
        # rendered frame on screen.
        if widget.is_playing():
            duration_ms = widget._media_player.duration()
            if duration_ms > 0:
                fps = widget._media_player.metaData().value(QMediaMetaData.VideoFrameRate) or 25
                try:
                    safety_ms = max(40, int(round(2000 / float(fps))))
                except (TypeError, ValueError):
                    safety_ms = 80
                if position >= duration_ms - safety_ms:
                    widget._video_start_timer.stop()
                    widget._media_player.pause()
                    widget._audio_device.pause()
                    window = widget.window()
                    if hasattr(window, 'playercontrols_playpause_button'):
                        from subtitld.interface import playercontrols
                        playercontrols.update_playercontrols_playpause_button(window)

    def _on_media_status_changed(widget, status):
        """Two responsibilities:

        1) Apply any `seek()` that landed before the backing media was
           actually loaded. `QMediaPlayer.setSource()` is async, so a
           seek() that runs in the same tick as `loadfile()` silently
           setPosition's into an empty pipeline. We stash that seek
           and replay it the moment the player reaches LoadedMedia
           (or any of the ready states that follow).
        2) Last-resort safety net if the proactive pause in
           `position_changed` missed (e.g. the player jumped past the
           end without firing position updates). Pause both engines
           and step back so the player isn't stuck at EndOfMedia.
        """
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            if widget._engine:
                # Sound alone: its canvas is the picture from now on.
                widget._tell_canvas()
            pending = getattr(widget, '_pending_seek_seconds', None)
            if pending is not None:
                widget._pending_seek_seconds = None
                widget._hold_frame()
                widget._media_player.setPosition(int(pending * 1000))
                widget._audio_device.seek(pending)
                # The player will fire `positionChanged` asynchronously
                # but the timeline doesn't repaint when paused (the
                # 4Hz follow-timer only runs during playback), so the
                # cursor would sit at 0 until the user interacts. Nudge
                # the timeline + scroll once now so the restored cursor
                # appears in view immediately on project open.
                window = widget.window()
                tl = getattr(window, 'timeline_widget', None)
                if tl is not None:
                    tl.update()
                    try:
                        from subtitld.interface import timeline as _timeline
                        _timeline.update_scrollbar(window, position='middle')
                    except Exception:
                        pass
            return
        if status != QMediaPlayer.EndOfMedia:
            return
        widget._video_start_timer.stop()
        widget._media_player.pause()
        widget._audio_device.pause()
        if not widget._picture_seen and widget._media_player.hasVideo() and not canvas.is_audio():
            # At the end without a frame shown: the picture cannot be decoded
            # here, and stepping back from the end would only leave the cursor
            # there. Back to the start, and say so (the proxy is offered).
            widget._audio_device.seek(0.0)
            session.SUBTITLE.position = 0.0
            widget.update_subtitle_layer()
            widget.position_changed_signal.emit()
            window = widget.window()
            if hasattr(window, 'playercontrols_playpause_button'):
                from subtitld.interface import playercontrols
                playercontrols.update_playercontrols_playpause_button(window)
            if not widget._picture_unavailable_sent:
                widget._picture_unavailable_sent = True
                widget.picture_unavailable_signal.emit()
            return
        duration_ms = widget._media_player.duration()
        if duration_ms > 0:
            fps = widget._media_player.metaData().value(QMediaMetaData.VideoFrameRate) or 25
            try:
                step = max(1, int(round(1000 / float(fps))))
            except (TypeError, ValueError):
                step = 40
            widget._hold_frame()
            widget._media_player.setPosition(max(0, duration_ms - step))
        window = widget.window()
        if hasattr(window, 'playercontrols_playpause_button'):
            from subtitld.interface import playercontrols
            playercontrols.update_playercontrols_playpause_button(window)

    def update_subtitle_layer(widget):
        session.SUBTITLE.current = subtitles.subtitle_under_current_position()
        renderer = widget._subtitle_renderer
        # The subtitles and the titles ahead; not the marks or video layers,
        # which draw no text. Not while the playhead is dragged (the one on
        # screen is rendered as it is drawn), and not again until the
        # playhead is PREFETCH_STEP on, the video starts or stops playing, or
        # the cues, the style or the size change: a prefetch goes through
        # every cue in the next half minute.
        if renderer is not None and not widget._scrubber.active():
            at = session.SUBTITLE.position or 0.0
            # Playing, what cannot be ready by the time it shows is left
            # out; standing, everything ahead is rendered.
            rate = (widget._media_player.playbackRate() or 1.0) if widget.is_playing() else 0.0
            mark = (renderer.size, renderer._style_key, rate)
            last = widget._prefetched
            if last is None or last[1] != mark or not 0.0 <= at - last[0] < PREFETCH_STEP:
                widget._prefetched = (at, mark)
                renderer.prefetch([item for item in session.SUBTITLE.segments
                                   if cue_kinds.draws_text(item)], at, rate=rate)
        widget.update()

    def _picture_time(widget):
        """The media time of the frame on screen, in seconds: the picture
        the subtitle goes with. The playhead's when there is no frame."""
        if widget._scrubber.image is not None:
            return widget._scrubber.time
        frame = widget._last_video_frame
        if frame is not None and frame.isValid() and frame.startTime() >= 0:
            return frame.startTime() / 1_000_000
        return (session.SUBTITLE.position or 0.0)

    def resizeEvent(widget, event):
        widget._graphics_view.setSceneRect(QRect(0, 0, event.size().width(), event.size().height()))
        widget._graphics_video_item.setSize(event.size())
        widget._graphics_view.fitInView(widget._graphics_view.sceneRect(), Qt.KeepAspectRatio)
        event.accept()

    def showEvent(widget, event):
        # When the player transitions hidden → visible (e.g. on a
        # project load where the preview panel was kept hidden until
        # the slide-in animation positioned it), Qt schedules a layout
        # pass that resizes the player to its real laid-out size. The
        # `resizeEvent` above then re-fits the scene. BUT — that
        # scheduling sequence is async, and the player's size in
        # *this* showEvent is still whatever it was before being
        # hidden (often tiny if the parent was hidden through
        # multiple resize cycles). Defer `_force_resize_update` to
        # the next event-loop tick so it reads the post-layout size
        # rather than the stale showEvent-time size.
        super().showEvent(event)
        QTimer.singleShot(0, widget._force_resize_update)

    def loadfile(widget, filepath):
        if os.path.isfile(filepath):
            from PySide6.QtCore import QUrl
            widget._picture_seen = False
            widget._picture_unavailable_sent = False
            if widget._engine:
                # The frame of the file before is not this one's.
                widget._last_video_frame = None
                widget._play_file_sound(str(filepath))
            widget._media_player.setSource(QUrl.fromLocalFile(str(filepath)))
            widget._scrubber.set_media(filepath, kind=(session.VIDEO or {}).get('kind'))
            if widget._frames is not None:
                widget._frames.forget()
            if widget._subtitle_renderer is not None:
                widget._subtitle_renderer.warm_up()
            # widget._audio_device.load(filepath)
            widget.play()
            widget.pause()
            
    def _frame_rate(widget):
        """The video's frames a second; an audio file's canvas's."""
        fps = widget._media_player.metaData().value(QMediaMetaData.VideoFrameRate)
        if canvas.is_audio() or not fps:
            fps = session.VIDEO.get('framerate') or 25
        return float(fps)

    def frameStep(widget, frames=1):
        """One frame on (or `frames`, negative to go back), snapped to the
        frame grid so steps never drift, sound and timeline moving along."""
        target = frame_step_position(session.SUBTITLE.position or 0, widget._frame_rate(), frames)
        duration = widget._media_player.duration()
        if duration > 0:
            target = min(target, duration / 1000)
        widget.seek(target)

    def frameBackStep(widget):
        widget.frameStep(-1)

    def seek(widget, pos=0.0, method='absolute+exact', keep_repeat=False):
        """Function to seek at some position. If the backing media
        isn't ready yet (setSource is async), the seek is queued and
        replayed by `_on_media_status_changed` once the player reaches
        LoadedMedia. Without this, a seek issued right after
        `loadfile()` — most importantly the last-position restore at
        project open — silently no-ops because setPosition runs into
        an empty pipeline.

        We also update `session.SUBTITLE.position` here regardless
        of media readiness. The timeline cursor draws from that field;
        without an immediate write, the queued-seek case would leave
        the cursor at 0 until the player's positionChanged signal
        finally lands, well after the user can see the screen.

        A seek takes the playhead out of the stretch being repeated: the
        repeat starts again from where it lands. Only the repeat's own
        seeks back (`keep_repeat`) leave it be."""
        pos_f = float(pos)
        session.SUBTITLE.position = pos_f
        if not keep_repeat:
            session.REPEAT_DURATION_BUFFER = []
        status = widget._media_player.mediaStatus()
        if status not in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia,
                          QMediaPlayer.BufferingMedia, QMediaPlayer.EndOfMedia):
            widget._pending_seek_seconds = pos_f
            return
        # Seeks one after another while paused are a dragged playhead's: the
        # scrubber shows them and sends the player where the hand rests.
        if widget.is_paused() and widget._media_player.hasVideo() and not canvas.is_audio():
            if widget._scrubber.seek(pos_f):
                session.SUBTITLE.current = subtitles.subtitle_under_current_position()
                widget._graphics_video_item.update()
                widget.position_changed_signal.emit()
                return
        else:
            widget._scrubber.drop()
        widget._hold_frame()
        widget._media_player.setPosition(int(pos_f*1000))
        widget._audio_device.seek(pos_f)
        
    def stop(widget):
        """Function to stop playback (fake stop, it is pause + position 0)"""
        widget._video_start_timer.stop()
        widget._media_player.pause()
        widget._audio_device.stop()
        widget.seek(0)

    def pause(widget):
        """Function to pause playback (fake pause, it just changes actual playback status)"""
        widget._video_start_timer.stop()
        widget._media_player.pause()
        widget._audio_device.pause()

    def play(widget):
        """Play: the sound first, the picture once the sound comes out of
        the device, so they start together rather than the picture leading."""
        widget._scrubber.settle()
        widget._audio_device.play(session.SUBTITLE.position or 0)
        widget._picture_at = None
        widget._picture_polls = 0
        widget._start_picture()

    def _start_picture(widget):
        """Start the picture at the moment the sound starts being heard. The
        device says when in its first callbacks, which may come a little
        after play(): wait for them (10 ms at a time, up to 300 ms), then
        for that moment. A host API that never says: the stream's latency.
        No sound device: at once."""
        engine = widget._audio_device
        if not engine.playing:
            widget._media_player.play()
            return
        if widget._picture_at is None:
            if not engine.has_device_times() and widget._picture_polls < 30:
                widget._picture_polls += 1
                widget._video_start_timer.start(10)
                return
            widget._picture_at = time.perf_counter() + engine.seconds_until_heard()
        remaining_ms = (widget._picture_at - time.perf_counter()) * 1000.0
        if remaining_ms >= 2.0:
            widget._video_start_timer.start(int(remaining_ms))
            return
        widget._media_player.play()

    def mute(widget):
        """Function to mute"""
        None

    def is_paused(widget):
        # Between play() and the picture starting, it is already playing.
        return (widget._media_player.playbackState() == QMediaPlayer.PausedState
                and not widget._video_start_timer.isActive())

    def volume(widget, vol: int):
        """Function to change volume"""
        None
    
    def set_position(widget, pos, keep_repeat=False):
        widget.seek(pos, keep_repeat=keep_repeat)

    def get_position(widget):
        return widget._media_player.position()

    def hand_sound_to_engine(widget):
        """The sound engine has the video's own sound now: the player stops
        playing it. Without its audio output Qt builds the player's pipeline
        anew, and a new demuxer at 0 does not seek: it reads on from where
        the old one stopped, mid-way between keyframes. The decoder fails on
        those packets and shows the next keyframe instead of the frame under
        the playhead. Paused, seek to where the player is. Playing, the new
        demuxer starts from where the picture is, past 0, and seeks itself.

        On the video engine the sound engine played the file's own sound
        itself (`_play_file_sound`): that is let go."""
        if widget._engine:
            widget._drop_file_sound()
            return
        output = widget._audio_output
        if output is None:
            return
        widget._audio_output = None
        # Deleted by the event loop, not dropped with setAudioOutput(None).
        # The output is a Python object, so the player's audio thread takes
        # the GIL as it lets go of it, and does so holding a lock that
        # setAudioOutput waits on: called from Python, with the GIL held,
        # the two waited on each other for ever (opening a recent project,
        # whose sound is in the cache, now and then hung there). The event
        # loop runs the output's destructor without the GIL; the destructor
        # takes the output off the player, which says so in
        # audioOutputChanged (`_sound_handed_over`, which seeks at once, as
        # this did right after setAudioOutput: a tick later, the new
        # demuxer had already shown the next keyframe).
        output.deleteLater()

    def _sound_handed_over(widget):
        player = widget._media_player
        if player.audioOutput() is not None:
            return
        if (player.playbackState() == QMediaPlayer.PausedState
                and player.mediaStatus() in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia,
                                             QMediaPlayer.BufferingMedia)):
            widget._hold_frame()
            player.setPosition(player.position())

    def update_speed(self):
        """Function to change playback speed"""
        self._media_player.setPlaybackRate(session.CONFIG['playback_speed'])
        self._audio_device.set_speed(session.CONFIG['playback_speed'])
        # self._audio_device.change_speed(session.CONFIG['playback_speed'])

    def _force_resize_update(widget):
        size = widget.size()
        widget._graphics_view.setSceneRect(QRect(0, 0, size.width(), size.height()))
        widget._graphics_video_item.setSize(size)
        widget._graphics_view.fitInView(widget._graphics_view.sceneRect(), Qt.KeepAspectRatio)
        # NOTE: do NOT call widget.updateGeometry() here. This used to be
        # connected to the panel's slide-in animation on every
        # valueChanged tick — each updateGeometry() invalidates the
        # parent layout, which re-runs the layout pass and resets the
        # animated panel's `pos` back to its laid-out final position.
        # The result was the panel appearing instantly at its final
        # spot with no visible slide.

    def start_face_selection(widget, speaker_name):
        """Enter face-selection mode. User drags a 1:1 square on the video;
        on mouse release, the selected region becomes the speaker image.
        Right-click or Esc cancels."""
        widget._face_selection_speaker = speaker_name
        widget._face_selection_origin = None
        if getattr(widget, '_face_rubber_band', None) is None:
            widget._face_rubber_band = QRubberBand(QRubberBand.Rectangle, widget._graphics_view.viewport())
        viewport = widget._graphics_view.viewport()
        widget._face_selection_prev_focus_policy = viewport.focusPolicy()
        viewport.setFocusPolicy(Qt.StrongFocus)
        viewport.setFocus(Qt.OtherFocusReason)
        viewport.setCursor(Qt.CrossCursor)

    def _end_face_selection(widget):
        viewport = widget._graphics_view.viewport()
        viewport.unsetCursor()
        prev_policy = getattr(widget, '_face_selection_prev_focus_policy', None)
        if prev_policy is not None:
            viewport.setFocusPolicy(prev_policy)
            widget._face_selection_prev_focus_policy = None
        if getattr(widget, '_face_rubber_band', None) is not None:
            widget._face_rubber_band.hide()
        widget._face_selection_speaker = None
        widget._face_selection_origin = None

    def _on_video_frame(widget, frame):
        if frame.isValid():
            widget._last_video_frame = frame
            widget._picture_seen = True
            widget._scrubber.frame_shown(frame)
            widget._frames.submit(frame)

    def _hold_frame(widget):
        """The player is about to be sent somewhere: the frame on screen is
        brought into memory first. After a seek the decoder's hardware
        context is made again, and a frame still on the GPU then may not be
        had any more (video_frames.fetch)."""
        video_frames.fetch(widget._last_video_frame)

    def _qt_may_draw(widget):
        """Whether the frame in the player's sink can be handed to Qt to
        draw: not one whose planes cannot be had, which Qt crashes on
        (video_frames.fetch). No frame there is Qt's to draw as nothing."""
        frame = widget._graphics_video_item.videoSink().videoFrame()
        return not frame.isValid() or video_frames.fetch(frame)

    def current_frame(widget):
        """The video's frame on screen, as a QImage, or None (no video, none
        decoded yet, or one that could not be brought from the GPU)."""
        frame = widget._last_video_frame
        if frame is None or not frame.isValid():
            return None
        if widget._engine:
            # The engine's frames are the size they are drawn, the video
            # layers on them: the video's own, at its own size, is asked for.
            image = widget._media_player.still()
            if image is not None and not image.isNull():
                return image
        return video_frames.image(frame)

    def thumbnail_png(widget):
        """The picture a .usfx carries, as PNG bytes: a card with the video's
        frame where the project is, its subtitle, and the timeline there
        (see project_thumbnail). None for a project with neither a video
        nor subtitles."""
        from subtitld.interface import project_thumbnail
        frame = widget._last_video_frame
        image = video_frames.image(frame) if frame is not None and frame.isValid() else None
        if canvas.is_audio() and session.SUBTITLE.canvas:
            image = canvas_picture.image(session.SUBTITLE.canvas)
        segments = cue_kinds.subtitles(session.SUBTITLE.segments)
        if (image is None or image.isNull()) and not segments:
            return None
        manager = getattr(getattr(widget.window(), 'timeline_widget', None), 'waveform_manager', None)
        card = project_thumbnail.render(
            image, segments, (session.SUBTITLE.position or 0.0), speakers=session.SPEAKERS,
            duration=session.VIDEO.get('duration'), samples=getattr(manager, 'samples', None))
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        card.save(buffer, 'PNG')
        buffer.close()
        return bytes(data)

    def _video_rect_in_viewport(widget):
        frame = widget._last_video_frame
        if frame is None or not frame.isValid():
            return None
        size = frame.size()
        fw, fh = size.width(), size.height()
        if fw <= 0 or fh <= 0:
            return None
        vp = widget._graphics_view.viewport()
        vw, vh = vp.width(), vp.height()
        scale = min(vw / fw, vh / fh)
        video_w = fw * scale
        video_h = fh * scale
        video_x = (vw - video_w) / 2.0
        video_y = (vh - video_h) / 2.0
        return QRectF(video_x, video_y, video_w, video_h)

    @staticmethod
    def _clamp_point(pt, rect):
        return QPoint(
            int(max(rect.left(), min(rect.right(), pt.x()))),
            int(max(rect.top(), min(rect.bottom(), pt.y()))),
        )

    def _square_rect(widget, origin, current):
        video_rect = widget._video_rect_in_viewport()
        if video_rect is not None:
            origin = widget._clamp_point(origin, video_rect)
            current = widget._clamp_point(current, video_rect)
        dx = current.x() - origin.x()
        dy = current.y() - origin.y()
        sx = -1 if dx < 0 else 1
        sy = -1 if dy < 0 else 1
        size = max(abs(dx), abs(dy))
        if video_rect is not None:
            max_x = video_rect.right() - origin.x() if sx > 0 else origin.x() - video_rect.left()
            max_y = video_rect.bottom() - origin.y() if sy > 0 else origin.y() - video_rect.top()
            size = int(min(size, max_x, max_y))
        size = max(0, size)
        end = QPoint(origin.x() + sx * size, origin.y() + sy * size)
        top_left = QPoint(min(origin.x(), end.x()), min(origin.y(), end.y()))
        return QRect(top_left, QSize(size, size))

    def eventFilter(widget, obj, event):
        if obj is not widget._graphics_view.viewport():
            return super().eventFilter(obj, event)
        if not getattr(widget, '_face_selection_speaker', None):
            return widget._track_overlay.event(obj, event) or widget._region_editor.event(obj, event) \
                or widget._subtitle_drag_event(obj, event) or super().eventFilter(obj, event)

        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.RightButton:
            widget._end_face_selection()
            return True
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            widget._face_selection_origin = event.pos()
            widget._face_rubber_band.setGeometry(QRect(event.pos(), QSize()))
            widget._face_rubber_band.show()
            return True
        if etype == QEvent.MouseMove and widget._face_selection_origin is not None:
            widget._face_rubber_band.setGeometry(widget._square_rect(widget._face_selection_origin, event.pos()))
            return True
        if etype == QEvent.MouseButtonRelease and widget._face_selection_origin is not None:
            rect = widget._square_rect(widget._face_selection_origin, event.pos())
            widget._apply_face_selection(rect)
            widget._end_face_selection()
            return True
        if etype == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            widget._end_face_selection()
            return True
        return super().eventFilter(obj, event)

    def _paint_picture_frame(widget, painter, renderer, hit, at, item_rect, video_rect):
        """The picture the subtitle in `hit` is drawn on, where its offset,
        scale and turn (modules.appearance) carry it: outlined, and all
        outside it darkened, so a subtitle not where or as big as its style
        puts it reads as such. Nothing when it is neither moved nor sized."""
        if video_rect.width() <= 0 or video_rect.height() <= 0:
            return
        segment = renderer._at_moment(hit['segment'], at)
        middle = renderer.middle(hit['segment'])
        if middle is None:
            # Read from disk: the middle of what it draws, which a subtitle
            # half off the picture has clipped.
            rect = hit['rect']
            middle = ((rect.center().x() - video_rect.x()) / video_rect.width(),
                      (rect.center().y() - video_rect.y()) / video_rect.height())
        else:
            # Dragged, the picture goes with it.
            shift = hit.get('shift') or QPointF()
            middle = (middle[0] + shift.x() / video_rect.width(), middle[1] + shift.y() / video_rect.height())
        corners = appearance.picture_frame(segment, middle, video_rect.width() / video_rect.height())
        if corners is None:
            return
        frame = QPolygonF([QPointF(video_rect.x() + x * video_rect.width(), video_rect.y() + y * video_rect.height())
                           for x, y in corners])
        outside = QPainterPath()
        outside.setFillRule(Qt.OddEvenFill)
        outside.addRect(QRectF(item_rect).united(video_rect))
        outside.addPolygon(frame)
        outside.closeSubpath()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 150))
        painter.drawPath(outside)
        painter.setPen(QPen(QColor('#b8cee0'), 1, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawPolygon(frame)
        painter.restore()

    # --- placing the subtitle by dragging it ---------------------------------
    def _point_on_item(widget, pos):
        return widget._graphics_video_item.mapFromScene(widget._graphics_view.mapToScene(pos))

    def _draggable(widget, point):
        """The subtitle under `point` (item coordinates) that can be moved
        there: shown, paused, and not being typed in by someone else. Of two
        there, the selected one, else the one drawn on top."""
        if widget.is_playing():
            return None
        under = [hit for hit in widget._subtitle_hits if hit['rect'].contains(point)]
        hit = next((hit for hit in under if hit['segment'] is session.SUBTITLE.selected), under[-1] if under else None)
        if hit is None or hit['segment'] not in (session.SUBTITLE.segments):
            return None
        from subtitld.modules import collab_service
        if collab_service.locked_by(hit['segment'].get('id')):
            return None
        return hit

    def _subtitle_drag_event(widget, viewport, event):
        """Moves the subtitle on screen with the pointer: its x and y
        (modules.appearance), its margins left as they are; a title, which
        has none, by its margins from the edge it is aligned to. One undo
        step per drag. Shift keeps it to one axis; a right click lets it go
        where it was."""
        etype = event.type()
        drag = widget._subtitle_drag
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            point = widget._point_on_item(event.position().toPoint())
            hit = widget._draggable(point)
            if hit is None:
                return False
            widget._subtitle_drag = {'segment': hit['segment'], 'origin': point, 'delta': QPointF(),
                                     'video': hit['video'], 'image': hit['image'], 'area': hit.get('area'),
                                     'stack': hit['stack']}
            viewport.setCursor(Qt.ClosedHandCursor)
            return True
        if etype == QEvent.MouseButtonPress and event.button() == Qt.RightButton and drag is not None:
            widget._subtitle_drag = None
            viewport.unsetCursor()
            widget._graphics_video_item.update()
            return True
        if etype == QEvent.MouseMove:
            point = widget._point_on_item(event.position().toPoint())
            if drag is None:
                if widget._draggable(point) is not None:
                    viewport.setCursor(Qt.OpenHandCursor)
                else:
                    viewport.unsetCursor()
                return False
            delta = point - drag['origin']
            if event.modifiers() & Qt.ShiftModifier:
                delta = QPointF(delta.x(), 0) if abs(delta.x()) >= abs(delta.y()) else QPointF(0, delta.y())
            drag['delta'] = delta
            widget._graphics_video_item.update()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and drag is not None:
            widget._subtitle_drag = None
            viewport.setCursor(Qt.OpenHandCursor)
            delta, video = drag['delta'], drag['video']
            segment = drag['segment']
            if abs(delta.x()) + abs(delta.y()) < 3 or video.width() <= 0 or video.height() <= 0 \
                    or segment not in (session.SUBTITLE.segments):
                widget._graphics_video_item.update()
                return True
            # Placed from where it was seen: placed, it is no longer moved
            # clear of the others (modules.stacking).
            delta = delta + drag['stack']
            player = session.CONFIG.get('videoplayer', {})
            safe = (player.get('safe_margin_title_x', 10) / 100, player.get('safe_margin_title_y', 10) / 100)
            # From where it stands at the playhead: what moves is keyed
            # there or moved all along (modules.recording), what does not
            # gets its place.
            from subtitld.interface import keyframe_widgets
            from subtitld.modules import keyframes
            into = keyframes.time_in(segment, keyframe_widgets.playhead(), keyframe_widgets.frame_rate())
            widget._subtitle_moved = {'segment': segment, 'image': drag['image'], 'area': drag.get('area'),
                                      'delta': delta}
            # Should it never be drawn at its new place, it goes back to being drawn as it is.
            QTimer.singleShot(2000, widget._settle_moved)
            history.history_append()
            # What moves, by keys or a guide, moves as Record says (modules.recording).
            from subtitld.modules import recording
            if cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE:
                x, y = appearance.offset(keyframes.resolved(segment, into) if keyframes.animates(segment) else segment)
                if delta.x():
                    x = round(x + delta.x() / video.width() * 100, 2)
                if delta.y():
                    y = round(y + delta.y() / video.height() * 100, 2)
                recording.set_offset(segment, x, y, into, safe)
            else:
                place = subtitle_position.dragged(subtitle_position.at(segment, into), markup.alignment(text_of(segment)),
                                                  delta.x() / video.width(), delta.y() / video.height(), safe)
                recording.set_margins(segment, place, into, safe)
            session.set_unsaved(True)
            return True
        return False

    def _settle_moved(widget):
        if widget._subtitle_moved is not None:
            widget._subtitle_moved = None
            widget._graphics_video_item.update()

    def _apply_face_selection(widget, rect):
        frame = widget._last_video_frame
        if frame is None or not frame.isValid():
            return
        video_rect = widget._video_rect_in_viewport()
        if video_rect is None:
            return

        clipped = rect.intersected(video_rect.toRect())
        if clipped.width() < 4 or clipped.height() < 4:
            return

        frame_image = widget.current_frame()
        if frame_image is None:
            return
        fw, fh = frame_image.width(), frame_image.height()
        scale_x = fw / video_rect.width()
        scale_y = fh / video_rect.height()
        fx = int(round((clipped.x() - video_rect.x()) * scale_x))
        fy = int(round((clipped.y() - video_rect.y()) * scale_y))
        fw_sel = int(round(clipped.width() * scale_x))
        fh_sel = int(round(clipped.height() * scale_y))
        fx = max(0, min(fx, fw - 1))
        fy = max(0, min(fy, fh - 1))
        fw_sel = max(1, min(fw_sel, fw - fx))
        fh_sel = max(1, min(fh_sel, fh - fy))

        cropped = frame_image.copy(QRect(fx, fy, fw_sel, fh_sel))
        if cropped.isNull():
            return

        # Downscale to a sane upper bound. Display code always shows the
        # speaker thumbnail at 36×36 (subtitle-list rows, speakers panel,
        # selector). Keeping the full-resolution crop in memory wastes
        # RAM — a 1080×1080 RGBA crop is ~4.7 MB; 256×256 is ~260 KB.
        # 256 px leaves headroom for high-DPI scaling without ballooning
        # the project's footprint. We keep aspect ratio in case the user
        # cropped a non-square region.
        SPEAKER_IMAGE_MAX_DIM = 256
        if max(cropped.width(), cropped.height()) > SPEAKER_IMAGE_MAX_DIM:
            cropped = cropped.scaled(
                SPEAKER_IMAGE_MAX_DIM, SPEAKER_IMAGE_MAX_DIM,
                Qt.KeepAspectRatio, Qt.SmoothTransformation,
            )

        speaker_name = widget._face_selection_speaker
        from subtitld.modules import session as _session
        _session.SPEAKERS.setdefault(speaker_name, {})['image'] = cropped
        _session.set_unsaved()
        window = widget.window()
        from subtitld.interface import left_panel_speakers
        left_panel_speakers.update_speakers_list(window)
        widget.update()


def load(self):
    self.preview_panel_container = QWidget()
    self.preview_panel_container.setLayout(QVBoxLayout())
    self.preview_panel_container.layout().setContentsMargins(0, 0, 0, 0)
    self.preview_panel = QWidget(self.preview_panel_container)
    self.preview_panel.setLayout(QVBoxLayout())
    self.preview_panel.setObjectName('preview_panel')
    self.preview_panel.layout().setContentsMargins(0, self.titleBar.height() - 1, 0, 0)
    self.preview_panel.opacity = QGraphicsOpacityEffect()
    self.preview_panel.opacity.setOpacity(0)
    self.preview_panel.setGraphicsEffect(self.preview_panel.opacity)
    self.preview_panel.animation = QPropertyAnimation(self.preview_panel, b'pos')
    self.preview_panel.animation.setEasingCurve(QEasingCurve.OutCubic)

    self.preview_panel_player = PlayerWidget()
    self.preview_panel_player.setObjectName('preview_panel_player')
    # What a saved .usfx carries as its thumbnail.
    from subtitld.modules import file_io
    file_io.thumbnail_provider = self.preview_panel_player.thumbnail_png
    # The frame sent to subtitld.cc with a subtitle published from here.
    from subtitld.modules import subtitldcc_service
    subtitldcc_service.frame_provider = self.preview_panel_player.current_frame
    self.preview_panel.layout().addWidget(self.preview_panel_player)

    self.preview_panel_container.layout().addWidget(self.preview_panel)

    self.main_horizontal_splitter.addWidget(self.preview_panel_container)
    
        
def show(self):
    # Opacity = 1 immediately. See bottom_panel.show().
    self.preview_panel.opacity.setOpacity(1.0)
    utils.animate_element(self.preview_panel.animation, duration=1000, effect='slide_from_right')
    # Re-fit the QGraphicsVideoItem AFTER the slide-in finishes —
    # NOT on every tick. The panel's size doesn't change during the
    # slide (only `pos` is animated), so re-fitting per tick is
    # wasteful, AND `_force_resize_update`'s `updateGeometry()`
    # invalidates the parent layout, which re-positions the panel
    # back to its laid-out final spot and overrides the animation.
    # One call at the end is enough — by then the panel is at its
    # final size and the layout is stable.
    anim = self.preview_panel.animation
    def _on_finish():
        try:
            anim.finished.disconnect(_on_finish)
        except (TypeError, RuntimeError):
            pass
        self.preview_panel_player._force_resize_update()
    anim.finished.connect(_on_finish)


def hide(self):
    utils.animate_element(self.preview_panel.animation, duration=200, effect='slide_to_right')


def translate(self):
    self.preview_panel_player._track_overlay.bar.retranslate()
