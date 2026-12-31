import os
import json

from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget, QLabel, QHBoxLayout, QPushButton, QSizePolicy, QStackedWidget, QFileDialog
from PySide6.QtCore import Qt, QTimer, Signal

from subtitld.interface import left_panel
from subtitld.interface import translation
from subtitld.interface.translation import _
from subtitld.interface import utils
from subtitld.interface import spelling_highlighter
from subtitld.modules import clone_ref
from subtitld.modules import cue_ids
from subtitld.modules import cue_kinds
from subtitld.modules import history
from subtitld.modules import screen_titles
from subtitld.modules import closed_captions
from subtitld.modules import session
from subtitld.modules import file_io
from subtitld.modules import utils as modules_utils
from subtitld.modules.segment import text_of, timed_by_words
from subtitld.modules import addons
from subtitld.modules.addons.provider import TASK_ASR_TRANSCRIBE
from subtitld.modules.session import LIST_OF_SUPPORTED_IMPORT_EXTENSIONS
from subtitld.modules.signals import SIGNALS as _SESSION_SIGNALS
from subtitld.interface.scope_selector import ScopeFooter, SlantProgressBar


# Inset of the per-engine options panel (engine name + inline config fields)
# shown under the TRANSCRIPTION ENGINE combobox. It matches the text padding
# inside the comboboxes above, so the engine's fields line up with their
# labels rather than with the panel's edge.
_OPTIONS_PANEL_PADDING = 10

_list_of_supported_import_extensions = []
for _exttype in LIST_OF_SUPPORTED_IMPORT_EXTENSIONS:
    for _ext in LIST_OF_SUPPORTED_IMPORT_EXTENSIONS[_exttype]['extensions']:
        _list_of_supported_import_extensions.append(_ext)


def _audio_source_for_transcription():
    """Best available audio path for transcription.

    Prefers the separated vocals (cleanest input) → falls back to the cached
    full-original FLAC → falls back to the raw video file. Useful when the
    separation thread hasn't finished yet."""
    separation = session.VIDEO.get('music_voice_separation') or {}
    vocals = separation.get('vocals')
    if vocals and os.path.isfile(vocals):
        return vocals

    video_path = session.VIDEO.get('filepath')
    if video_path:
        key = modules_utils.get_cache_key(video_path)
        if key:
            original_flac = os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION, key + '_original.flac')
            if os.path.isfile(original_flac):
                return original_flac
        if os.path.isfile(video_path):
            return video_path

    return None

# Vosk used to be a built-in ASR provider here. It's now distributed as an
# external add-on (see https://github.com/Subtitld/addon-vosk) so the
# Subtitld binary stays lean — neither the `vosk` Python wheel nor the
# `~50 MB` to `~1.6 GB` model zips ship inside the app.
#
# A paid cloud ASR vendor used to be wired in here too, first as a direct
# REST panel and later as a cloud-routed builtin. Both were removed so a
# stock Subtitld ships no third-party service integration and fresh
# installs aren't pre-wired to one vendor. Cloud ASR is an add-on now; the
# shared cloud plumbing those add-ons authenticate through stays in
# `addons/builtin/subtitld_cloud_shared.py`.
#
# No speech-to-text engine is bundled any more. Offline whisper.cpp is an
# add-on too (addon-whispercpp); it downloads its model on first use into
# ``PATH_SUBTITLD_DATA_MODELS/whispercpp/``, the folder the former
# built-in used, so earlier downloads are reused. Every engine's picker
# entry is auto-populated through ``_GenericASRPanel``; no bespoke widget
# is needed because settings live entirely in the AddonsDialog config UI.


class _GenericASRPanel(QWidget):
    """Generic transcription panel for an arbitrary `ASRProvider`.

    Renders just the engine name and pipes the provider's
    `partial` / `transcript_finished` / `error` / `progress` signals
    back to the host UI. Used for every ASR engine in the picker today —
    add-ons discovered at runtime, offline and cloud-routed alike —
    because none of them need a bespoke
    widget here: model/threads/api-key settings all live in
    the AddonsDialog config UI rendered from ``provider.config_schema``.
    """

    transcript_started = Signal()
    transcript_progress = Signal(int)
    transcript_finished = Signal()

    def __init__(widget, provider, parent=None):
        super().__init__(parent=None)
        widget.parent = parent
        widget.provider = provider
        widget.setLayout(QVBoxLayout())
        widget.layout().setContentsMargins(*(_OPTIONS_PANEL_PADDING,) * 4)
        widget.layout().setSpacing(10)
        widget.setProperty('transcription_engine', provider.id)
        widget.setProperty('class', 'transparent_panel')

        widget.info_label = QLabel()
        widget.info_label.setWordWrap(True)
        widget.info_label.setText(provider.display_name)
        widget.layout().addWidget(widget.info_label)

        # Render the provider's `config_schema` inline so the user can
        # tweak options (e.g. which Whisper model to download) without
        # opening the AddonsDialog. Auto-saves on every change directly
        # into the same registry slot the provider reads from on
        # `transcribe()`, so no Apply button is needed. Providers that
        # don't declare a schema (or have only manifest-side schemas not
        # surfaced on the provider object) just don't get a strip — the
        # `for_provider` factory returns None.
        from subtitld.interface.addons_dialog import AddonConfigInlineWidget
        widget.options_widget = AddonConfigInlineWidget.for_provider(provider, parent=widget)
        if widget.options_widget is not None:
            widget.layout().addWidget(widget.options_widget)

        # Each word timed, where the engine says when it is said (its
        # results' `words`): the subtitles come in timed word by word.
        widget.word_timing_check = QCheckBox()
        widget.word_timing_check.setChecked(bool(session.CONFIG.get('transcription', {}).get('word_timing', False)))
        widget.word_timing_check.toggled.connect(
            lambda on: session.CONFIG.setdefault('transcription', {}).__setitem__('word_timing', on))
        widget.layout().addWidget(widget.word_timing_check)

        widget.layout().addStretch()

        # Wire provider signals through to the host's progress UI. Bound
        # methods, not lambdas: the provider outlives this panel, and Qt
        # drops a connection to a method of a deleted panel by itself.
        for signal, slot in (('transcript_started', widget._on_started),
                             ('progress', widget._on_progress),
                             ('transcript_finished', widget._on_finished),
                             ('partial', widget._on_partial),
                             ('error', widget._on_error)):
            try:
                getattr(provider, signal).connect(slot)
            except Exception:
                pass

        widget.update_callback = widget.update
        widget.transcript_callback = widget.transcript
        widget.translate_callback = widget.translate

    def _on_started(widget):
        widget.transcript_started.emit()

    def _on_progress(widget, value, _message=''):
        widget.transcript_progress.emit(int(value * 100))

    def _on_partial(widget, segment):
        # Append directly so live updates show on the timeline.
        if not isinstance(segment, dict):
            return
        target = getattr(widget, '_scope_target', None)
        if target is not None:
            # Selection run: the text belongs to the selected subtitle, so
            # fill it in as it arrives instead of adding cues of our own.
            if any(seg is target for seg in session.SUBTITLE.segments):
                text = str(segment.get('text', '') or '').strip()
                if text:
                    widget._scope_target_parts.append(text)
                    target['text'] = ' '.join(widget._scope_target_parts)
                    try:
                        widget.window().timeline_widget.update()
                    except Exception:
                        pass
                    session.set_unsaved()
            return
        # Offset back onto the full timeline when a scope range was used
        # (the provider saw a slice starting at 0).
        offset = getattr(widget, '_scope_offset', 0.0)
        cue_id = cue_ids.new_id()
        added = getattr(widget, '_added_live', None)
        if added is not None:
            added.add(cue_id)
        session.SUBTITLE.segments.append({
            'id': cue_id,
            'start': float(segment.get('start', 0.0)) + offset,
            'end': float(segment.get('end', 0.0)) + offset,
            'text': segment.get('text', ''),
            'speaker': segment.get('speaker', 'A'),
        })
        speaker = segment.get('speaker', 'A')
        speaker_added = speaker not in session.SPEAKERS
        if speaker_added:
            session.SPEAKERS[speaker] = {'image': None}
        try:
            widget.window().timeline_widget.update()
        except Exception:
            pass
        # Notify the speakers panel to re-render when a NEW speaker
        # arrives mid-transcription — without this, the speakers list
        # stays empty until the user manually re-selects the panel.
        if speaker_added:
            _SESSION_SIGNALS.speakers_changed.emit()
        session.set_unsaved()

    def _on_finished(widget, segments):
        segments = timed_words(segments) if isinstance(segments, list) else segments
        if isinstance(segments, list) and segments:
            offset = getattr(widget, '_scope_offset', 0.0)
            scope_range = getattr(widget, '_scope_range', None)
            if offset:
                # Shift slice-relative timestamps back onto the timeline.
                for seg in segments:
                    if isinstance(seg, dict):
                        seg['start'] = float(seg.get('start', 0.0)) + offset
                        seg['end'] = float(seg.get('end', 0.0)) + offset
            target = getattr(widget, '_scope_target', None)
            if target is not None and not any(
                    seg is target for seg in session.SUBTITLE.segments):
                target = None  # deleted mid-run; fall back to a plain scoped merge
            if target is not None and scope_range is not None:
                # Selection run: the whole transcript is this subtitle's text.
                # Its timing is left alone, and anything that landed inside it
                # during the run (live partials) goes.
                text = _joined_text(segments)
                if text:
                    target['text'] = text
                f, t = scope_range
                existing = session.SUBTITLE.segments
                kept = [s for s in existing
                        if s is target or not _subtitle_in(s, f, t)]
                kept.sort(key=lambda s: float(s.get('start', 0.0)))
                session.SUBTITLE.segments = kept
            elif scope_range is not None:
                # Scoped run: replace only the subtitles inside the range
                # (including any partials appended live during this run),
                # keep everything outside it, then splice the results in.
                f, t = scope_range
                existing = session.SUBTITLE.segments
                merged = [s for s in existing if not _subtitle_in(s, f, t)]
                merged.extend(segments)
                merged.sort(key=lambda s: float(s.get('start', 0.0)))
                session.SUBTITLE.segments = merged
            else:
                # Whole-media run: the transcript is all the subtitles; the
                # marks and titles stay where they are. Asked to keep the
                # subtitles there were, only what came in live goes.
                keep = getattr(widget.window(), '_transcription_keeps', False)
                live = getattr(widget, '_added_live', None) or ()
                merged = [s for s in session.SUBTITLE.segments
                          if not cue_kinds.is_subtitle(s) or (keep and s.get('id') not in live)]
                merged.extend(segments)
                merged.sort(key=lambda s: float(s.get('start', 0.0)))
                session.SUBTITLE.segments = merged
            any_added = False
            for seg in cue_kinds.subtitles(session.SUBTITLE.segments):
                speaker = seg.get('speaker', 'A')
                if speaker not in session.SPEAKERS:
                    session.SPEAKERS[speaker] = {'image': None}
                    any_added = True
            try:
                widget.window().timeline_widget.update()
            except Exception:
                pass
            if any_added:
                _SESSION_SIGNALS.speakers_changed.emit()
            session.set_unsaved()
        widget.transcript_finished.emit()

    def _on_error(widget, message):
        try:
            error_dialog = utils.SimpleDialog(widget, title=_('transcription_panel.error'))
            label = QLabel(str(message))
            error_dialog.content.layout().addWidget(label)
            error_dialog.reject_button.setVisible(False)
            error_dialog.exec()
        except Exception:
            pass
        widget.transcript_finished.emit()

    def update(widget):
        pass

    def transcript(widget):
        audio_file = _audio_source_for_transcription()
        if not audio_file:
            return
        # Scope range (from the collapsible selector). When set, transcribe
        # only that slice and offset the results back onto the timeline.
        scope_range = getattr(widget.window(), '_transcription_scope_range', None)
        widget._scope_offset = 0.0
        widget._scope_range = None
        # Set for a "selection" run: the subtitle whose text this run writes.
        widget._scope_target = None
        widget._scope_target_parts = []
        if scope_range is not None:
            sliced = _extract_audio_slice(audio_file, scope_range[0], scope_range[1])
            if sliced:
                audio_file = sliced
                widget._scope_offset = float(scope_range[0])
                widget._scope_range = scope_range
                widget._scope_target = getattr(widget.window(), '_transcription_scope_target', None)
        widget.transcript_started.emit()
        language = session.SUBTITLE.language or 'en-us'
        opts = session.CONFIG.get('transcription', {}).get('engine_options', {}).get(widget.provider.id, {})
        widget.provider.transcribe(audio_file, language, dict(opts) if isinstance(opts, dict) else {})

    def translate(widget):
        widget.info_label.setText(widget.provider.display_name)
        widget.word_timing_check.setText(_('import_panel.word_timing'))
        widget.word_timing_check.setToolTip(_('import_panel.word_timing_tip'))


