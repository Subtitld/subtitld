from PySide6.QtWidgets import QApplication, QSplitter
from PySide6.QtCore import Qt, QTimer

from subtitld.modules import file_io
from subtitld.modules import session

from subtitld.interface import left_panel
from subtitld.interface import preview_panel
from subtitld.interface import bottom_panel
from subtitld.interface import top_bar
from subtitld.interface.translation import _


# NOTE: there used to be a thin progress strip pinned to the bottom edge
# of the main window while the USFX Phase 2 extractor was streaming dubs
# / waveform / FLAC stems to disk. It's gone now — the per-dub
# `usfx_member_ready` signal already makes individual clips pop into the
# timeline as their bytes land, which is more legible than a generic
# progress bar (the user sees the specific things they're waiting on
# instead of an abstract percent). The Save-button gate still uses the
# `usfx_background_load_started` / `usfx_background_load_finished` signal
# pair — that one matters because saving mid-stream would re-zip dubs
# whose source bytes aren't on disk yet.


def load(self):
    self.main_horizontal_splitter = QSplitter(Qt.Horizontal)
    self.main_horizontal_splitter.setHandleWidth(0)
    self.main_horizontal_splitter.splitterMoved.connect(lambda pos, index: main_horizontal_splitter_changed(self, pos, index))

    left_panel.load(self)
    
    preview_panel.load(self)
    # A video whose picture cannot be decoded here: offer the proxy (outside
    # the player's own signal, since it asks with a dialog).
    from subtitld.interface import left_panel_videoproperties
    self.preview_panel_player.picture_unavailable_signal.connect(
        lambda: QTimer.singleShot(0, lambda: left_panel_videoproperties.offer_proxy(self)))
    # A video layer's region drawn on the picture: its panel, list and lane follow.
    from subtitld.interface import left_panel_subtitleslist
    self.preview_panel_player.video_layer_region_changed.connect(
        lambda: left_panel_subtitleslist.video_layer_changed(self, panel=True))
    # A video layer's render being made, made or stopped: its lane follows, and
    # the preview reads a render made again.
    from subtitld.modules import video_layer_render
    video_layer_render.hub.changed.connect(
        lambda cue_id: getattr(self, 'timeline_widget', None) is not None and self.timeline_widget.update())
    video_layer_render.hub.made.connect(self.preview_panel_player._video_layer_patches.forget)
    video_layer_render.hub.partly.connect(self.preview_panel_player._video_layer_patches.more)
    video_layer_render.hub.dropped.connect(self.preview_panel_player._video_layer_patches.forget)
    QApplication.instance().aboutToQuit.connect(video_layer_render.cancel_all)
    # The preview's renders are made by themselves (modules.video_layer_render.Automatic).
    video_layer_render.automatic.start()
    
    self.main_horizontal_splitter.setSizes(session.CONFIG['interface_splitters'].get('main_horizontal', [25, 75]))

    self.main_vertical_splitter = QSplitter(Qt.Vertical)
    self.main_vertical_splitter.setObjectName('main_vertical_splitter')
    self.main_vertical_splitter.splitterMoved.connect(lambda pos, index: main_vertical_splitter_changed(self, pos, index))
    # Hide the native splitter handle — playercontrols renders its own
    # custom drag button at its top-right that drives the splitter sizes.
    self.main_vertical_splitter.setHandleWidth(0)

    self.main_vertical_splitter.addWidget(self.main_horizontal_splitter)
    
    bottom_panel.load(self)
    
    self.central_widget.layout().addWidget(self.main_vertical_splitter)

    self.main_vertical_splitter.setSizes(session.CONFIG['interface_splitters'].get('main_vertical', [70, 30]))

    if session.CONFIG.get('autosave', {}).get('backup_enabled', True):
        self.autosave_backup_timer.start()
        # The regular timer interval defaults to 5 min — too long for a fresh
        # project the user just started editing. Fire an early dirty-check
        # 30s after the production screen loads so the first backup lands
        # quickly (autosave_backup_timer_timeout itself bails when nothing
        # is dirty, so this is a no-op for read-only browsing).
        QTimer.singleShot(30000, lambda: file_io.autosave_backup_timer_timeout())

    if session.CONFIG.get('autosave', {}).get('original_enabled', True) and (session.SUBTITLE.filepath or '').lower().endswith('.usfx'):
        self.autosave_original_timer.start()


def main_horizontal_splitter_changed(self, pos, index):
    session.CONFIG['interface_splitters']['main_horizontal'] = self.main_horizontal_splitter.sizes()


def main_vertical_splitter_changed(self, pos, index):
    session.CONFIG['interface_splitters']['main_vertical'] = self.main_vertical_splitter.sizes()


def show(self):
    # Suppress painting on all animated panels via setUpdatesEnabled(False)
    # before `setCurrentWidget` makes the production splitter visible.
    # The previous setVisible(False) approach didn't fully work: when the
    # animation's first valueChanged tick fired and called setVisible(True),
    # the resulting layout pass overrode the widget's pos to its laid-out
    # final spot — then Qt painted at FINAL before the animation's next
    # tick could move it back to start_pos, producing the one-frame "all
    # panels in place" flash the user kept reporting.
    #
    # setUpdatesEnabled(False) is the right tool: the widget still
    # participates in the layout (so size/geometry settles correctly while
    # the animation is starting), but Qt suppresses paint events entirely.
    # `animate_element` turns updates back on at each slide's first tick,
    # once the animation has moved the panel off its laid-out final
    # position: a fixed delay was too short whenever the main thread was
    # still busy with the open.
    panels = [w for w in (
        getattr(self, 'bottom_panel', None),
        getattr(self, 'preview_panel', None),
        getattr(self, 'left_panel', None),
    ) if w is not None]
    for w in panels:
        w.setUpdatesEnabled(False)
    self.central_widget.layout().setCurrentWidget(self.main_vertical_splitter)
    # Defer the per-panel show() calls to the next event-loop tick so
    # the layout pass triggered by setCurrentWidget has run by then.
    # Each per-panel show() calls `animate_element`, which reads
    # `widget.pos()` (for the animation's end-value) and the parent's
    # geometry (for the slide's off-screen start). Running them
    # synchronously here captures pre-layout values — the preview's
    # endValue ends up at (0, 0) and the slide is barely visible. By
    # the time the singleShot(0) fires, the splitter has sized its
    # children to their real allocations.
    def _start_animations():
        left_panel.show(self)
        preview_panel.show(self)
        bottom_panel.show(self)
    QTimer.singleShot(0, _start_animations)
    

def hide(self):
    left_panel.hide(self)
    preview_panel.hide(self)
    bottom_panel.hide(self)


def translate(self):
    top_bar.translate(self)
    left_panel.translate(self)
    preview_panel.translate(self)
    bottom_panel.translate(self)
    