"""Generic provider implementations that wrap an `AddonProcess`.

The manager instantiates one of these per discovered add-on. They translate
the high-level provider API (`generate_speeches`, `transcribe`) into protocol
requests and emit the corresponding Qt signals when frames arrive from the
subprocess.

Each subclass is intentionally thin — the heavy lifting lives in
`AddonProcess`. We only do here the per-task semantic adaptation.
"""

from __future__ import annotations

import base64
import logging
import os
import secrets
import shutil
from pathlib import Path
from typing import Any

from collections import deque

from PySide6.QtCore import QObject, Qt, QTimer

from subtitld.modules import cue_kinds
from subtitld.modules import session
from subtitld.modules import markup
from subtitld.modules.addons import languages as _languages
from subtitld.modules.addons import schema as _schema
from subtitld.modules.addons import protocol
from subtitld.modules.addons import registry as _registry
from subtitld.modules.addons.process import AddonProcess, DEFAULT_IDLE_GC_SEC
from subtitld.modules.addons.provider import (
    ASRProvider,
    AudioSeparatorProvider,
    CameraProvider,
    MediaDownloadProvider,
    OCRProvider,
    TASK_ASR_TRANSCRIBE,
    TASK_ASR_ALIGN,
    TASK_ASR_STREAM,
    TASK_AUDIO_SEPARATE,
    TASK_CAMERA_LIST,
    TASK_CAMERA_RECORD,
    TASK_MEDIA_DOWNLOAD,
    TASK_OCR_RECOGNIZE,
    TASK_TTS_SYNTHESIZE,
    TASK_TRANSLATE,
    TASK_VIDEO_LIPSYNC,
    TASK_VIDEO_PATCH,
    TASK_VIDEO_TRACK,
    TTSProvider,
    TranslationProvider,
    VideoLipsyncProvider,
    VideoPatchProvider,
    VideoTrackProvider,
)
from subtitld.modules import audio_stretch
from subtitld.modules.utils import get_cache_key
from subtitld.modules.segment import text_of

log = logging.getLogger(__name__)


def _dubbing_cache_dir() -> Path:
    """Where TTS providers drop generated WAVs. Matches what `EdgeTTSEngine`
    does today so existing playback code stays oblivious to the source."""
    cache_dir = Path(session.PATH_SUBTITLD_USER_CACHE) / 'dubbing'
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def _build_addon_env(addon_id: str, options: dict | None,
                     manifest: dict | None = None) -> dict[str, str]:
    """Overlay per-add-on `Configure` values onto the host's environment so
    the subprocess can read them at startup.

    Convention (already adopted by the reference add-ons, e.g. qwen3-tts):
    addon_id `qwen3-tts` → prefix `QWEN3_TTS_`, key `device` → env var
    `QWEN3_TTS_DEVICE`. The addon entry point reads these with the manifest
    `config_schema` default as fallback, so when the user hasn't edited
    anything the manifest default still applies.

    Why env vars and not request params: most addons load their model once
    at startup (`device`, `model`, `total_steps`...), well before any
    per-request frame arrives. Passing those through env keeps the existing
    addon code shape (`os.environ.get(...)`) and avoids growing the
    protocol with a separate `configure` request.

    Always returns a complete env dict (started from `os.environ`) because
    `subprocess.Popen(env=...)` REPLACES the parent's environment rather
    than extending it — missing PATH/HOME/etc would break the addon's own
    subprocess spawns (ffmpeg, hugging-face hub network calls, etc.).
    """
    env = dict(os.environ)
    _overlay_host_paths(env)
    _overlay_cloud_credentials(env, manifest)
    options = _schema.normalize_options(manifest, options)
    if not options:
        return env
    prefix = addon_id.replace('-', '_').upper() + '_'
    for key, value in options.items():
        if value is None or value == '':
            continue
        env_key = prefix + key.upper()
        if isinstance(value, bool):
            env[env_key] = '1' if value else '0'
        elif isinstance(value, (str, int, float)):
            env[env_key] = str(value)
        # Skip anything else: config_schema currently has no list/dict
        # field types, so this branch is unreachable in practice.
    return env


def _overlay_host_paths(env: dict[str, str]) -> None:
    """Tell add-ons where the host keeps things they need too.

    `SUBTITLD_MODELS_DIR` lets an add-on share the host's model cache (the
    whisper.cpp add-on reuses the multi-GB files the former built-in engine
    downloaded there), `SUBTITLD_TEMP_DIR` gives it a scratch dir the host
    cleans up, and `SUBTITLD_FFMPEG_EXECUTABLE` is the ffmpeg the host ships:
    a frozen Windows/macOS install has no ffmpeg on PATH. Values already in
    the environment win.
    """
    env.setdefault('SUBTITLD_MODELS_DIR', str(session.PATH_SUBTITLD_DATA_MODELS))
    env.setdefault('SUBTITLD_TEMP_DIR', str(session.PATH_TEMP))
    ffmpeg = str(session.FFMPEG_EXECUTABLE or '')
    resolved = ffmpeg if os.path.isfile(ffmpeg) else (shutil.which(ffmpeg) if ffmpeg else None)
    if resolved:
        env.setdefault('SUBTITLD_FFMPEG_EXECUTABLE', resolved)


def _overlay_cloud_credentials(env: dict[str, str], manifest: dict | None) -> None:
    """Export the shared Subtitld Cloud credentials to cloud-backed add-ons.

    The cloud key lives in ONE config slot shared by every cloud-backed
    provider, so a user pastes it once. Add-ons run out-of-process and can't
    read `session.CONFIG`, so the slot has to be handed over as env.

    Gated on the manifest's `uses_subtitld_cloud` flag rather than exported
    to everything: this is the user's billable API key, and a third-party
    add-on has no business receiving it just because it happens to be
    installed. An add-on must ask for it in its manifest, which is visible
    to the user before they install.

    Values already present in the environment win — a developer running with
    `SUBTITLD_CLOUD_BASE_URL` pointed at draft-cloud expects that to hold.
    """
    if not manifest or not manifest.get('uses_subtitld_cloud'):
        return
    # Imported lazily: the shared cloud module pulls in `subtitld` for its
    # User-Agent string, and doing that at module scope here would tangle
    # the import graph for every add-on, cloud-backed or not.
    try:
        from subtitld.modules.addons.builtin import subtitld_cloud_shared as cloud
    except Exception:
        log.warning('could not load the shared cloud config; add-on will need its own key')
        return
    try:
        api_key = cloud.read_api_key()
        base_url = cloud.read_base_url()
    except Exception:
        log.exception('reading the shared cloud config failed')
        return
    if api_key and not env.get('SUBTITLD_CLOUD_API_KEY'):
        env['SUBTITLD_CLOUD_API_KEY'] = api_key
    if base_url and not env.get('SUBTITLD_CLOUD_BASE_URL'):
        env['SUBTITLD_CLOUD_BASE_URL'] = base_url