class _ImportASRPanel(QWidget):
    """Panel for the built-in ``import`` engine — just an "Import" button.

    Selecting the "Import from file" engine shows this panel. The button
    opens a file dialog and appends the parsed subtitles to the timeline
    (same behavior as the old standalone import button). It carries the
    same ``transcript_*`` signals + ``*_callback`` attributes the host
    expects from an engine panel, so it slots into the stacked widget and
    the ``_populate_asr_addons`` wiring unchanged.
    """

    transcript_started = Signal()
    transcript_progress = Signal(int)
    transcript_finished = Signal()

    def __init__(widget, provider, parent=None):
        super().__init__(parent=None)
        widget.parent = parent
        widget.provider = provider
        widget.setLayout(QVBoxLayout())
        widget.layout().setContentsMargins(0, 0, 0, 0)
        widget.layout().setSpacing(10)
        widget.setProperty('transcription_engine', provider.id)
        widget.setProperty('class', 'transparent_panel')

        widget.import_button = QPushButton()
        widget.import_button.setProperty('class', 'button')
        widget.import_button.clicked.connect(lambda: widget.transcript())
        widget.layout().addWidget(widget.import_button)
        widget.layout().addStretch()

        widget.update_callback = widget.update
        widget.transcript_callback = widget.transcript
        widget.translate_callback = widget.translate

    def update(widget):
        pass

    def transcript(widget):
        """Open the file dialog and append the imported subtitles. This is
        the actual "import" action — invoked by our own button."""
        _import_subtitles_from_file(widget.window())

    def translate(widget):
        widget.import_button.setText(_('import_panel.import'))


class _CaptionsPanel(_GenericASRPanel):
    """Panel for the built-in ``captions`` engine: which of the closed
    captions the video carries to read. Like a transcription they replace
    the subtitles, or those of the range or selection chosen; their times
    are the video's own, so nothing is cut out or shifted."""

    def __init__(widget, provider, parent=None):
        super().__init__(provider, parent)
        widget.track_combo = utils.LabeledComboBox()
        for track in closed_captions.TRACKS:
            widget.track_combo.combobox.addItem('', track)
        remembered = session.CONFIG.get('transcription', {}).get('captions_track', 'auto')
        index = widget.track_combo.combobox.findData(remembered)
        widget.track_combo.combobox.setCurrentIndex(max(index, 0))
        widget.track_combo.combobox.activated.connect(lambda _index: widget._remember())
        widget.layout().insertWidget(1, widget.track_combo)
        widget.translate()

    def _remember(widget):
        session.CONFIG.setdefault('transcription', {})['captions_track'] = widget.track_combo.combobox.currentData()

    def transcript(widget):
        video = session.VIDEO.get('filepath')
        if not video:
            return
        scope_range = getattr(widget.window(), '_transcription_scope_range', None)
        widget._scope_offset = 0.0
        widget._scope_range = scope_range
        widget._scope_target = getattr(widget.window(), '_transcription_scope_target', None) if scope_range else None
        widget._scope_target_parts = []
        widget.transcript_started.emit()
        widget.provider.transcribe(video, (session.SUBTITLE.language or 'en-us'),
                                   {'track': widget.track_combo.combobox.currentData()})

    def _on_finished(widget, segments):
        scope_range = getattr(widget, '_scope_range', None)
        if scope_range is not None:
            first, last = scope_range
            segments = [segment for segment in segments if first - 1e-6 <= float(segment['start']) < last]
        if not segments:
            dialog = utils.SimpleDialog(widget, title=_('import_panel.no_captions_title'))
            label = QLabel(_('import_panel.no_captions'))
            label.setWordWrap(True)
            dialog.content.layout().addWidget(label)
            dialog.reject_button.setVisible(False)
            dialog.exec()
            widget.transcript_finished.emit()
            return
        layers = [segment for segment in segments if cue_kinds.kind_of(segment) == cue_kinds.VIDEO]
        _GenericASRPanel._on_finished(widget, [segment for segment in segments if segment not in layers])
        if layers:
            widget._add_removal_layers(layers)

    def _add_removal_layers(widget, layers):
        """The layers that take the text out added to the project, each on
        the lowest layer free at its time, and the video layers shown."""
        from subtitld.modules import cue_ids, screen_text
        screen_text.stacked(layers, session.SUBTITLE.segments)
        segments = list(session.SUBTITLE.segments) + layers
        segments.sort(key=lambda s: float(s.get('start', 0.0)))
        session.SUBTITLE.segments = segments
        cue_ids.ensure_ids(session.SUBTITLE.segments)
        window = widget.window()
        if not cue_kinds.shown(cue_kinds.VIDEO):
            cue_kinds.set_shown(cue_kinds.VIDEO, True)
            button = getattr(window, 'timeline_show_videos_button', None)
            if button is not None:
                button.setChecked(True)
        try:
            window.timeline_widget._apply_geometry()
            window.timeline_widget.update()
        except Exception:
            pass
        session.set_unsaved()

    def translate(widget):
        widget.info_label.setText(_('import_panel.captions_info'))
        widget.track_combo.setLabel(_('import_panel.captions_track'))
        combo = widget.track_combo.combobox
        for index in range(combo.count()):
            track = combo.itemData(index)
            if track == 'auto':
                text = _('import_panel.captions_auto')
            elif track == 'teletext':
                text = _('import_panel.captions_teletext')
            elif track.startswith('708-'):
                text = _('import_panel.captions_service').format(number=track[4:])
            else:
                text = _('import_panel.captions_channel').format(channel=track.upper())
            combo.setItemText(index, text)


# Short names of subtitle codecs, as players and muxing tools show them.
_CODEC_NAMES = {
    'subrip': 'SRT', 'srt': 'SRT', 'ass': 'ASS', 'ssa': 'SSA', 'webvtt': 'WebVTT', 'mov_text': 'MP4 Timed Text',
    'microdvd': 'MicroDVD', 'subviewer': 'SubViewer', 'subviewer1': 'SubViewer 1', 'mpl2': 'MPL2', 'pjs': 'PJS',
    'realtext': 'RealText', 'sami': 'SAMI', 'stl': 'Spruce STL', 'jacosub': 'JACOsub', 'vplayer': 'VPlayer',
    'hdmv_pgs_subtitle': 'PGS', 'dvd_subtitle': 'VobSub', 'dvb_subtitle': 'DVB', 'xsub': 'XSUB', 'eia_608': 'CEA-608',
    'eia_708': 'CEA-708',
    'dvb_teletext': 'Teletext', 'arib_caption': 'ARIB', 'scte_27': 'SCTE-27',
}


def _track_language(track):
    """A subtitle track's language by name: "Portuguese" for "por", the
    country too only when the track names one ("pt-BR"); else the code it
    gives, or ''."""
    for code in session.LANGUAGE_DICT_LIST.values():
        if track.get('language') and code == track['language']:
            name = translation.language_name(code)
            return name if '-' in track.get('language_tag', '').replace('_', '-') else name.split(' (')[0]
    return track.get('language_tag', '')


def _track_project_language(track):
    """Subtitld's code for a subtitle track's language, as the project takes
    it: a language the track names without its country ("por") keeps the
    country the project, or the transcription settings, already give it
    ("pt-br"), rather than its main country's ("pt-pt"); '' for none."""
    code = track.get('language') or ''
    if not code or '-' in track.get('language_tag', '').replace('_', '-'):
        return code
    primary = code.split('-')[0]
    for known in (session.SUBTITLE.language, session.CONFIG.get('transcription', {}).get('language')):
        if known and known.split('-')[0] == primary:
            return known
    return code


def _ocr_engine():
    """The OCR add-on that reads picture tracks, or None."""
    from subtitld.modules import picture_ocr
    return picture_ocr.ocr_provider()


def _engine_combobox(panel):
    """The choice of the OCR add-on that reads pictures, in `panel`."""
    from subtitld.interface.picture_ocr_dialog import EngineComboBox
    return EngineComboBox(panel)


def _readable(track, ocr=None):
    """Whether the subtitles engine can read the track: a text one, a
    teletext page, or a PGS, VobSub or DVB one when an OCR add-on (`ocr`) is
    installed."""
    from subtitld.modules import video_subtitles
    return track['kind'] in ('text', 'teletext') or (ocr is not None and track['kind'] == 'pictures'
                                                     and track['codec'] in video_subtitles.READABLE_PICTURE_CODECS)


def _track_label(track, number, ocr=None):
    """"2. Portuguese “Brasil” · ASS · default": a subtitle track's place
    among the video's, language, title, codec (and teletext page) and flags;
    why it cannot be read, for one that is no text, or which OCR add-on
    reads it."""
    name = _track_language(track) or track.get('title') or _('import_panel.subtitles_unknown_language')
    title = track.get('title', '') if track.get('title', '') != name else ''
    codec = _CODEC_NAMES.get(track['codec'], track['codec'].upper())
    parts = [f'{number}. {name}' + (f' “{title}”' if title else ''),
             f'{codec} {track["page"]}' if track.get('page') else codec]
    if track.get('hearing_impaired'):
        parts.append(_('import_panel.subtitles_hearing_impaired'))
    if track.get('default'):
        parts.append(_('import_panel.subtitles_default'))
    if track.get('forced'):
        parts.append(_('import_panel.subtitles_forced'))
    if track['kind'] == 'pictures' and _readable(track, ocr):
        parts.append(_('import_panel.subtitles_pictures_ocr').format(engine=ocr.display_name))
    elif track['kind'] == 'pictures':
        parts.append(_('import_panel.subtitles_pictures'))
    elif track['kind'] == 'captions':
        parts.append(_('import_panel.subtitles_captions'))
    return ' · '.join(parts)


class _SubtitleTracksPanel(_GenericASRPanel):
    """Panel for the built-in ``subtitles`` engine: which of the subtitle
    tracks the video carries to read, as opening it listed them. Tracks
    drawn as pictures are read by an OCR add-on (PGS and VobSub ones, when
    one is installed); the others, and closed captions, are listed but
    cannot be chosen. Like a transcription the track replaces the subtitles, or those
    of the range or selection chosen; its times are the video's own, so
    nothing is cut out or shifted. A track that replaces every subtitle
    makes its language the project's."""

    def __init__(widget, provider, parent=None):
        super().__init__(provider, parent)
        widget._listed = None                        # (video, tracks) the combo shows
        widget._reading = None                       # the track the run reads
        widget.track_combo = utils.LabeledComboBox()
        widget.track_combo.combobox.activated.connect(lambda _index: widget._remember())
        widget.layout().insertWidget(1, widget.track_combo)
        # Which OCR add-on reads the picture tracks, where there are any.
        widget.engine_combo = _engine_combobox(widget)
        widget.engine_combo.activated.connect(lambda: widget._list(again=True))
        widget.layout().insertWidget(2, widget.engine_combo)
        widget.translate()

    def _tracks(widget):
        return list((session.VIDEO or {}).get('subtitle_tracks') or [])

    def _track(widget):
        """The track chosen, when it can be read; else None."""
        from subtitld.modules import video_subtitles
        chosen = widget.track_combo.combobox.currentData()
        ocr = _ocr_engine()
        return next((track for track in widget._tracks()
                     if video_subtitles.key(track) == chosen and _readable(track, ocr)), None)

    def _preferred(widget, tracks):
        """The text track to offer first: the language (and title) chosen
        last time, else the default one, else the first not forced."""
        remembered = session.CONFIG.get('transcription', {}).get('subtitles_track') or {}
        language, title = remembered.get('language'), remembered.get('title')
        ocr = _ocr_engine()
        # Text tracks (and teletext pages, text too) first: a picture
        # track's text is only as good as its OCR.
        texts = [track for track in tracks if track['kind'] in ('text', 'teletext')] + \
            [track for track in tracks if track['kind'] not in ('text', 'teletext') and _readable(track, ocr)]
        for wanted in (lambda track: language is not None and (track['language_tag'], track['title']) == (language, title),
                       lambda track: bool(language) and track['language_tag'] == language,
                       lambda track: track['default'] and not track['forced'],
                       lambda track: not track['forced'],
                       lambda track: True):
            for track in texts:
                if wanted(track):
                    return track
        return None

    def _list(widget, again=False):
        """List the tracks of the video open, unless they are listed
        already (`again`: their labels anew, the choice kept)."""
        video, tracks = (session.VIDEO or {}).get('filepath'), widget._tracks()
        if widget._listed == (video, tracks) and not again:
            return
        combo = widget.track_combo.combobox
        chosen = combo.currentData() if widget._listed == (video, tracks) else None
        widget._listed = (video, tracks)
        combo.clear()
        ocr = _ocr_engine()
        from subtitld.modules import video_subtitles
        for number, track in enumerate(tracks, 1):
            combo.addItem(_track_label(track, number, ocr), video_subtitles.key(track))
            if not _readable(track, ocr):
                combo.model().item(combo.count() - 1).setEnabled(False)
        if chosen is None:
            preferred = widget._preferred(tracks)
            chosen = video_subtitles.key(preferred) if preferred else None
        combo.setCurrentIndex(combo.findData(chosen) if chosen is not None else -1)
        combo.setPlaceholderText(_('import_panel.no_subtitles_title'))
        # Open even with no text track, to show why those there cannot be read.
        combo.setEnabled(bool(tracks))
        widget.engine_combo.refresh()
        if not any(track['kind'] == 'pictures' and _readable(track, ocr) for track in tracks):
            widget.engine_combo.hide()

    def _remember(widget):
        track = widget._track()
        if track is not None:
            session.CONFIG.setdefault('transcription', {})['subtitles_track'] = {
                'language': track['language_tag'], 'title': track['title']}

    def _say(widget, title, text):
        dialog = utils.SimpleDialog(widget, title=title)
        label = QLabel(text)
        label.setWordWrap(True)
        dialog.content.layout().addWidget(label)
        dialog.reject_button.setVisible(False)
        dialog.exec()

    def can_start(widget):
        """Whether there is a text track to read; when there is none, say
        so, before anything is cleared for the run."""
        widget._list()
        if session.VIDEO.get('filepath') and widget._track() is not None:
            return True
        widget._say(_('import_panel.no_subtitles_title'), _('import_panel.no_subtitles'))
        return False

    def update(widget):
        widget._list(again=True)                     # another OCR add-on may have been chosen elsewhere

    def transcript(widget):
        widget._list()
        video, track = session.VIDEO.get('filepath'), widget._track()
        if not video or track is None:
            # can_start() keeps this from happening; should it, the run that
            # is about to show as started ends at once.
            QTimer.singleShot(0, widget.transcript_finished.emit)
            return
        scope_range = getattr(widget.window(), '_transcription_scope_range', None)
        widget._scope_offset = 0.0
        widget._scope_range = scope_range
        widget._scope_target = getattr(widget.window(), '_transcription_scope_target', None) if scope_range else None
        widget._scope_target_parts = []
        widget._reading = track
        widget.transcript_started.emit()
        widget.provider.transcribe(video, (session.SUBTITLE.language or 'en-us'), {
            'track': track['index'], 'codec': track['codec'], 'duration': float(session.VIDEO.get('duration') or 0),
            # A teletext stream's page, and its PID in a transport stream.
            'page': track.get('page'), 'pid': track.get('pid'),
            # What an OCR add-on reads a picture track as.
            'language': _track_project_language(track) or (session.SUBTITLE.language or 'en-us')})

    def _on_finished(widget, segments):
        scope_range = getattr(widget, '_scope_range', None)
        if scope_range is not None:
            first, last = scope_range
            segments = [segment for segment in segments if first - 1e-6 <= float(segment['start']) < last]
        if not segments:
            widget._say(_('import_panel.no_subtitles_title'), _('import_panel.no_subtitles_in_track'))
            widget.transcript_finished.emit()
            return
        if scope_range is None and widget._reading is not None:
            widget._adopt_language(widget._reading)
        _GenericASRPanel._on_finished(widget, segments)

    def _adopt_language(widget, track):
        """Every subtitle is now the track's: the project's subtitles are in
        its language, when it names one. What is spoken stays as declared
        (source_language, frozen first if it never was), as a translation
        inverted leaves it. A range or selection leaves the language alone:
        the other subtitles are still in theirs."""
        language = _track_project_language(track)
        if not language or language == session.SUBTITLE.language:
            return
        if not session.SUBTITLE.source_language and session.SUBTITLE.language:
            session.SUBTITLE.source_language = session.SUBTITLE.language
        session.SUBTITLE.language = language
        if hasattr(widget.window(), 'global_panel_import_language_combobox'):
            _show_language(widget.window())

    def translate(widget):
        widget.info_label.setText(_('import_panel.subtitles_info'))
        widget.track_combo.setLabel(_('import_panel.subtitles_track'))
        widget._list(again=True)