# How often an add-on's process is checked for having gone idle.
_IDLE_CHECK_MS = 30_000


class _AddonProviderMixin:
    """Shared bits between the per-task provider classes."""

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path):
        self._addon_id = addon_id
        self._manifest = manifest
        self._exe_path = str(exe_path)
        self._process: AddonProcess | None = None
        # An add-on process can hold GBs (a loaded model). One nothing has
        # talked to for this long is stopped; the next request restarts it.
        self._idle_gc_sec = DEFAULT_IDLE_GC_SEC
        self._idle_timer = None
        # Pre-compute the normalized language tag list once: manifests can
        # declare them in arbitrary case (`pt_BR`, `pt-BR`, `PT-br`), and
        # we want a single canonical form for filter matching. Empty list
        # if the manifest predates the schema field.
        raw_langs = manifest.get('languages') or []
        self._languages = [
            n for n in (_languages.normalize(t) for t in raw_langs) if n
        ]

    @property
    def id(self) -> str:  # noqa: A003
        return self._addon_id

    @property
    def display_name(self) -> str:
        return self._manifest.get('display_name', self._addon_id)

    @property
    def is_builtin(self) -> bool:
        return False

    @property
    def uses_subtitld_cloud(self) -> bool:
        """True when the add-on bills against the user's Subtitld Cloud key,
        so the host can check the account before starting a job."""
        return bool(self._manifest.get('uses_subtitld_cloud'))

    @property
    def languages(self) -> list[str]:
        return list(self._languages)

    @property
    def config_schema(self) -> dict | None:
        return self._manifest.get('config_schema')

    def _saved_options(self, options: dict | None) -> dict:
        """The add-on's saved Configure values, overridden by the request's,
        with numeric ones clamped to the schema's range.

        The process only reads its environment at spawn, so a setting changed
        in Configure mid-session never reached it — and an add-on that reads
        its settings from the request alone never saw them at all. Sent with
        every request, the add-on (params before env before default) sees
        the current value.
        """
        merged = dict(_registry.options_for(self._addon_id) or {})
        merged.update(options or {})
        return _schema.normalize_options(self._manifest, merged)

    def _ensure_process(self) -> AddonProcess:
        if self._process is None or not self._process.is_running():
            # Snapshot the user's `Configure` values at spawn time. The
            # process keeps those env vars for its entire lifetime; if the
            # user edits options later, they take effect after the next
            # respawn (idle GC, crash, or explicit toggle). This matches
            # the "addons read options at startup only" note in
            # addons_dialog.py — we deliberately don't auto-restart.
            env = _build_addon_env(
                self._addon_id, _registry.options_for(self._addon_id),
                self._manifest,
            )
            self._process = AddonProcess(
                self._manifest, self._exe_path, env=env
            )
            self._process.start()
            self._watch_idle()
        return self._process

    def _watch_idle(self) -> None:
        if self._idle_timer is None:
            self._idle_timer = QTimer(self)
            self._idle_timer.setInterval(_IDLE_CHECK_MS)
            self._idle_timer.timeout.connect(self._stop_if_idle)
        self._idle_timer.start()

    def _has_queued_work(self) -> bool:
        """Work the provider holds that the process has not been sent yet."""
        return False

    def _stop_if_idle(self) -> None:
        proc = self._process
        if proc is None or not proc.is_running():
            if self._idle_timer is not None:
                self._idle_timer.stop()
            return
        if (proc.is_idle() and not self._has_queued_work()
                and proc.idle_seconds() >= self._idle_gc_sec):
            log.info('%s: idle for %.0f s, stopping its process',
                     self._addon_id, proc.idle_seconds())
            self.shutdown()

    def release_if_idle(self) -> bool:
        """Stop the process now if nothing is waiting on it (it restarts on
        the next request). False when it is busy."""
        proc = self._process
        if proc is None:
            return True
        if self._has_queued_work() or (proc.is_running() and not proc.is_idle()):
            return False
        self.shutdown()
        return True

    def shutdown(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.stop()
        if self._process is not None:
            self._process.shutdown()
            self._process = None

    def health(self) -> dict:
        if self._process is None:
            return {'state': 'stopped'}
        if self._process.is_running():
            return {'state': 'running', 'pid': self._process._proc.pid if self._process._proc else None}
        return {'state': 'crashed'}


class AddonTTSProvider(_AddonProviderMixin, TTSProvider):
    """TTS implementation backed by a subprocess add-on."""

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        TTSProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._voices_cache: list[dict] = list(manifest.get('voices', []) or [])

        # Mirror the EdgeTTSProvider pattern: connect our own outbound
        # signals to a post-process slot that integrates the generated WAV
        # into `session.SUBTITLE` and refreshes the timeline + audio device.
        # Without this the subtitle stays `locked=True` and the dub file
        # is on disk but never attached to the project.
        self.speech_ready.connect(self._on_speech_ready)
        self.speech_error.connect(self._on_speech_error)

        # Serial dispatch queue.
        #
        # The previous implementation fired every request in `text_list`
        # to the addon's stdin in one tight loop. That meant:
        #   * N `AddonRequest` objects alive simultaneously (signal
        #     connections + refs to subtitle dicts), even though the
        #     addon process serializes inference internally and only
        #     works one at a time.
        #   * No back-pressure: a 500-line "generate all" floods stdin,
        #     and the user can't tell the engine to stop after the first
        #     few when something's clearly going wrong.
        #   * Memory grew with batch size for no synthesis-speed benefit.
        #
        # Match the edge-tts shape (sequential within a single worker):
        # `generate_speeches` enqueues, `_drain_next_tts` pops one and
        # sends it, and the result/error of THAT one triggers the next
        # pop. At most one request is in flight at any time. Multiple
        # `generate_speeches` calls just extend the same queue.
        self._tts_queue: deque[tuple[str, dict, str, dict]] = deque()
        self._tts_in_flight: bool = False

    def _has_queued_work(self) -> bool:
        return bool(self._tts_queue) or self._tts_in_flight

    def list_voices(self) -> list[dict]:
        # Most TTS add-ons declare their voices statically in the manifest;
        # nothing dynamic to fetch. Cloud-backed add-ons can override.
        return self._voices_cache

    def shutdown(self) -> None:
        # Drop any queued (not-yet-dispatched) requests. We do NOT emit
        # speech_error for them — at shutdown the slots downstream of
        # speech_error may already be torn down (QApplication going away,
        # session module unloading), and a stray emit could touch dead
        # Qt objects. Items still in the queue had `subtitle['locked']`
        # set by the caller; on next app start the project loads with
        # those flags re-zeroed via the regular load path, so the user
        # doesn't see a frozen-forever locked subtitle.
        self._tts_queue.clear()
        self._tts_in_flight = False
        super().shutdown()

    def generate_speeches(self, text_list: list[dict]) -> None:
        # Pre-compute the per-item request payload up-front so the queue
        # holds finished tuples and `_drain_next_tts` doesn't have to know
        # about the subtitle dict shape. We do NOT call `_ensure_process`
        # here — defer it to drain time so a transient process death
        # between batches doesn't fail-fast the whole queue (each item
        # gets its own _ensure_process attempt).
        cache_dir = _dubbing_cache_dir()
        for subtitle in text_list:
            uid = subtitle.get('uid') or secrets.token_hex(4)
            output_path = str(cache_dir / f'{uid}.wav')

            params = {
                'text': markup.plain(text_of(subtitle)),
                'voice': subtitle.get('voice', ''),
                'language': subtitle.get('language', ''),
                'rate': subtitle.get('rate', 0),
                'pitch': subtitle.get('pitch', 0),
                'output_path': output_path,
            }
            # Per-add-on extras — the voice cloning reference and its
            # transcript, the per-speaker sampler seed, etc. Add-ons that
            # don't know a key ignore it.
            for key in ('voice_ref_audio', 'voice_ref_text', 'seed', 'speaker_emb', 'emotion',
                        'voice_speaker'):
                if key in subtitle:
                    params[key] = subtitle[key]

            self._tts_queue.append((uid, subtitle, output_path, params))

        # Kick the drain if nothing is currently in flight. If we ARE
        # in flight, the chained signal handler will pop the new items
        # on the next pass — calling _drain_next_tts here would be a
        # no-op anyway (the guard rejects it), but skip the dispatch
        # round-trip.
        if not self._tts_in_flight:
            self._drain_next_tts()

    def _drain_next_tts(self) -> None:
        """Pop one queued request and send it to the addon process. The
        request's result/error signals are wired to re-trigger this method
        when the addon is done with that one item — so at most one
        synthesis is in flight at any time.

        Called on the main thread only: either directly from
        `generate_speeches`, or indirectly via the queued result/error
        signals of the previous in-flight request (which Qt dispatches
        on the main thread). No locking needed.
        """
        if self._tts_in_flight:
            # Defensive: shouldn't be reachable today (the only callers
            # gate on this flag), but keeps the invariant explicit.
            return
        if not self._tts_queue:
            return

        uid, subtitle, output_path, params = self._tts_queue.popleft()

        # `_ensure_process` is the one operation that can fail per-item
        # (the addon binary might be missing / crashed / refusing to
        # restart). On failure, emit the error for this item and
        # immediately try the next — same fail-individually semantics
        # the edge-tts thread has for its per-item exceptions.
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.speech_error.emit(uid, subtitle, str(exc))
            # Tail call replaced with singleShot(0) to keep the stack
            # flat across long queues. Identical effect, no recursion
            # depth risk on a batch of N hundred.
            QTimer.singleShot(0, self._drain_next_tts)
            return

        req = proc.request(TASK_TTS_SYNTHESIZE, params)
        self._tts_in_flight = True
        self._wire_synthesis(req, uid, subtitle, output_path)

    def _wire_synthesis(self, req, uid: str, subtitle: dict, output_path: str) -> None:
        # The provider lives on the main thread (parented to QApplication),
        # so the signals will be queued across the reader-thread boundary
        # automatically by Qt.
        #
        # Both handlers MUST flip `_tts_in_flight` back to False and pump
        # the next item, regardless of which path fires. We do the
        # bookkeeping in a single `_advance` helper so the result and
        # error branches can't accidentally drift apart (e.g. an early
        # `return` on the empty-file guard used to skip the next-pump,
        # which would have wedged the queue forever).
        def _advance() -> None:
            self._tts_in_flight = False
            # singleShot(0) instead of a direct call: lets Qt finish
            # dispatching all queued slots connected to this same signal
            # (notably `_on_speech_ready`, which mutates session.SUBTITLE
            # and refreshes the timeline) BEFORE we fire the next
            # synthesis. Keeps the per-item visual feedback ordered.
            QTimer.singleShot(0, self._drain_next_tts)

        def on_result(_data: dict) -> None:
            size = os.path.getsize(output_path) if os.path.isfile(output_path) else 0
            if size <= 0:
                self.speech_error.emit(uid, subtitle, f'{self._addon_id} produced an empty audio file')
            else:
                self.speech_ready.emit(uid, subtitle, output_path)
            _advance()

        def on_error(code: str, message: str) -> None:
            self.speech_error.emit(uid, subtitle, f'[{code}] {message}')
            _advance()

        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    # ---- Host-side post-process callbacks --------------------------------
    # Mirror EdgeTTSProvider._on_speech_ready / _on_speech_error so the
    # generated WAV gets attached to `subtitle['dubbing']`, the subtitle is
    # unlocked, and the timeline/preview audio device pick up the new dub.
    # The only diff vs. the EdgeTTS version is the `engine` field on the
    # dub entry, which is the addon's id (e.g. `'piper-tts'`).
    def _on_speech_ready(self, uid: str, original_subtitle: dict, file_path: str) -> None:
        from PySide6.QtWidgets import QApplication
        size = os.path.getsize(file_path) if os.path.isfile(file_path) else 0
        if size <= 0:
            self._on_speech_error(uid, original_subtitle, f'{self._addon_id} produced an empty audio file')
            return
        # Local engines (Piper, XTTS, ...) ignore `rate` — they always produce
        # the engine's natural speaking speed. We honor subtitld's rate slider
        # by time-stretching the raw output via ffmpeg to a sibling cache file.
        # The raw is preserved (so the user can move the slider freely without
        # re-synthesizing) and the dub entry stores both paths.
        rate = int(original_subtitle.get('rate', 0) or 0)
        rendered_path = str(audio_stretch.stretch_by_rate(Path(file_path), rate))
        for subtitle in cue_kinds.subtitles(session.SUBTITLE.segments):
            if subtitle.get('start') == original_subtitle.get('start'):
                dubs = subtitle.setdefault('dubbing', [])
                inherited_start = dubs[0].get('start', subtitle['start']) if dubs else subtitle['start']
                dubs.insert(0, {
                    'engine': self._addon_id,
                    'path': rendered_path,
                    # `raw_path` is the engine's untouched output. Future stretches
                    # always go back to this so quality doesn't degrade through
                    # repeated re-stretches.
                    'raw_path': file_path,
                    'start': inherited_start,
                    'end': subtitle['end'],
                    'uid': uid,
                    'voice': original_subtitle.get('voice', ''),
                    'rate': rate,
                    # Pitch shifting isn't wired for add-on TTS yet — keep it
                    # explicitly off so saved projects don't carry a stale value.
                    'pitch': 0,
                })
                # Which speaker of a multi-speaker voice, so a regenerate
                # and the dubbing panel both reflect this take.
                if original_subtitle.get('voice_speaker'):
                    dubs[0]['voice_speaker'] = original_subtitle['voice_speaker']
                subtitle['locked'] = False
                # Auto-fit to the subtitle duration if the speaker opted in;
                # keeps the un-stretched original in the dub list. Skipped when
                # the request opted out (a manual-stretch re-render); a regenerated
                # fitted take keeps its stretch (`fit_rate`).
                from subtitld.modules import dub_fit
                dub_fit.maybe_fit_dub(subtitle, original_subtitle.get('fit', True),
                                      original_subtitle.get('fit_rate'))
                break
        for window in QApplication.topLevelWidgets():
            preview = getattr(window, 'preview_panel_player', None)
            timeline_widget = getattr(window, 'timeline_widget', None)
            if preview is None and timeline_widget is None:
                continue
            if preview is not None:
                preview._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
            if timeline_widget is not None:
                # Drain any pending dub-stretching state for this subtitle.
                pending = getattr(timeline_widget, 'dub_stretching', None)
                if pending is not None and pending.get('subtitle', None) is not None:
                    for subtitle in cue_kinds.subtitles(session.SUBTITLE.segments):
                        if subtitle.get('start') == original_subtitle.get('start') and pending['subtitle'] is subtitle:
                            timeline_widget.dub_stretching = None
                            break
                timeline_widget.update()
            session.set_unsaved()
            break

    def _on_speech_error(self, uid: str, original_subtitle: dict, message: str) -> None:
        from PySide6.QtWidgets import QApplication
        log.error('%s: uid=%s %s', self._addon_id, uid, message)
        target_start = original_subtitle.get('start') if isinstance(original_subtitle, dict) else None
        for subtitle in cue_kinds.subtitles(session.SUBTITLE.segments):
            if target_start is not None and subtitle.get('start') == target_start:
                subtitle['locked'] = False
                break
        for window in QApplication.topLevelWidgets():
            timeline_widget = getattr(window, 'timeline_widget', None)
            if timeline_widget is not None:
                timeline_widget.update()

    def stretch(self, subtitle: dict, ratio: float) -> bool:
        """Re-stretch the existing dub for `subtitle` by `ratio`.

        Re-stretches the cached raw WAV with ffmpeg rather than re-running the
        engine. The raw is kept on disk forever (next to the rendered cache
        files), so the user can drag the rate slider back and forth without
        any quality loss or re-synthesis cost. The edge-tts provider now shares
        the same host-side path (see `dub_clip.restretch_active_dub`).

        Returns True if the dub was updated, False if nothing changed (no
        dub yet, ratio out of bounds, or new rate equal to current).
        """
        # Deterministic host-side atempo stretch (shared with edge-tts). It
        # mutates the active dub in place and syncs the single-subclip cache.
        from subtitld.modules import dub_clip
        if not dub_clip.restretch_active_dub(subtitle, ratio):
            return False

        # Mirror the post-process refresh from `_on_speech_ready` so the
        # preview audio device picks up the new file and the timeline redraws.
        from PySide6.QtWidgets import QApplication
        for window in QApplication.topLevelWidgets():
            preview = getattr(window, 'preview_panel_player', None)
            timeline_widget = getattr(window, 'timeline_widget', None)
            if preview is None and timeline_widget is None:
                continue
            if preview is not None:
                preview._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
            if timeline_widget is not None:
                timeline_widget.dub_stretching = None
                timeline_widget.update()
            session.set_unsaved()
            break
        return True


class AddonASRProvider(_AddonProviderMixin, ASRProvider):
    """ASR implementation backed by a subprocess add-on."""

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        ASRProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._active_request = None
        self._partials_buffer: list[dict] = []
        self._stream_request = None
        self._stream_process = None

    def clone(self):
        """A second, independent add-on instance.

        Rebuilds from the same manifest and executable. The subprocess is
        spawned lazily by `_ensure_process`, so an unused clone costs nothing;
        a used one is a genuinely separate add-on process, which is the point —
        its result frames must not reach the panel that owns the shared one.
        """
        return type(self)(self._addon_id, self._manifest, self._exe_path)

    @property
    def tasks(self) -> list[str]:
        """What its manifest says it does of transcribing, streaming and
        aligning: an add-on that only aligns is no transcription engine."""
        declared = self._manifest.get('tasks') or []
        return [task for task in (TASK_ASR_TRANSCRIBE, TASK_ASR_STREAM, TASK_ASR_ALIGN) if task in declared]

    def align(self, audio_path: str, language: str, segments: list, options: dict | None = None) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.align_error.emit(str(exc))
            return
        req = proc.request(TASK_ASR_ALIGN, {
            'audio_path': str(audio_path),
            'language': language,
            'segments': [{'start': float(s.get('start', 0)), 'end': float(s.get('end', 0)), 'text': str(s.get('text') or '')}
                         for s in segments],
            'options': self._saved_options(options),
        })

        def on_result(data: dict) -> None:
            found = data.get('segments') if isinstance(data, dict) else None
            self.aligned.emit(found if isinstance(found, list) else [])

        def on_error(code: str, message: str) -> None:
            self.align_error.emit(f'[{code}] {message}')

        req.progress.connect(lambda value, message: self.progress.emit(value, message), Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def transcribe(self, audio_path: str, language: str, options: dict | None = None) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(str(exc))
            return

        self._partials_buffer = []
        params = {
            'audio_path': str(audio_path),
            'language': language,
            'options': self._saved_options(options),
        }
        req = proc.request(TASK_ASR_TRANSCRIBE, params)
        self._active_request = req

        self.transcript_started.emit()

        def on_progress(value: float, message: str) -> None:
            self.progress.emit(value, message)

        def on_partial(data: dict) -> None:
            # Add-on may emit either {"segment": {...}} or the segment dict directly.
            seg = data.get('segment', data) if isinstance(data, dict) else {}
            if isinstance(seg, dict):
                self._partials_buffer.append(seg)
                self.partial.emit(seg)

        def on_result(data: dict) -> None:
            segments = data.get('segments') if isinstance(data, dict) else None
            if not isinstance(segments, list):
                segments = list(self._partials_buffer)
            self._active_request = None
            self.transcript_finished.emit(segments)

        def on_error(code: str, message: str) -> None:
            self._active_request = None
            self.error.emit(f'[{code}] {message}')

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.partial.connect(on_partial, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self) -> None:
        if self._active_request is None or self._process is None:
            return
        self._process.cancel(self._active_request.id)

    # ---- live streaming (asr.stream) -----------------------------------
    def supports_streaming(self) -> bool:
        return TASK_ASR_STREAM in (self._manifest.get('tasks') or [])

    def stream_start(self, language: str, options: dict | None = None) -> str | None:
        """Open an `asr.stream` session. Audio is fed with `stream_feed`;
        segments come back via `stream_segment(seg, is_final)`; the committed
        list via `stream_finished`; failures via `stream_error`.

        Every event is also emitted tagged with the returned request id. A
        session the host stopped keeps answering (its last sentence is still
        being transcribed) after the next one started; those late answers go
        out tagged only, and never touch the newer session's request."""
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.stream_error.emit(str(exc))
            return None
        self._stream_process = proc
        req = proc.request(TASK_ASR_STREAM, {
            'language': language,
            'options': self._saved_options(options),
            'samplerate': 16000,
        }, timeout=None)
        self._stream_request = req
        sid = str(req.id)

        def current() -> bool:
            return self._stream_request is req

        def on_partial(data: dict) -> None:
            if not isinstance(data, dict):
                return
            final = bool(data.get('final', False))
            seg = {k: v for k, v in data.items() if k != 'final'}
            self.stream_segment_tagged.emit(sid, seg, final)
            if current():
                self.stream_segment.emit(seg, final)

        def on_result(data: dict) -> None:
            segments = data.get('segments') if isinstance(data, dict) else None
            segments = segments if isinstance(segments, list) else []
            self.stream_finished_tagged.emit(sid, segments)
            if current():
                self._stream_request = None
                self.stream_finished.emit(segments)

        def on_error(code: str, message: str) -> None:
            self.stream_error_tagged.emit(sid, f'[{code}] {message}')
            if current():
                self._stream_request = None
                self.stream_error.emit(f'[{code}] {message}')

        req.partial.connect(on_partial, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)
        return sid

    def stream_feed(self, pcm_bytes: bytes) -> None:
        req = self._stream_request
        proc = self._stream_process
        if req is None or proc is None or not pcm_bytes:
            return
        import base64
        b64 = base64.b64encode(pcm_bytes).decode('ascii')
        proc.stream_send(req.id, protocol.make_stream_audio(req.id, b64))

    def stream_stop(self) -> None:
        req = self._stream_request
        proc = self._stream_process
        if req is None or proc is None:
            return
        proc.stream_send(req.id, protocol.make_stream_stop(req.id))


class AddonAudioSeparatorProvider(_AddonProviderMixin, AudioSeparatorProvider):
    """Audio-separator implementation backed by a subprocess add-on.

    The add-on protocol for `audio.separate` is:

        request:
          {input_path, output_dir, options}
        progress:
          {value, message}            # 0..1, free-form message
        result:
          {vocals: <path>, background: <path>}
          # both files must exist and be non-empty by the time the
          # `result` frame lands. The host trusts the paths verbatim
          # and won't second-guess (no validation here).

    `options` is whatever the add-on declares in its manifest
    `config_schema` — for python-audio-separator that's typically a
    `model_filename` string (e.g. `UVR-MDX-NET-Inst_HQ_3.onnx`).
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        AudioSeparatorProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._active_request = None

    def separate(self, input_path: str, output_dir: str,
                 options: dict | None = None) -> None:
        # ------------------------------------------------------------
        # On-disk caching contract.
        #
        # The host (`playercontrols.MusicAudioExtractorThread`) names
        # its separation cache files `<hash>_vocals.flac` and
        # `<hash>_background.flac`, where the hash comes from
        # `utils.get_cache_key(input_path)`. The built-in
        # `ffmpeg-separator` writes those exact filenames, so on
        # project reload the host's three-file fast-path
        # (playercontrols.py:224-236) short-circuits the whole
        # pipeline.
        #
        # The subprocess wrapper, however, names its outputs after the
        # model (`<input>_(Vocals)_Kim_Inst.flac`, etc.). If we passed
        # those paths through verbatim, reload would never hit the
        # host fast-path and every project open would re-run the
        # model — wasting seconds-to-minutes per project on no work.
        #
        # Fix: adopt the same on-disk naming as the built-in. (a)
        # short-circuit when canonical files are already on disk; (b)
        # rename the subprocess outputs into place before emitting
        # `separation_ready`. The host fast-path then works
        # uniformly across all separator providers.
        # ------------------------------------------------------------
        cache_key = get_cache_key(input_path) or 'unkeyed'
        canonical_vocals = os.path.join(
            output_dir, f'{cache_key}_vocals.flac')
        canonical_background = os.path.join(
            output_dir, f'{cache_key}_background.flac')

        if (os.path.exists(canonical_vocals)
                and os.path.exists(canonical_background)):
            # Belt-and-braces: the host's three-file fast-path normally
            # catches this case before we're even called, but a partial
            # cache (missing `_original.flac` only) would route through
            # here. Emit synchronously without spinning up the
            # subprocess.
            self.separation_ready.emit(
                str(input_path), canonical_vocals, canonical_background)
            return

        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.separation_error.emit(str(input_path), str(exc))
            return

        os.makedirs(output_dir, exist_ok=True)
        params = {
            'input_path': str(input_path),
            'output_dir': str(output_dir),
            'options': options or {},
        }
        req = proc.request(TASK_AUDIO_SEPARATE, params)
        self._active_request = req

        def on_progress(value: float, message: str) -> None:
            self.progress.emit(value, message)

        def on_result(data: dict) -> None:
            self._active_request = None
            vocals = ''
            background = ''
            if isinstance(data, dict):
                vocals = str(data.get('vocals', '') or '')
                background = str(data.get('background', '') or '')
            if not vocals:
                self.separation_error.emit(str(input_path),
                    f'{self._addon_id} returned no `vocals` path')
                return

            # Normalize subprocess outputs to the host's canonical
            # filenames so reloads hit the fast-path. `os.replace`
            # is atomic on the same filesystem (which holds here —
            # both source and destination are in `output_dir`). If
            # the rename fails for any reason, fall back to emitting
            # the original paths so the current request still works.
            final_vocals = vocals
            final_background = background
            try:
                if vocals and os.path.exists(vocals):
                    os.replace(vocals, canonical_vocals)
                    final_vocals = canonical_vocals
                if background and os.path.exists(background):
                    os.replace(background, canonical_background)
                    final_background = canonical_background
            except OSError as exc:
                log.warning(
                    'failed to rename %s output into canonical cache slot '
                    '(%s); falling back to raw paths',
                    self._addon_id, exc,
                )

            self.separation_ready.emit(
                str(input_path), final_vocals, final_background)

        def on_error(code: str, message: str) -> None:
            self._active_request = None
            self.separation_error.emit(str(input_path), f'[{code}] {message}')

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self) -> None:
        if self._active_request is None or self._process is None:
            return
        self._process.cancel(self._active_request.id)


class AddonTranslationProvider(_AddonProviderMixin, TranslationProvider):
    """Translation implementation backed by a subprocess add-on. v1+ feature."""

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        TranslationProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)

    @property
    def features(self) -> list[str]:
        features = self._manifest.get('features')
        return [str(name) for name in features] if isinstance(features, list) else []

    def translate(self, request_id: str, text: str, source: str, target: str,
                  options: dict | None = None, hints: dict | None = None) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(request_id, str(exc))
            return

        params = {
            'text': text,
            'source': source,
            'target': target,
            'options': self._saved_options(options),
        }
        # Only what the manifest says the engine uses (TranslationProvider).
        for name in ('glossary', 'context'):
            if name in self.features and (hints or {}).get(name):
                params[name] = hints[name]
        req = proc.request(TASK_TRANSLATE, params)

        def on_result(data: dict) -> None:
            self.translation_ready.emit(request_id, str(data.get('text', '')))

        def on_error(code: str, message: str) -> None:
            self.error.emit(request_id, f'[{code}] {message}')

        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)


class AddonVideoLipsyncProvider(_AddonProviderMixin, VideoLipsyncProvider):
    """Generative lip-sync backed by a subprocess add-on (Wav2Lip, MuseTalk).

    Protocol for ``video.lipsync``::

        request:  {video_path, audio_path, output_path, options}
        progress: {value, message}                 # 0..1
        result:   {output_path: <path>}            # exists + non-empty
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        VideoLipsyncProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._active_request = None

    def lipsync(self, request_id: str, video_path: str, audio_path: str,
                output_path: str, options: dict | None = None) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(request_id, str(exc))
            return

        params = {
            'video_path': str(video_path),
            'audio_path': str(audio_path),
            'output_path': str(output_path),
            'options': options or {},
        }
        req = proc.request(TASK_VIDEO_LIPSYNC, params)
        self._active_request = req

        def on_progress(value: float, message: str) -> None:
            self.progress.emit(request_id, float(value), str(message))

        def on_result(data: dict) -> None:
            self._active_request = None
            out = str(data.get('output_path', '') or '') if isinstance(data, dict) else ''
            if not out:
                self.error.emit(request_id, f'{self._addon_id} returned no output_path')
                return
            self.lipsync_ready.emit(request_id, out)

        def on_error(code: str, message: str) -> None:
            self._active_request = None
            self.error.emit(request_id, f'[{code}] {message}')

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self, request_id: str | None = None) -> None:
        if self._active_request is None or self._process is None:
            return
        self._process.cancel(self._active_request.id)


def _effects_of(manifest: dict) -> list[dict]:
    """The effects a `video.patch` manifest declares, cleaned: each with an
    id (no slash), a name, its settings fields and what it needs."""
    out, seen = [], set()
    for effect in manifest.get('effects') or []:
        if not isinstance(effect, dict):
            continue
        effect_id = str(effect.get('id') or '').strip()
        if not effect_id or '/' in effect_id or effect_id in seen:
            continue
        seen.add(effect_id)
        fields = [field for field in effect.get('settings') or []
                  if isinstance(field, dict) and isinstance(field.get('key'), str) and field['key']]
        out.append({'id': effect_id, 'name': str(effect.get('name') or effect_id), 'settings': fields,
                    'needs_region': bool(effect.get('needs_region', True)),
                    'needs_audio': bool(effect.get('needs_audio', False)),
                    'makes': 'mask' if effect.get('makes') == 'mask' else 'picture',
                    'selection': effect.get('selection') is True})
    return out


class AddonVideoPatchProvider(_AddonProviderMixin, VideoPatchProvider):
    """Video layer effects backed by a subprocess add-on.

    Protocol for ``video.patch`` (VIDEO_LAYERS_PLAN.md)::

        request:  {effect, frames_path, frames_rect: [x, y, w, h],
                   start_frame, end_frame, fps, width, height, colors,
                   region: [x, y, w, h] | null, mask_path | null,
                   audio_path | null, video_path, output_dir, options}
        progress: {value, message}                 # 0..1
        partial:  {patches: [{frame, x, y, w, h, file}], through}   # optional
        result:   {manifest: <output_dir>/patches.json}

    ``frames_path`` is a lossless RGB video (FFV1) of frames start_frame up
    to end_frame (not included), already in the colours the preview shows
    and with the layers below applied, of the area ``frames_rect`` of the
    picture (``width`` x ``height``). Read the picture from it, not from
    ``video_path``. ``patches.json`` is ``{"patches": [{frame, x, y, w, h,
    file}]}``, in the picture's pixels, ``file`` a PNG or WebP with alpha in
    ``output_dir``. A frame with no patch is left as it is.

    ``partial`` lets the preview draw frames while the rest are made: every
    frame before ``through`` is finished, ``patches`` are the ones written
    since the last ``partial`` (their files whole), in the order of the
    frames. patches.json lists them all again. One or so every quarter of a
    second is enough.

    An effect declared ``"selection": true`` works where the layer's
    selection is on each frame: ``mask_path`` is a grey FFV1 video of the
    same area, frame for frame, white where the selection is (its keyed
    region, or the layer's mask), and ``region`` the selection's bounds over
    all the frames. Other effects get ``mask_path`` null.
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        VideoPatchProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._effects = _effects_of(manifest)
        self._requests: dict[str, Any] = {}

    @property
    def effects(self) -> list[dict]:
        return [dict(effect) for effect in self._effects]

    def patch(self, request_id: str, params: dict) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(request_id, str(exc))
            return
        req = proc.request(TASK_VIDEO_PATCH, dict(params))
        self._requests[request_id] = req

        def on_progress(value: float, message: str) -> None:
            self.progress.emit(request_id, float(value), str(message))

        def on_partial(data: dict) -> None:
            patches, through = data.get('patches'), data.get('through')
            if isinstance(patches, list) and isinstance(through, int):
                self.patches_part.emit(request_id, patches, through)

        def on_result(data: dict) -> None:
            self._requests.pop(request_id, None)
            manifest = str(data.get('manifest', '') or '') if isinstance(data, dict) else ''
            if not manifest:
                self.error.emit(request_id, f'{self._addon_id} returned no manifest')
                return
            self.patches_ready.emit(request_id, manifest)

        def on_error(code: str, message: str) -> None:
            self._requests.pop(request_id, None)
            self.error.emit(request_id, f'[{code}] {message}')

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.partial.connect(on_partial, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self, request_id: str | None = None) -> None:
        if self._process is None:
            return
        targets = [self._requests.get(request_id)] if request_id else list(self._requests.values())
        for req in targets:
            if req is not None:
                self._process.cancel(req.id)


TRACKER_KINDS = ('surface', 'object')
TRACKER_SPEEDS = ('fast', 'slow')
# How a tracker reads the frames: a lossless RGB video (FFV1), or every
# frame's pixels one after another, raw: grey levels, a byte a pixel, or
# red, green and blue, three bytes a pixel.
TRACKER_FRAMES = ('ffv1', 'gray', 'rgb')


def _trackers_of(manifest: dict) -> list[dict]:
    """The trackers a `video.track` manifest declares, cleaned: each with an
    id (no slash), a name, a kind, a speed and the frames it reads."""
    out, seen = [], set()
    for tracker in manifest.get('trackers') or []:
        if not isinstance(tracker, dict):
            continue
        tracker_id = str(tracker.get('id') or '').strip()
        if not tracker_id or '/' in tracker_id or tracker_id in seen:
            continue
        seen.add(tracker_id)
        out.append({'id': tracker_id, 'name': str(tracker.get('name') or tracker_id),
                    'kind': tracker.get('kind') if tracker.get('kind') in TRACKER_KINDS else 'object',
                    'speed': tracker.get('speed') if tracker.get('speed') in TRACKER_SPEEDS else 'fast',
                    'frames': tracker.get('frames') if tracker.get('frames') in TRACKER_FRAMES else 'ffv1'})
    return out


def _samples_of(data) -> list:
    """The samples of a partial or a result: [frame, x, y, w, h, confidence]."""
    found = data.get('samples') if isinstance(data, dict) else None
    out = []
    for sample in found if isinstance(found, list) else []:
        if isinstance(sample, (list, tuple)) and len(sample) >= 6:
            try:
                out.append([int(sample[0])] + [float(value) for value in sample[1:6]])
            except (TypeError, ValueError):
                continue
    return out


class AddonVideoTrackProvider(_AddonProviderMixin, VideoTrackProvider):
    """Motion tracking backed by a subprocess add-on.

    Protocol for ``video.track`` (MOTION_TRACKING_PLAN.md)::

        request:  {tracker, frames_path, frames_format, frames_size: [w, h],
                   frames_rect: [x, y, w, h], start_frame, end_frame, reference_frame, fps,
                   width, height, box: [x, y, w, h], options}
        partial:  {samples: [[frame, x, y, w, h, confidence], ...]}
        progress: {value, message}                  # 0..1
        result:   {samples: [[frame, x, y, w, h, confidence], ...]}

    ``frames_path`` holds frames start_frame up to end_frame (not
    included), in the colours the preview shows, of the area
    ``frames_rect`` of the picture (``width`` x ``height``), scaled down to
    ``frames_size`` ([w, h]): they cover ``frames_rect``. As the tracker's
    ``frames`` in the manifest says, and the request's ``frames_format``:
    'ffv1', a lossless RGB video (FFV1); 'gray', every frame's grey
    levels one after another, w x h bytes a frame, rows top to bottom; or
    'rgb', the same with red, green and blue, w x h x 3 bytes a frame. ``reference_frame`` is one of them: ``box`` is on it, and the tracker
    goes forward to the end and back to the start from it. ``box`` and
    every sample are fractions of the whole picture: x, y the box's top
    left in the request, the centre in a sample; w, h its size. A
    confidence of 0 says it was lost there (the sample then keeps the last
    place found). The result has one sample a frame.
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        VideoTrackProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._trackers = _trackers_of(manifest)
        self._requests: dict[str, Any] = {}

    @property
    def trackers(self) -> list[dict]:
        return [dict(tracker) for tracker in self._trackers]

    def track(self, request_id: str, params: dict) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(request_id, str(exc))
            return
        req = proc.request(TASK_VIDEO_TRACK, dict(params))
        self._requests[request_id] = req

        def on_progress(value: float, message: str) -> None:
            self.progress.emit(request_id, float(value), str(message))

        def on_partial(data: dict) -> None:
            found = _samples_of(data)
            if found:
                self.samples.emit(request_id, found)

        def on_result(data: dict) -> None:
            self._requests.pop(request_id, None)
            found = _samples_of(data)
            if not found:
                self.error.emit(request_id, f'{self._addon_id} returned no samples')
                return
            self.tracked.emit(request_id, found)

        def on_error(code: str, message: str) -> None:
            self._requests.pop(request_id, None)
            self.error.emit(request_id, f'[{code}] {message}')

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.partial.connect(on_partial, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self, request_id: str | None = None) -> None:
        if self._process is None:
            return
        targets = [self._requests.get(request_id)] if request_id else list(self._requests.values())
        for req in targets:
            if req is not None:
                self._process.cancel(req.id)


class AddonOCRProvider(_AddonProviderMixin, OCRProvider):
    """Text recognition backed by a subprocess add-on (Tesseract, PP-OCRv5).

    Protocol for ``ocr.recognize``::

        request:  {images: [{id, path}], language, options}   # id: the index
        partial:  {index or id, text, confidence?}             # one per picture
        result:   {texts: [text or {id, text}], confidences?: [...]}

    An add-on that gives no confidence (PP-OCRv5) is taken as sure of its
    text, so only the pictures it reads as nothing are read again.
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        OCRProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._active_request = None

    def recognize(self, image_paths: list[str], language: str, options: dict | None = None) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(str(exc))
            return

        params = {
            'images': [{'id': str(number), 'path': str(path)} for number, path in enumerate(image_paths)],
            'language': language or '',
            'options': self._saved_options(options),
        }
        req = proc.request(TASK_OCR_RECOGNIZE, params)
        self._active_request = req
        count = len(image_paths)

        # Frames of a request cancelled or replaced since are not heard: the
        # provider is shared, and they would land in the next job.
        def on_progress(value: float, message: str) -> None:
            if req is self._active_request:
                self.progress.emit(float(value), str(message))

        def on_partial(data: dict) -> None:
            if req is not self._active_request or not isinstance(data, dict):
                return
            try:
                index = int(data['index'] if 'index' in data else data.get('id'))
            except (TypeError, ValueError):
                return
            if 0 <= index < count:
                confidence = data.get('confidence')
                self.partial.emit(index, str(data.get('text') or ''), 1.0 if confidence is None else float(confidence))

        def on_result(data: dict) -> None:
            if req is not self._active_request:
                return
            self._active_request = None
            texts = data.get('texts') if isinstance(data, dict) else None
            if not isinstance(texts, list) or len(texts) != count:
                self.error.emit(f'{self._addon_id} returned {len(texts or [])} texts for {count} pictures')
                return
            texts = [str((t.get('text') if isinstance(t, dict) else t) or '') for t in texts]
            confidences = data.get('confidences')
            if not isinstance(confidences, list) or len(confidences) != count:
                confidences = [1.0] * count
            self.finished.emit(texts, [float(c or 0.0) for c in confidences])

        def on_error(code: str, message: str) -> None:
            if req is not self._active_request:
                return
            self._active_request = None
            self.error.emit(f'[{code}] {message}')

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.partial.connect(on_partial, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self) -> None:
        req, self._active_request = self._active_request, None
        if req is None or self._process is None:
            return
        self._process.cancel(req.id)


class AddonMediaDownloadProvider(_AddonProviderMixin, MediaDownloadProvider):
    """Videos from web pages, got by a subprocess add-on (yt-dlp).

    Protocol for ``media.download``::

        request:  {url, output_dir, options}
        progress: {value, message}      # value < 0 while the size is unknown
        result:   {path, title?}

    ``path`` is the file it wrote, in ``output_dir``. Once cancelled, the
    add-on removes what it had written; the host has already said so.
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        MediaDownloadProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._active_request = None

    def download(self, url: str, output_dir: str, options: dict | None = None) -> None:
        try:
            proc = self._ensure_process()
        except Exception as exc:
            self.error.emit(protocol.ErrorCode.INTERNAL, str(exc))
            return

        params = {'url': url, 'output_dir': str(output_dir), 'options': self._saved_options(options)}
        req = proc.request(TASK_MEDIA_DOWNLOAD, params)
        self._active_request = req

        # Frames of a request cancelled since are not heard.
        def on_progress(value: float, message: str) -> None:
            if req is self._active_request:
                self.progress.emit(float(value), str(message))

        def on_result(data: dict) -> None:
            if req is not self._active_request:
                return
            self._active_request = None
            path = data.get('path') if isinstance(data, dict) else None
            if not path or not os.path.isfile(path):
                self.error.emit(protocol.ErrorCode.INTERNAL, f'{self._addon_id} wrote no file')
                return
            self.finished.emit(str(path), {'title': str(data.get('title') or '')})

        def on_error(code: str, message: str) -> None:
            if req is not self._active_request:
                return
            self._active_request = None
            self.error.emit(str(code), str(message))

        req.progress.connect(on_progress, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def cancel(self) -> None:
        req, self._active_request = self._active_request, None
        if req is None:
            return
        if self._process is not None:
            self._process.cancel(req.id)
        self.error.emit(protocol.ErrorCode.CANCELLED, 'cancelled')


class AddonCameraProvider(_AddonProviderMixin, CameraProvider):
    """Camera recording backed by a subprocess add-on.

    Protocol. ``camera.list``, with nothing asked::

        result:   {cameras: [{id, name}]}

    ``camera.record``, one at a time::

        request:  {camera, width, height, fps, output_path, preview_width, preview_fps}
        partial:  {live: {width, height, fps}}      # the camera gives pictures
        partial:  {preview: <base64 JPEG>}          # all along
        host:     {type: 'camera.begin', data: {at}}    # then
        host:     {type: 'camera.stop', data: {at}}
        result:   {path, width, height, fps, frames, duration, skipped}

    ``camera`` is an id of the list, '' for the first one; the size and rate
    are what is wished for, and ``live`` says what there is. The camera
    warms up and is seen before anything is recorded. ``at`` is a moment
    (Unix time): the file's first frame is that of ``begin``'s, up to three
    seconds gone by or still to come, as what is being heard is only known
    once the video plays. The file has a steady rate from then to ``stop``'s
    moment, whatever the camera did, and no sound. Cancelled, no file is left.
    """

    def __init__(self, addon_id: str, manifest: dict, exe_path: str | Path,
                 parent: QObject | None = None):
        CameraProvider.__init__(self, parent)
        _AddonProviderMixin.__init__(self, addon_id, manifest, exe_path)
        self._take = None

    def list_cameras(self) -> None:
        try:
            req = self._ensure_process().request(TASK_CAMERA_LIST, {}, timeout=15)
        except Exception as exc:
            log.warning('%s could not list the cameras: %s', self._addon_id, exc)
            self.cameras_found.emit([])
            return

        def on_result(data: dict) -> None:
            found = data.get('cameras') if isinstance(data, dict) else None
            self.cameras_found.emit([
                {'id': str(camera['id']), 'name': str(camera.get('name') or camera['id'])}
                for camera in (found if isinstance(found, list) else [])
                if isinstance(camera, dict) and camera.get('id')])

        def on_error(code: str, message: str) -> None:
            log.warning('%s could not list the cameras: [%s] %s', self._addon_id, code, message)
            self.cameras_found.emit([])

        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def open(self, params: dict) -> None:  # noqa: A003
        self.cancel()
        try:
            req = self._ensure_process().request(TASK_CAMERA_RECORD, dict(params))
        except Exception as exc:
            self.error.emit(protocol.ErrorCode.INTERNAL, str(exc))
            return
        self._take = req

        # Frames of a recording cancelled since are not heard.
        def on_partial(data: dict) -> None:
            if req is not self._take or not isinstance(data, dict):
                return
            if isinstance(data.get('live'), dict):
                self.live.emit(dict(data['live']))
            if isinstance(data.get('preview'), str):
                try:
                    self.preview.emit(base64.b64decode(data['preview']))
                except ValueError:
                    pass

        def on_result(data: dict) -> None:
            if req is not self._take:
                return
            self._take = None
            path = data.get('path') if isinstance(data, dict) else None
            if not path or not os.path.isfile(path):
                self.error.emit(protocol.ErrorCode.INTERNAL, f'{self._addon_id} wrote no file')
                return
            self.recorded.emit(dict(data))

        def on_error(code: str, message: str) -> None:
            if req is not self._take:
                return
            self._take = None
            self.error.emit(str(code), str(message))

        req.partial.connect(on_partial, Qt.QueuedConnection)
        req.result.connect(on_result, Qt.QueuedConnection)
        req.error.connect(on_error, Qt.QueuedConnection)

    def _say(self, step: str, at: float) -> None:
        if self._take is not None and self._process is not None:
            self._process.stream_send(self._take.id, protocol.make_camera_moment(self._take.id, step, at))

    def begin(self, at: float) -> None:
        self._say('begin', at)

    def stop(self, at: float) -> None:
        self._say('stop', at)

    def cancel(self) -> None:
        req, self._take = self._take, None
        if req is not None and self._process is not None:
            self._process.cancel(req.id)