class _ScreenTextPanel(_GenericASRPanel):
    """Panel for the built-in ``screen-text`` engine: the text burned into
    the video's picture (subtitles, titles, credits, signs), found on the
    whole frame and read by the OCR add-on installed (modules.screen_text).
    Shown only while one is. Like a transcription the cues replace the
    subtitles, or those of the range or selection chosen; their times are
    the video's own, so only that part of the video is scanned and nothing
    is shifted."""

    def __init__(widget, provider, parent=None):
        super().__init__(provider, parent)
        widget.word_timing_check.setVisible(False)
        held = widget._options()
        widget.min_duration_spin = utils.LabeledDoubleSpinBox()
        widget.min_duration_spin.setRange(0.0, 10.0)
        widget.min_duration_spin.setDecimals(2)
        widget.min_duration_spin.setSingleStep(0.1)
        widget.min_duration_spin.setValue(float(held['min_duration']))
        widget.min_duration_spin.valueChanged.connect(lambda value: widget._remember('min_duration', value))
        widget.min_confidence_spin = utils.LabeledDoubleSpinBox()
        widget.min_confidence_spin.setRange(0.0, 1.0)
        widget.min_confidence_spin.setDecimals(2)
        widget.min_confidence_spin.setSingleStep(0.05)
        widget.min_confidence_spin.setValue(float(held['min_confidence']))
        widget.min_confidence_spin.valueChanged.connect(lambda value: widget._remember('min_confidence', value))
        widget.follow_check = QCheckBox()
        widget.follow_check.setChecked(bool(held['follow_motion']))
        widget.follow_check.toggled.connect(lambda on: widget._remember('follow_motion', on))
        widget.fades_check = QCheckBox()
        widget.fades_check.setChecked(bool(held['fades']))
        widget.fades_check.toggled.connect(lambda on: widget._remember('fades', on))
        widget.places_check = QCheckBox()
        widget.places_check.setChecked(bool(held['places_only']))
        widget.places_check.toggled.connect(lambda on: widget._remember('places_only', on))
        # Titles told apart, shown for review before anything is added, and
        # their look copied (interface.screen_text_review).
        widget.titles_check = QCheckBox()
        widget.titles_check.setChecked(bool(held['titles']))
        widget.titles_check.toggled.connect(lambda on: widget._remember('titles', on))
        widget.titles_check.toggled.connect(lambda on: widget.copy_look_check.setVisible(on))
        widget.copy_look_check = QCheckBox()
        widget.copy_look_check.setChecked(bool(held['copy_look']))
        widget.copy_look_check.toggled.connect(lambda on: widget._remember('copy_look', on))
        widget.copy_look_check.setVisible(bool(held['titles']))
        # Take the text out of the picture too: a removal add-on's effect
        # (one that works on a selection) on a video layer over each cue.
        widget.remove_combobox = utils.LabeledComboBox()
        widget.remove_combobox.activated.connect(widget._remember_remove)
        widget.engine_combo = _engine_combobox(widget)
        widget.engine_combo.activated.connect(widget._say_engine)
        for number, field in enumerate((widget.engine_combo, widget.min_duration_spin, widget.min_confidence_spin,
                                        widget.follow_check, widget.fades_check, widget.places_check,
                                        widget.titles_check, widget.copy_look_check,
                                        widget.remove_combobox), 1):
            widget.layout().insertWidget(number, field)
        widget.translate()

    @staticmethod
    def _options():
        from subtitld.modules import screen_text
        held = session.CONFIG.get('transcription', {}).get('screen_text') or {}
        return dict(screen_text.DEFAULT_OPTIONS, **{key: value for key, value in held.items()
                                                    if key in screen_text.DEFAULT_OPTIONS})

    def _remember(widget, key, value):
        session.CONFIG.setdefault('transcription', {}).setdefault('screen_text', {})[key] = value

    @staticmethod
    def _removal_effects():
        """The installed effects that take a selection out of the picture."""
        from subtitld.modules import video_layer_effects
        try:
            return [effect for effect in video_layer_effects.available() if effect.selection and not effect.builtin]
        except Exception:
            return []

    def _fill_remove(widget):
        """The removal choice: keep the text, or each installed removal
        effect (by its add-on's name and its own); hidden when there is none."""
        from subtitld.modules.addons.manager import get_manager
        effects = widget._removal_effects()
        combobox = widget.remove_combobox.combobox
        held = widget._options().get('remove') or ''
        combobox.blockSignals(True)
        combobox.clear()
        combobox.addItem(_('import_panel.screen_text_remove_keep'), '')
        for effect in effects:
            provider = get_manager().get(effect.addon)
            name = getattr(provider, 'display_name', '') or effect.addon
            combobox.addItem(f'{name}: {effect.name}', effect.id)
        found = combobox.findData(held)
        combobox.setCurrentIndex(found if found >= 0 else 0)
        combobox.blockSignals(False)
        widget.remove_combobox.setVisible(bool(effects))

    def _remember_remove(widget):
        widget._remember('remove', widget.remove_combobox.combobox.currentData() or '')

    def update(widget):
        super().update()
        widget._say_engine()
        widget._fill_remove()

    def can_start(widget):
        """Whether there is a video to scan; when there is none, say so,
        before anything is cleared for the run."""
        # The subtitles a run over the whole video clears, to be put back
        # when the review adds none.
        widget._before = [cue for cue in session.SUBTITLE.segments if cue_kinds.is_subtitle(cue)]
        if (session.VIDEO or {}).get('filepath'):
            return True
        dialog = utils.SimpleDialog(widget, title=_('import_panel.screen_text_no_video_title'))
        label = QLabel(_('import_panel.screen_text_no_video'))
        label.setWordWrap(True)
        dialog.content.layout().addWidget(label)
        dialog.reject_button.setVisible(False)
        dialog.exec()
        return False

    def transcript(widget):
        video = (session.VIDEO or {}).get('filepath')
        if not video:
            QTimer.singleShot(0, widget.transcript_finished.emit)
            return
        scope_range = getattr(widget.window(), '_transcription_scope_range', None)
        widget._scope_offset = 0.0
        widget._scope_range = scope_range
        widget._scope_target = getattr(widget.window(), '_transcription_scope_target', None) if scope_range else None
        widget._scope_target_parts = []
        widget.transcript_started.emit()
        options = widget._options()
        if options.get('remove') and options['remove'] not in {effect.id for effect in widget._removal_effects()}:
            options['remove'] = ''                   # its add-on was taken away
        options['span'] = list(scope_range) if scope_range is not None else None
        options['language'] = session.SUBTITLE.language or 'en-us'
        widget.provider.transcribe(video, options['language'], options)

    def _on_finished(widget, segments):
        scope_range = getattr(widget, '_scope_range', None)
        if scope_range is not None:
            first, last = scope_range
            segments = [segment for segment in segments if first - 1e-6 <= float(segment['start']) < last]
        if not segments and not (widget._reviews() and widget.provider.last_info.get('found')):
            dialog = utils.SimpleDialog(widget, title=_('import_panel.screen_text_none_title'))
            label = QLabel(_('import_panel.screen_text_none'))
            label.setWordWrap(True)
            dialog.content.layout().addWidget(label)
            dialog.reject_button.setVisible(False)
            dialog.exec()
            widget.transcript_finished.emit()
            return
        found = widget.provider.last_info.get('found') if widget._reviews() else None
        if found:
            widget._review(found, scope_range)
            return
        layers = [segment for segment in segments if cue_kinds.kind_of(segment) == cue_kinds.VIDEO]
        _GenericASRPanel._on_finished(widget, [segment for segment in segments if segment not in layers])
        if layers:
            widget._add_removal_layers(layers)

    def _reviews(widget):
        """Whether what is found is shown to be put right first: when titles
        are made, but for a run into one subtitle, whose text it is."""
        return widget._options()['titles'] and getattr(widget, '_scope_target', None) is None

    def _review(widget, found, scope_range):
        """Show what was found, and add what is kept of it."""
        from subtitld.interface import screen_text_review
        if scope_range is not None:
            first, last = scope_range
            found = [one for one in found if first - 1e-6 <= float(one.cue['start']) < last]
        info, options = widget.provider.last_info, widget._options()
        screen_titles.leave_what_is_there(found, session.SUBTITLE.segments)
        dialog = screen_text_review.ScreenTextReview(
            widget.window(), found, session.VIDEO.get('filepath'), info['size'], info['rate'],
            copy_look=bool(options['copy_look']), no_removal=not options.get('remove') or not widget._removal_effects())
        kept = dialog.kept() if dialog.exec() == screen_text_review.ScreenTextReview.Accepted else []
        dialog.deleteLater()
        widget.provider.last_info = {}               # the lines' pictures with it
        subtitles_kept = [one for kind, one in kept if kind == screen_titles.SUBTITLE]
        titles_kept = [one for kind, one in kept if kind == screen_titles.TITLE]
        if kept:
            history.history_append(session.SUBTITLE.segments)
        if not subtitles_kept and scope_range is None:
            # No subtitle to put in the place of those there were.
            there = {id(cue) for cue in session.SUBTITLE.segments}
            back = [cue for cue in getattr(widget, '_before', []) if id(cue) not in there]
            if back:
                session.SUBTITLE.segments = sorted(list(session.SUBTITLE.segments) + back,
                                                   key=lambda cue: float(cue.get('start', 0.0)))
        if titles_kept:
            widget._add_titles(titles_kept)
        layers = [one.layer for one in subtitles_kept + titles_kept if one.layer is not None]
        _GenericASRPanel._on_finished(widget, [one.cue for one in subtitles_kept])
        if layers:
            widget._add_removal_layers(layers)
        widget._show_again()

    def _add_titles(widget, titles):
        """The titles kept (screen_titles.Found) added to the project, those
        that look the same sharing one design."""
        from subtitld.modules import cue_ids, screen_text, title_themes
        designs, made = {}, []
        for one in titles:
            if one.look:
                from subtitld.modules import title_from_look
                theme_id, slots = title_from_look.shared(one.look, designs)
                made.append(title_themes.make_title(one.cue, theme_id, slots=slots))
                made[-1]['text'] = one.look['text']
                made[-1].pop('position', None)       # the design places its letters itself
            else:
                made.append(title_themes.make_title(one.cue))
        # Those on screen at once, each on a track of its own.
        screen_text.stacked(made, session.SUBTITLE.segments, cue_kinds.TITLE)
        session.SUBTITLE.segments = sorted(list(session.SUBTITLE.segments) + made,
                                           key=lambda cue: float(cue.get('start', 0.0)))
        cue_ids.ensure_ids(session.SUBTITLE.segments)
        if not cue_kinds.shown(cue_kinds.TITLE):
            cue_kinds.set_shown(cue_kinds.TITLE, True)
            button = getattr(widget.window(), 'timeline_show_titles_button', None)
            if button is not None:
                button.setChecked(True)
        session.set_unsaved()

    def _show_again(widget):
        window = widget.window()
        if hasattr(window, 'timeline_widget'):
            window.timeline_widget._apply_geometry()
            window.timeline_widget.update()

    def _add_removal_layers(widget, layers):
        """The layers that take the text out added to the project, each on
        the lowest layer free at its time, and the video layers shown."""
        from subtitld.modules import cue_ids, screen_text
        screen_text.stacked(layers, session.SUBTITLE.segments)
        segments = list(session.SUBTITLE.segments) + layers
        segments.sort(key=lambda s: float(s.get('start', 0.0)))
        session.SUBTITLE.segments = segments
        cue_ids.ensure_ids(session.SUBTITLE.segments)
        window = widget.window()
        if not cue_kinds.shown(cue_kinds.VIDEO):
            cue_kinds.set_shown(cue_kinds.VIDEO, True)
            button = getattr(window, 'timeline_show_videos_button', None)
            if button is not None:
                button.setChecked(True)
        try:
            window.timeline_widget._apply_geometry()
            window.timeline_widget.update()
        except Exception:
            pass
        session.set_unsaved()

    def _say_engine(widget):
        """Name the OCR add-on that reads, the one chosen."""
        engine = _ocr_engine()
        widget.engine_combo.refresh()
        widget.info_label.setText(_('import_panel.screen_text_info').format(
            engine=engine.display_name if engine is not None else 'OCR'))

    def translate(widget):
        if not hasattr(widget, 'places_check'):
            return                                   # the base class's __init__ asks before the fields are there
        widget._say_engine()
        widget.min_duration_spin.setLabel(_('import_panel.screen_text_min_duration'))
        widget.min_confidence_spin.setLabel(_('import_panel.screen_text_min_confidence'))
        widget.follow_check.setText(_('import_panel.screen_text_follow'))
        widget.follow_check.setToolTip(_('import_panel.screen_text_follow_tip'))
        widget.fades_check.setText(_('import_panel.screen_text_fades'))
        widget.fades_check.setToolTip(_('import_panel.screen_text_fades_tip'))
        widget.places_check.setText(_('import_panel.screen_text_places_only'))
        widget.places_check.setToolTip(_('import_panel.screen_text_places_only_tip'))
        widget.titles_check.setText(_('import_panel.screen_text_titles'))
        widget.titles_check.setToolTip(_('import_panel.screen_text_titles_tip'))
        widget.copy_look_check.setText(_('import_panel.screen_text_copy_look'))
        widget.copy_look_check.setToolTip(_('import_panel.screen_text_copy_look_tip'))
        widget.remove_combobox.setLabel(_('import_panel.screen_text_remove'))
        widget.remove_combobox.setToolTip(_('import_panel.screen_text_remove_tip'))
        widget._fill_remove()


def _screen_text_readable():
    """Whether the text on screen can be read here: an OCR add-on is
    installed to read it, and OpenCV is there to find it."""
    from subtitld.modules import screen_text
    return screen_text.available() and _ocr_engine() is not None


# Built-in transcription provider IDs whose panels are constructed once
# at load() time (because they own expensive state we can't afford to
# discard on `providers_changed`). Empty today: every registered ASR
# engine uses ``_GenericASRPanel``, which carries no state worth preserving across
# rebuilds (model selection lives in the addons registry, not on the
# widget). This constant is the seam where a future ASR engine with a
# heavy hand-built panel (e.g. one that streams visualizations or holds
# a live socket) would register itself; both constants bump in lockstep
# with ``_BUILTIN_ASR_COUNT`` below.
_BUILTIN_ASR_IDS: set[str] = set()

# Number of built-in entries seeded at the head of the engine combobox /
# stacked widget. Add-ons live AFTER this index; the rebuild logic chops
# the tail past it. Must equal len(_BUILTIN_ASR_IDS).
_BUILTIN_ASR_COUNT = 0



def timed_words(segments):
    """A transcription's segments, each timed word by word by the words its
    engine gave (modules.segment.timed_by_words) when the panel asks for it;
    the words themselves are left out either way."""
    timed = bool(session.CONFIG.get('transcription', {}).get('word_timing', False))
    out = []
    for segment in segments:
        if isinstance(segment, dict) and 'words' in segment:
            segment = dict(segment)
            words = segment.pop('words')
            if timed and isinstance(segment.get('text'), str):
                pieces = timed_by_words(segment['text'], words, float(segment.get('start', 0) or 0))
                if pieces:
                    segment['text'] = pieces
        out.append(segment)
    return out


def _subtitle_in(segment, start, end):
    """Whether `segment` is a subtitle starting inside [start, end): what a
    scoped transcription replaces. Marks and titles are never replaced."""
    return cue_kinds.is_subtitle(segment) and start - 1e-6 <= float(segment.get('start', 0.0)) < end


def _joined_text(segments):
    """Every returned segment's text as one line — what a selection-scoped
    run puts in the selected subtitle."""
    parts = [text_of(seg).strip() for seg in segments if isinstance(seg, dict)]
    return ' '.join(part for part in parts if part)


def _extract_audio_slice(src, start, end):
    """Extract [start, end] seconds of `src` to a temp mono 16 kHz WAV.
    Returns the path, or None on failure. Used to limit transcription to a
    scope range; the caller offsets the returned timestamps by `start`."""
    import subprocess
    import tempfile
    if not src or end <= start:
        return None
    out = os.path.join(
        tempfile.gettempdir(),
        f'subtitld_transcribe_{int(start * 1000)}_{int(end * 1000)}.wav',
    )
    cmd = [
        session.FFMPEG_EXECUTABLE, '-y', '-loglevel', 'error',
        '-ss', f'{start:.3f}', '-i', src, '-t', f'{end - start:.3f}',
        '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', out,
    ]
    try:
        subprocess.run(
            cmd, check=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            startupinfo=session.STARTUPINFO,
        )
        return out if os.path.isfile(out) and os.path.getsize(out) > 0 else None
    except Exception:
        return None


# The minimum progress shown the instant a run starts. Starting the bar at a
# few percent (rather than a flat 0) reads as "it's working" immediately —
# some engines take a while before they emit their first real progress tick.
_TRANSCRIPTION_START_PERCENT = 5


def _reconcile_transcription_footer(self):
    """Single source of truth for the footer's idle-vs-running state, derived
    from ``self._transcription_running``. The bottom row is a two-page stack,
    so the Start button and the progress bar are mutually exclusive by
    construction — no stale state (an aborted run, a re-show mid-run, an
    engine switch) can leave both on screen. Safe to call any time the footer
    is (re)shown or updated; re-selecting the current page is a no-op."""
    footer = getattr(self, 'transcription_footer', None)
    if footer is None or not hasattr(self, 'global_panel_import_start_transcription_progress'):
        return  # footer not built yet
    running = bool(getattr(self, '_transcription_running', False))
    # One atomic content swap. QStackedLayout gives the incoming page the
    # row's full rect synchronously while showing it, so the progress bar's
    # geometry is final before anything can paint it. The row's height never
    # changes: its hint is the tallest page's, whichever one is current.
    footer.show_progress(running)
    if hasattr(self, 'transcription_scope'):
        self.transcription_scope.setVisible(not running)


def _reconcile_start_button(self):
    """The Start button is only live when the current scope can actually be
    satisfied — scope "selection" with nothing selected has nothing to
    transcribe, and the scope selector shows the hint that says so."""
    button = getattr(self, 'global_panel_import_start_transcription_button', None)
    scope = getattr(self, 'transcription_scope', None)
    if button is None or scope is None:
        return
    # Also dead while the Subtitld Cloud account is being checked, so a
    # second click cannot start a second check.
    button.setEnabled(scope.is_ready() and getattr(self, '_cloud_check', None) is None)


def global_panel_import_start_transcription_progress_start(self):
    # Enter running mode: the running page (edge-to-edge progress bar) replaces
    # the idle page and the scope row hides. Idempotent — safe to call from
    # both the button click and a (possibly delayed) transcript_started signal.
    progress = self.global_panel_import_start_transcription_progress
    if not getattr(self, '_transcription_running', False):
        # Seed the value BEFORE the page is shown. QProgressBar.setValue()
        # repaints synchronously when visible; done while hidden it only
        # records the value, so the first painted frame is the final one.
        # Only on the idle->running transition, so a delayed
        # transcript_started can't knock a bar that already advanced back.
        progress.setMaximum(100)
        progress.setValue(_TRANSCRIPTION_START_PERCENT)
    self._transcription_running = True
    _reconcile_transcription_footer(self)


def global_panel_import_start_transcription_progress_update(self, value):
    # Never let a run's bar fall back below the initial "it's working" floor,
    # so an engine that reports 0% for its first few ticks doesn't visually
    # reset to empty after we already showed 5%.
    self.global_panel_import_start_transcription_progress.setValue(
        max(_TRANSCRIPTION_START_PERCENT, int(value)))


def global_panel_import_start_transcription_progress_finish(self):
    # Leave running mode: the idle page (Start button) replaces the running
    # page and the scope row comes back.
    self._transcription_running = False
    _reconcile_transcription_footer(self)


def _populate_asr_addons(self):
    """(Re)build only the add-on tail of the transcription engine combobox
    and stacked widget. Idempotent — safe to call after `providers_changed`.

    Built-in entries (currently none) live at indices 0.._BUILTIN_ASR_COUNT;
    add-ons live AFTER that, so we chop the tail and re-add. Using
    `removeItem` on the underlying QComboBox rather than `clear()`
    preserves built-in entries and their selection state.
    """
    if not hasattr(self, 'global_panel_import_engine_combobox'):
        return  # `load()` hasn't finished yet

    combobox = self.global_panel_import_engine_combobox.combobox
    stack = self.global_panel_import_tabwidget

    previous_selection = combobox.currentText()
    combobox.blockSignals(True)
    try:
        # Drop combobox entries past the built-ins.
        while combobox.count() > _BUILTIN_ASR_COUNT:
            combobox.removeItem(combobox.count() - 1)
        # Take the add-on widgets out of the stacked widget — also past the
        # built-ins. A panel whose provider is still registered as the same
        # object goes back in below: a run it started (its scope, its
        # selection) finishes there. Any add-on registering emits
        # `providers_changed`, so this runs mid-transcription too.
        previous_panels = {}
        while stack.count() > _BUILTIN_ASR_COUNT:
            widget = stack.widget(stack.count() - 1)
            stack.removeWidget(widget)
            previous_panels[widget.property('transcription_engine')] = widget

        # "import" (file import) first, then the video's own closed captions
        # and subtitle tracks, then the real ASR engines by id — the most
        # basic ways to get subtitles in first.
        providers = addons.get_manager().providers_for_task(TASK_ASR_TRANSCRIBE)
        providers.sort(key=lambda p: ({'import': 0, 'captions': 1, 'subtitles': 2, 'screen-text': 3}.get(p.id, 4), p.id))
        # The text on screen is read by an OCR add-on: offered while one is installed.
        screen_text_readable = _screen_text_readable()
        for provider in providers:
            if provider.id in _BUILTIN_ASR_IDS:
                continue
            if provider.id == 'screen-text' and not screen_text_readable:
                continue
            panel = previous_panels.pop(provider.id, None)
            if panel is not None and panel.provider is provider:
                if isinstance(panel, _SubtitleTracksPanel):
                    panel._list(again=True)          # an OCR add-on may have come or gone
                if isinstance(panel, _ScreenTextPanel):
                    panel.translate()                # its name, should another OCR add-on read now
                stack.addWidget(panel)
                combobox.addItem(provider.id)
                continue
            if panel is not None:
                panel.deleteLater()
            if provider.id == 'import':
                panel = _ImportASRPanel(provider)
            elif provider.id == 'captions':
                panel = _CaptionsPanel(provider)
            elif provider.id == 'subtitles':
                panel = _SubtitleTracksPanel(provider)
            elif provider.id == 'screen-text':
                panel = _ScreenTextPanel(provider)
            else:
                panel = _GenericASRPanel(provider)
            panel.transcript_started.connect(lambda: global_panel_import_start_transcription_progress_start(self))
            panel.transcript_progress.connect(lambda value: global_panel_import_start_transcription_progress_update(self, value))
            panel.transcript_finished.connect(lambda: global_panel_import_start_transcription_progress_finish(self))
            stack.addWidget(panel)
            combobox.addItem(provider.id)
        for panel in previous_panels.values():
            panel.deleteLater()

        if previous_selection:
            combobox.setCurrentText(previous_selection)
    finally:
        combobox.blockSignals(False)

    global_panel_import_tabwidget_update(self)


def load(self):
    tab_name = 'import'

    left_panel_import_panel = left_panel.left_panel(
        parent=self,
        tab_name=tab_name,
        update_callback=update,
        translate_callback=translate
    )

    # The panel's 10px padding is carried by this content column instead of
    # the panel layout: the footer band below has to reach both panel edges,
    # and a padded panel layout would inset its hairline and gradient.
    left_panel_import_panel.layout().setContentsMargins(0, 10, 0, 0)
    content = QWidget()
    content_layout = QVBoxLayout(content)
    content_layout.setContentsMargins(10, 0, 10, 0)
    content_layout.setSpacing(left_panel_import_panel.layout().spacing())
    left_panel_import_panel.layout().addWidget(content, 1)

    # NB: the old standalone "Import" button lived here. It is now the
    # built-in ``import`` engine (import_provider) — it shows up in the
    # engine picker below, and its panel (_ImportASRPanel) carries the
    # Import button. See _populate_asr_addons.

    self.global_panel_import_language_combobox = utils.LabeledComboBox()
    # Named in the interface's language, the code as each one's data.
    translation.fill_language_combobox(self.global_panel_import_language_combobox.combobox)
    self.global_panel_import_language_combobox.activated.connect(lambda: global_panel_import_language_combobox_activated(self))
    content_layout.addWidget(self.global_panel_import_language_combobox, 1)

    self.global_panel_import_engine_combobox = utils.LabeledComboBox()
    self.global_panel_import_engine_combobox.setProperty('class', 'button')
    self.global_panel_import_engine_combobox.activated.connect(lambda: global_panel_import_engine_combobox_activated(self))
    content_layout.addWidget(self.global_panel_import_engine_combobox)

    self.global_panel_import_tabwidget = QStackedWidget()

    # No hand-coded ASR panel here today. Every ASR engine arrives through
    # the addons system below via ``_GenericASRPanel``.
    # See ``_BUILTIN_ASR_IDS`` above for the seam where a future ASR
    # engine with a hand-coded panel would slot in.

    # Add-on ASR providers discovered at runtime. When a built-in lands
    # back here, it is NOT churned on rebuild because its panel carries
    # state (API keys, model selection) we'd lose on every
    # `providers_changed` emission; only the add-on tail refreshes.
    _populate_asr_addons(self)

    # Wire add-on registry to the UI. A user installing/uninstalling an
    # ASR add-on at runtime triggers `providers_changed`; we rebuild the
    # add-on portion of the combobox + stacked widget without restarting
    # the app.
    addons.get_manager().providers_changed.connect(lambda: _populate_asr_addons(self))

    # Options area (per-engine ASR settings) — subtle background gradient
    # so it reads as the panel's "content", distinct from the footer below.
    self.global_panel_import_tabwidget.setObjectName('transcription_options_area')
    content_layout.addWidget(self.global_panel_import_tabwidget, 1)

    # --- Bottom footer ----------------------------------------------------
    # The shared scope footer: chip + bar, hairline, action row. It is added
    # to the PANEL, not to the padded content column, so its band spans the
    # panel edge to edge; its rows inset themselves instead. The translation
    # and dubbing panels mount the same footer.

    self.transcription_footer = ScopeFooter('transcription', parent=left_panel_import_panel)
    self.transcription_scope = self.transcription_footer.selector
    self.transcription_footer.changed.connect(lambda: _reconcile_start_button(self))
    self.transcription_footer_divider = self.transcription_footer.divider

    # NB: the three `..._transcription_progress_*` helpers used to be
    # defined here as nested functions. That worked while no ASR
    # provider ever actually emitted `transcript_progress`, but the
    # nested-scope names are invisible to `_populate_asr_addons`, which
    # is module-level and only sees module-level names. When an engine
    # started emitting progress, `connect(... lambda: <nested name>)`
    # crashed with NameError. They now live at module scope.
    self._transcription_running = False

    # The footer's action row has two pages: the Start button (inset) while
    # idle, the progress bar (edge to edge) while a job runs. See
    # ScopeFooter in scope_selector.py.
    self.global_panel_import_start_transcription_button = QPushButton()
    self.global_panel_import_start_transcription_button.setObjectName('transcription_start_button')
    self.global_panel_import_start_transcription_button.clicked.connect(lambda: global_panel_import_start_transcription_button_clicked(self))
    self.transcription_footer.add_action(self.global_panel_import_start_transcription_button, primary=True)

    self.global_panel_import_start_transcription_progress = SlantProgressBar()
    self.global_panel_import_start_transcription_progress.setObjectName('transcription_progress_bar')
    self.global_panel_import_start_transcription_progress.setProperty('class', 'secondary')
    self.global_panel_import_start_transcription_progress.setMaximum(100)
    self.transcription_footer.set_progress_bar(self.global_panel_import_start_transcription_progress)

    left_panel_import_panel.layout().addWidget(self.transcription_footer)

    update(self)

    
def show(self):
    update(self)


def _show_language(self):
    """The language combobox on the project's language."""
    combobox = self.global_panel_import_language_combobox.combobox
    index = combobox.findData(session.SUBTITLE.language)
    combobox.setCurrentIndex(index if index >= 0 else max(0, combobox.findData('en-us')))


def update(self):
    if not session.SUBTITLE.language:
        session.SUBTITLE.language = session.CONFIG.get('transcription', {}).get('language', 'en-us')
    # `source_language` mirrors `language` at transcription time, then is
    # frozen — translation/invert flips `language` but never touches
    # `source_language`. clone_ref uses it to pull the audio-matching
    # transcript as `voice_ref_text`. See clone_ref._resolve_source_language.
    # Not in a project whose subtitles carry translations: inverted before
    # `source_language` was kept, they are the translation, not what is
    # spoken, and clone voices would get a transcript in the wrong language.
    if not session.SUBTITLE.source_language and not clone_ref.has_translations():
        session.SUBTITLE.source_language = session.SUBTITLE.language
    _show_language(self)

    # Restore the previously saved engine selection. There is no
    # default built-in any more — when the user's saved engine isn't in
    # the combobox (uninstalled add-on, or fresh install before any ASR
    # provider is installed), `setCurrentText` silently no-ops and the
    # combobox stays on its current item (or empty if nothing's there).
    self.global_panel_import_engine_combobox.setCurrentText(
        session.CONFIG.get('transcription', {}).get('engine', '')
    )

    # The timeline calls left_panel.update() on every selection change, so
    # refreshing here is what keeps scope "selection" (its times, its hint,
    # and the Start button) in step with what's selected.
    self.transcription_scope.refresh()
    _reconcile_start_button(self)
    global_panel_import_tabwidget_update(self)


def hide(self):
    pass


def global_panel_import_language_combobox_activated(self):
    chosen = self.global_panel_import_language_combobox.combobox.currentData()
    session.SUBTITLE.language = chosen
    # The subtitles are checked in the new language.
    spelling_highlighter.refresh()
    # The user is explicitly declaring what's spoken in the source media,
    # so source_language tracks language here — pre-translation, the two
    # are the same. Stamping unconditionally (vs. setdefault) so that
    # correcting a wrong auto-detected language also corrects
    # source_language; post-translation editors who want to redirect the
    # synthesis language without changing what's on the audio should use
    # the invert-translation flow instead.
    session.SUBTITLE.source_language = chosen
    if not isinstance(session.CONFIG.get('transcription'), dict):
        session.CONFIG['transcription'] = {}
    session.CONFIG['transcription']['language'] = chosen
    global_panel_import_tabwidget_update(self)


def global_panel_import_engine_combobox_activated(self):
    session.CONFIG['transcription']['engine'] = self.global_panel_import_engine_combobox.currentText()
    global_panel_import_tabwidget_update(self)


def global_panel_import_start_transcription_button_clicked(self):
    # Resolve the scope range once, here — the panel's transcript() reads
    # it to slice the audio and offset the returned timestamps.
    scope_range = self.transcription_scope.current_range()
    self._transcription_scope_range = scope_range

    # Scope "selection" transcribes the selected subtitle and writes the
    # text into it, so it needs one — and must never fall through to the
    # whole-media run below, which would replace every subtitle. The Start
    # button is disabled in that state, so this is the belt to its braces
    # (a selection can vanish between the last refresh and the click).
    scope = self.transcription_scope.scope
    self._transcription_scope_target = self.transcription_scope.selected_segment()
    if scope == 'selection' and (self._transcription_scope_target is None or scope_range is None):
        error_dialog = utils.SimpleDialog(self, title=_('transcription_panel.error'))
        error_dialog.content.layout().addWidget(QLabel(_('transcription_panel.scope_selection_empty')))
        error_dialog.reject_button.setVisible(False)
        error_dialog.exec()
        return

    # An engine that can tell up front it has nothing to read (a video with
    # no text subtitle track) says so here, before the subtitles are cleared.
    engine_panel = _current_engine_panel(self)
    can_start = getattr(engine_panel, 'can_start', None)
    if can_start is not None and not can_start():
        return

    # A cloud engine fails mid-job (after the audio is uploaded and the
    # subtitles cleared) when the key is missing or wrong or the balance
    # is empty. Check the account first; start only once it is good.
    if getattr(getattr(engine_panel, 'provider', None), 'uses_subtitld_cloud', False):
        _check_cloud_account(self, lambda: _start_transcription(self, scope_range))
        return
    _start_transcription(self, scope_range)


def _current_engine_panel(self):
    """The options panel of the engine picked in the combobox, or None."""
    engine = self.global_panel_import_engine_combobox.currentText()
    for widget in self.global_panel_import_tabwidget.findChildren(QWidget):
        if widget.property('transcription_engine') == engine:
            return widget
    return None


def _check_cloud_account(self, proceed):
    """Check the Subtitld Cloud account in the background, then `proceed`
    — or explain what is wrong and start nothing.

    Only a definite answer blocks: no key, a rejected key, an empty
    balance, or no connection at all. A cloud build without the account
    endpoint, or a server error on it, lets the job run and speak for
    itself.
    """
    if getattr(self, '_cloud_check', None) is not None:
        return
    from subtitld.interface.cloud_dashboard import _CloudAccountWorker
    from subtitld.modules.addons.builtin import subtitld_cloud_shared as cloud

    button = self.global_panel_import_start_transcription_button
    worker = _CloudAccountWorker(self)
    self._cloud_check = worker
    button.setText(_('transcription_panel.cloud_checking'))
    _reconcile_start_button(self)

    def done(problem):
        self._cloud_check = None
        button.setText(_('transcription_panel.start_transcription'))
        _reconcile_start_button(self)
        messages = {
            'no_key': _('cloud_preflight.no_key').format(url=cloud.read_dashboard_url()),
            'bad_key': _('cloud_preflight.bad_key').format(url=cloud.read_dashboard_url()),
            'no_balance': _('cloud_preflight.no_balance').format(url=cloud.read_topup_url()),
            'network': _('cloud_preflight.network'),
        }
        if problem not in messages:
            proceed()
            return
        dialog = utils.SimpleDialog(self, title=_('transcription_panel.error'))
        dialog.content.layout().addWidget(QLabel(messages[problem]))
        dialog.reject_button.setVisible(False)
        dialog.exec()

    worker.loaded.connect(lambda account: done(cloud.account_problem(account)))
    worker.failed.connect(done)
    worker.finished.connect(worker.deleteLater)
    worker.start()


# What _ask_replace_or_keep() gives: a dialog's own accepted, and one more.
REPLACE_SUBTITLES, KEEP_SUBTITLES = 1, 2


def _ask_replace_or_keep(self):
    """Ask what becomes of the subtitles there are: REPLACE_SUBTITLES,
    KEEP_SUBTITLES (the new ones are added to them), or 0 to not start."""
    dialog = utils.SimpleDialog(self, title=_('transcription_panel.start_transcription'))
    dialog.content.layout().addWidget(QLabel(_('transcription_panel.start_transcription_text')))
    dialog.accept_button.setText(_('transcription_panel.replace_all'))
    keep_button = QPushButton(_('transcription_panel.keep_and_add'))
    keep_button.clicked.connect(lambda: dialog.done(KEEP_SUBTITLES))
    dialog.add_bottom_button(keep_button)
    dialog.exec()
    return dialog.result()


def _start_transcription(self, scope_range):
    """Clear what a whole-media run replaces, then hand the job to the
    selected engine."""
    self._transcription_keeps = False
    if scope_range is None:
        # A whole-media transcription replaces all subtitles, or is added to
        # them: asked when there are some. Marks and titles stay either way.
        if cue_kinds.subtitles(session.SUBTITLE.segments):
            choice = _ask_replace_or_keep(self)
            if choice not in (REPLACE_SUBTITLES, KEEP_SUBTITLES):
                return
            self._transcription_keeps = choice == KEEP_SUBTITLES
        if not self._transcription_keeps:
            session.SUBTITLE.segments = [s for s in session.SUBTITLE.segments if not cue_kinds.is_subtitle(s)]
            self.timeline_widget.update()
    # A scoped (range/selection) run MERGES: it only replaces subtitles
    # inside the range (handled in _on_finished), so no clear / confirm.

    engine_panel = _current_engine_panel(self)
    if engine_panel is not None:
        # The subtitles this run shows as they come, by id: its whole
        # transcript takes their place when it is done.
        engine_panel._added_live = set()
        engine_panel.transcript_callback()
    # Switch to running mode right away so the Start button + ALL row vanish
    # the instant the user clicks — don't wait for the engine's (possibly
    # delayed) transcript_started signal, which re-runs this harmlessly.
    global_panel_import_start_transcription_progress_start(self)


def _label_start_button(self):
    """The Start button says what the engine does: read the video's
    captions or a subtitle track of it, or transcribe."""
    button = getattr(self, 'global_panel_import_start_transcription_button', None)
    if button is not None:
        engine = self.global_panel_import_engine_combobox.currentText()
        if engine == 'captions':
            button.setText(_('import_panel.read_captions'))
        elif engine == 'subtitles':
            button.setText(_('import_panel.read_subtitles'))
        elif engine == 'screen-text':
            button.setText(_('import_panel.screen_text_read'))
        else:
            button.setText(_('transcription_panel.start_transcription'))


def global_panel_import_tabwidget_update(self):
    current_engine = self.global_panel_import_engine_combobox.currentText()
    _label_start_button(self)
    is_import = (current_engine == 'import')
    # The "import" engine drives its action from its own panel button, so
    # the whole bottom footer (scope selector + Start button) is hidden.
    if hasattr(self, 'transcription_footer'):
        self.transcription_footer.setVisible(not is_import)
    # Whenever the footer (re)appears, reconcile the Start-button / progress-bar
    # state from the single running flag so the two can never both show.
    _reconcile_transcription_footer(self)
    for widget in self.global_panel_import_tabwidget.findChildren(QWidget):
        if widget.property('transcription_engine') == current_engine:
            self.global_panel_import_tabwidget.setCurrentWidget(widget)
            widget.update_callback()
            break


def _import_subtitles_from_file(self):
    """Import subtitles from an existing file (SRT, DOCX, TXT, ...) and
    append them to the timeline. `self` is the main window. Driven by the
    built-in "Import from file" engine's panel button (_ImportASRPanel)."""
    supported_import_files = 'Text files' + ' ({})'.format(' '.join('*.{}'.format(fo) for fo in _list_of_supported_import_extensions))
    file_to_open = QFileDialog.getOpenFileName(parent=self, caption='Select the file to import', dir=os.path.expanduser('~'), filter=supported_import_files)[0]
    if file_to_open:
        session.SUBTITLE.segments += file_io.import_file(filename=file_to_open)[0]
        session.SUBTITLE.segments.sort(key=lambda s: s.get('start', 0))
        timeline_widget = getattr(self, 'timeline_widget', None)
        if timeline_widget is not None:
            timeline_widget.update()
        from subtitld.interface import left_panel as _lp
        _lp.update(self)
        session.set_unsaved()


def translate(self):
    self.global_panel_import_language_combobox.setLabel(_('transcription_panel.language'))
    translation.fill_language_combobox(self.global_panel_import_language_combobox.combobox)
    _label_start_button(self)
    self.global_panel_import_engine_combobox.setLabel(_('transcription_panel.engine'))
    if hasattr(self, 'transcription_scope'):
        self.transcription_scope.retranslate()
        _reconcile_start_button(self)
    for widget in self.global_panel_import_tabwidget.findChildren(QWidget):
        if 'translate_callback' in dir(widget):
            widget.translate_callback()

    
