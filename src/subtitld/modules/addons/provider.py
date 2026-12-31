"""Abstract provider interfaces — the contract every TTS/ASR/translation
backend has to satisfy, regardless of whether it lives in-process (built-ins
like Edge TTS) or out-of-process (subprocess add-ons that
speak the JSON-line protocol from `protocol.py`).

The shapes here are deliberately aligned with the existing `EdgeTTSEngine`
signal layout in `left_panel_dubbing.py` so the rest of the app doesn't need
to be rewritten when we swap a hardcoded engine reference for a provider
lookup. In particular `speech_ready(uid, subtitle, path)` matches verbatim.
"""

from __future__ import annotations

from typing import Any
from PySide6.QtCore import QObject, Signal


# ---------------------------------------------------------------------------
# Capability tasks. Strings are the wire-level identifiers used in both the
# add-on manifest (`tasks: [...]`) and the protocol (`type` field of a request
# frame). Don't rename without bumping `protocol.PROTOCOL_VERSION`.
# ---------------------------------------------------------------------------
TASK_TTS_SYNTHESIZE = 'tts.synthesize'
TASK_ASR_TRANSCRIBE = 'asr.transcribe'
TASK_ASR_STREAM = 'asr.stream'
TASK_ASR_ALIGN = 'asr.align'
TASK_TRANSLATE = 'translate.text'
TASK_AUDIO_SEPARATE = 'audio.separate'
TASK_OCR_RECOGNIZE = 'ocr.recognize'

# Engines in the transcription picker that bring subtitles in from elsewhere
# (a file, the video's own closed captions or subtitle tracks, the text on
# its picture) rather than transcribing audio: never a default engine, nor
# one for recording.
SOURCE_ENGINES = frozenset({'import', 'captions', 'subtitles', 'screen-text'})
TASK_VIDEO_LIPSYNC = 'video.lipsync'
TASK_MEDIA_DOWNLOAD = 'media.download'
TASK_VIDEO_PATCH = 'video.patch'
TASK_VIDEO_TRACK = 'video.track'
TASK_CAMERA_RECORD = 'camera.record'
TASK_CAMERA_LIST = 'camera.list'    # asked of the same add-on, never an add-on's main task


class Provider(QObject):
    """Common provider base.

    Subclasses (`TTSProvider`, `ASRProvider`, ...) add task-specific signals
    and methods. The `id` is what gets stored in saved projects (e.g.
    `subtitle['dubbing'][0]['engine']`) and what the UI uses for combobox
    selection — must be stable across versions.
    """

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)

    # ---- identity -------------------------------------------------------
    @property
    def id(self) -> str:  # noqa: A003 — name mirrors manifest field
        raise NotImplementedError

    @property
    def display_name(self) -> str:
        return self.id

    @property
    def is_builtin(self) -> bool:
        """Built-in providers ship inside the Subtitld binary; external ones
        live under `PATH_SUBTITLD_ADDONS`. The UI uses this to gate the
        Uninstall button."""
        return False

    @property
    def tasks(self) -> list[str]:
        """Wire-level task identifiers this provider can serve."""
        raise NotImplementedError

    @property
    def languages(self) -> list[str]:
        """BCP-47 lowercased tags this provider can produce/consume.

        Used by the AddonsPanel filter row to surface providers matching a
        user-selected language. Empty list means "no language metadata
        declared" — the provider still appears under the "Any" filter.

        Default returns []; built-ins override with a hardcoded list,
        add-on providers read it from the manifest in `AddonProvider.__init__`.
        """
        return []

    @property
    def compute(self) -> str | None:
        """What it runs on, as a manifest's `compute` field says it (see
        `addons.compute`): 'cpu', 'gpu_preferred', 'gpu_required' or
        'remote'. None says nothing, and the add-ons panel shows nothing."""
        return None

    @property
    def accelerators(self) -> list[str]:
        """The graphics cards it can use, as a manifest's `accelerators`."""
        return []

    @property
    def config_schema(self) -> dict | None:
        """Optional declarative schema describing per-instance settings (voice
        defaults, API keys, model selection). When present, the AddonsDialog
        and per-speaker panels render UI from it. `None` means no settings."""
        return None

    # ---- lifecycle ------------------------------------------------------
    def start(self) -> None:
        """Lazy initialisation. For in-process providers this is a no-op; for
        subprocess add-ons it spawns the child and waits for the `hello` ack.
        Calling twice is safe."""

    def shutdown(self) -> None:
        """Tear down resources. Called on app quit."""

    # ---- introspection --------------------------------------------------
    def is_available(self) -> bool:
        """Whether this provider is ready to serve requests right now.

        Default `True`. Providers that need configuration before they can run
        (an API key, a reachable service) override this to reflect that state,
        so UI can offer only the engines that would actually work. It is a
        cheap, synchronous readiness check — no network calls."""
        return True

    def health(self) -> dict:
        """Return a status dict for diagnostics: `{state, last_error?, pid?}`.
        Default is `{'state': 'idle'}`."""
        return {'state': 'idle'}

    def clone(self):
        """Return a fresh, independent instance of this provider.

        Registered providers are singletons shared across panels, and their
        terminal signals are wired to handlers that rewrite the whole project.
        Anything needing private signals (live recording, say) must drive its
        own instance rather than the shared one.

        The default assumes a no-argument constructor, which every built-in
        has. **Subclasses whose constructor takes arguments MUST override
        this** — see `AddonASRProvider.clone`. Calling `type(provider)()` at
        the call site instead, as the recorder used to, silently raised
        TypeError for those subclasses and swallowed it into a fallback that
        returned the SHARED instance — precisely the object cloning exists to
        avoid.
        """
        return type(self)()


class TTSProvider(Provider):
    """Text-to-speech provider.

    Signals
    -------
    speech_ready(uid: str, subtitle: dict, path: str)
        Emitted when one synthesis job finishes successfully. `path` points
        to a WAV file under `PATH_SUBTITLD_USER_CACHE/dubbing/`.
    speech_error(uid: str, subtitle: dict, message: str)
        Emitted on a per-job failure. The provider stays usable — only this
        single subtitle's dub failed.
    voices_updated()
        Emitted when `list_voices()` finishes populating its cache. UI panels
        listen to refresh their voice combobox.
    """

    speech_ready = Signal(str, dict, str)
    speech_error = Signal(str, dict, str)
    voices_updated = Signal()

    @property
    def tasks(self) -> list[str]:
        return [TASK_TTS_SYNTHESIZE]

    # ---- voice catalog --------------------------------------------------
    def list_voices(self) -> list[dict]:
        """Return the currently-known voice list. May be empty until the
        provider has finished its initial fetch (signal `voices_updated`)."""
        return []

    def refresh_voices(self) -> None:
        """Trigger a (possibly async) refresh of `list_voices()`. Default is
        a no-op; cloud providers like Edge TTS override to pull the catalog
        on-demand."""

    # ---- synthesis ------------------------------------------------------
    def generate_speeches(self, text_list: list[dict]) -> None:
        """Kick off TTS for a batch of subtitles. Each item:

            {
                'uid': str,         # caller-allocated, echoed in speech_ready
                'text': str,
                'speaker': str,     # key into session.SPEAKERS for fallbacks
                'start': float, 'end': float,
                'voice': str,       # provider-specific voice id
                'rate': int,        # provider-specific (often -100..+100 %)
                'pitch': int,
                # ... provider-specific extras (e.g. voice_ref_audio for XTTS)
            }

        Implementations MUST emit either `speech_ready` or `speech_error` per
        input item. Order is not guaranteed."""
        raise NotImplementedError

    def stretch(self, subtitle: dict, ratio: float) -> bool:
        """Re-render a subtitle's dub at a different speech rate to fit a new
        visual width. Returns True if a job was actually scheduled (False if
        the ratio is a no-op or the provider doesn't support time-stretching).

        Default implementation is a no-op so providers that lack rate control
        (e.g. naïve TTS engines) just decline silently."""
        return False


class ASRProvider(Provider):
    """Automatic-speech-recognition provider.

    Signals
    -------
    transcript_started()
        Emitted when transcription begins (UI shows a spinner).
    partial(segment: dict)
        Emitted per-segment as soon as one is finalized. Useful for streaming
        the timeline as transcription progresses on long files. Shape:
        `{'start': float, 'end': float, 'text': str}`, and, from an engine
        that knows them, `'words': [{'text', 'start', 'end'}]`: each word
        of the text in order, its times in seconds as the segment's are.
        The host may time the subtitle word by word with them
        (segment.timed_by_words).
    transcript_finished(segments: list)
        Emitted exactly once after the last `partial`. `segments` is the full
        ordered list (caller can ignore individual `partial`s and just use
        this).
    error(message: str)
        Emitted on terminal failure. No `transcript_finished` follows.
    progress(value: float, message: str)
        0..1 progress; multiple emits permitted. `message` is freeform.
    aligned(segments: list)
        For `asr.align`: the segments asked about, in order, each with its
        `words` as above (times from the start of the audio sent). Emitted
        once; `align_error(message)` instead on failure.
    """

    transcript_started = Signal()
    aligned = Signal(list)
    align_error = Signal(str)
    partial = Signal(dict)
    transcript_finished = Signal(list)
    error = Signal(str)
    progress = Signal(float, str)

    # ---- live streaming (asr.stream) -----------------------------------
    # A continuous session the host feeds raw audio to, receiving segments as
    # they are recognised. Distinct from the batch `transcribe` path above.
    stream_segment = Signal(dict, bool)   # (segment, is_final)
    stream_finished = Signal(list)        # committed segments, on stop
    stream_error = Signal(str)
    # The same three, tagged with the id `stream_start` returned. A session
    # that is still finishing when the next one starts reports ONLY through
    # these; the untagged signals always describe the newest session.
    stream_segment_tagged = Signal(str, dict, bool)
    stream_finished_tagged = Signal(str, list)
    stream_error_tagged = Signal(str, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_ASR_TRANSCRIBE]

    def align(self, audio_path: str, language: str, segments: list, options: dict | None = None) -> None:
        """Time the words of text already written against `audio_path`
        (16 kHz mono WAV): `segments` are `{'start', 'end', 'text'}` in
        seconds from its start. Answers with `aligned` or `align_error`."""
        raise NotImplementedError

    def transcribe(self, audio_path: str, language: str, options: dict | None = None) -> None:
        """Start transcription. `audio_path` is host-allocated 16kHz mono WAV
        (host pre-converts before calling). `options` is provider-specific
        (e.g. `{'model': 'small', 'beam_size': 5}` for whisper)."""
        raise NotImplementedError

    def cancel(self) -> None:
        """Best-effort cancellation. Implementations should emit `error` with
        a `cancelled` message if a job was actually aborted."""

    # ---- streaming API (default: unsupported) --------------------------
    def supports_streaming(self) -> bool:
        """True if this provider can serve a live `asr.stream` session. Batch
        engines (whisper.cpp, cloud) return False and the host falls back to
        cutting per-phrase clips through `transcribe`."""
        return False

    def stream_start(self, language: str, options: dict | None = None) -> str | None:
        """Open a live session. Segments arrive via `stream_segment`; the final
        committed list via `stream_finished`; failures via `stream_error`.

        Segment `start`/`end` are seconds from the first fed sample, or both
        0 when the engine cannot tell. Returns the session's id when the
        provider also emits the `*_tagged` signals, else None."""
        raise NotImplementedError

    def stream_feed(self, pcm_bytes: bytes) -> None:
        """Feed a chunk of 16 kHz mono int16 PCM into the open session."""

    def stream_stop(self) -> None:
        """End the session; flush and emit `stream_finished`."""


class AudioSeparatorProvider(Provider):
    """Audio source-separation provider — splits a media file into a
    vocals stem and a background (instrumental) stem.

    Used by the player's music/voice slider, the export-vocals dialog,
    and the clone-ref reference picker (which prefers the isolated
    vocals track when available so XTTS/F5/Qwen3 clone voices aren't
    contaminated by music).

    Two implementations ship by default:
      - `ffmpeg` (built-in) — fast mid/side stereo trick. No model, runs
        on any media in seconds; quality is mediocre on songs with
        center-panned instruments.
      - subprocess add-on `audio-separator` — wraps
        nomadkaraoke/python-audio-separator (UVR, MDX, Demucs models).
        High quality but heavy: model download on first use, GPU-friendly.

    Signals
    -------
    separation_ready(input_path: str, vocals_path: str, background_path: str)
        Emitted exactly once per successful job. Both output paths point
        at FLAC/WAV files the host can map for playback or export.
    separation_error(input_path: str, message: str)
        Emitted on terminal failure. No `separation_ready` follows.
    progress(value: float, message: str)
        0..1 progress; multiple emits permitted.
    """

    separation_ready = Signal(str, str, str)
    separation_error = Signal(str, str)
    progress = Signal(float, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_AUDIO_SEPARATE]

    def separate(self, input_path: str, output_dir: str,
                 options: dict | None = None) -> None:
        """Kick off separation of `input_path`. Output files land under
        `output_dir`; the provider is free to choose the exact filenames
        but MUST report them via `separation_ready`. `options` is
        provider-specific (e.g. `{'model': 'UVR-MDX-NET-Inst_HQ_3'}`)."""
        raise NotImplementedError

    def cancel(self) -> None:
        """Best-effort cancellation. Default is a no-op."""


class OCRProvider(Provider):
    """Text recognition: the text in pictures of subtitles.

    Opening a DVD VobSub or a Blu-ray PGS, or a picture track of a video,
    Subtitld decodes each subtitle into a picture and asks one of these for
    its text (picture_ocr.OCRJob). The pictures are 8-bit grayscale PGM
    files, dark text on a light background, one per subtitle.

    Signals
    -------
    partial(index: int, text: str, confidence: float)
        One picture read: its index in the request, its text ('' when
        nothing could be read) and the engine's confidence, 0-1. In any
        order.
    finished(texts: list, confidences: list)
        Every picture read, in the request's order. Exactly once.
    error(message: str)
        Terminal failure; no `finished` follows.
    progress(value: float, message: str)
        0..1, with a free-form message (a language model downloading).
    """

    partial = Signal(int, str, float)
    finished = Signal(list, list)
    error = Signal(str)
    progress = Signal(float, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_OCR_RECOGNIZE]

    def recognize(self, image_paths: list[str], language: str, options: dict | None = None) -> None:
        """Read the pictures at `image_paths`, subtitles in `language` (a
        BCP-47 tag or a disc's ISO 639 code; '' when unknown)."""
        raise NotImplementedError

    def cancel(self) -> None:
        """Best-effort cancellation; `error` with a cancelled message follows."""


class TranslationProvider(Provider):
    """Translates one subtitle at a time (`translate.text`).

    `hints` may carry what helps a translation, each sent only to an engine
    whose manifest lists it in "features":

    - "glossary": the project's glossary terms in this line,
      [{"source", "found", "targets", "forbidden"?}] (modules/glossary.hints):
      the term, the words as the line has them, the translations to use and
      the words never to use.
    - "context": the subtitles around it, {"previous": "...", "next": "..."}.

    An engine that does not use them leaves them out of its manifest; one
    that does still translates without them (a project with no glossary)."""

    translation_ready = Signal(str, str)  # (request_id, translated_text)
    error = Signal(str, str)              # (request_id, message)

    @property
    def tasks(self) -> list[str]:
        return [TASK_TRANSLATE]

    def translate(self, request_id: str, text: str, source: str, target: str,
                  options: dict | None = None, hints: dict | None = None) -> None:
        raise NotImplementedError

    @property
    def features(self) -> list[str]:
        """Which of `translate`'s hints this engine uses ("glossary", "context")."""
        return []


class VideoLipsyncProvider(Provider):
    """Generative lip-sync: given a video and a (dubbed) audio track, produce a
    new video whose mouth movements match the audio ("visual dubbing").

    A batch/offline task: the add-on reads the whole clip, runs its model,
    and writes the result to ``output_path`` (mirrors ``audio.separate``,
    which also produces a file).

    Signals
    -------
    lipsync_ready(request_id: str, output_path: str)
        Emitted when the synced video is written. ``output_path`` exists and is
        non-empty by the time this fires.
    error(request_id: str, message: str)
        Terminal failure for that request.
    progress(request_id: str, value: float, message: str)
        0..1 progress with a free-form message (model download, per-frame, …).
    """

    lipsync_ready = Signal(str, str)
    error = Signal(str, str)
    progress = Signal(str, float, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_VIDEO_LIPSYNC]

    def lipsync(self, request_id: str, video_path: str, audio_path: str,
                output_path: str, options: dict | None = None) -> None:
        """Kick off lip-sync of ``video_path`` against ``audio_path``, writing
        the synced video to ``output_path``. ``options`` is provider-specific
        (from the manifest ``config_schema``) and may carry a ``face_box`` the
        host detected, quality/model knobs, etc. Report progress and finish
        with ``lipsync_ready`` or ``error``."""
        raise NotImplementedError

    def cancel(self, request_id: str | None = None) -> None:
        """Best-effort cancellation. Default is a no-op."""


class VideoPatchProvider(Provider):
    """The effects of video layers (VIDEO_LAYERS_PLAN.md): given a stretch
    of the picture, write patches (a rectangle and an image with alpha, a
    frame) that change it.

    The effects it offers are in ``effects``: ``[{id, name, settings,
    needs_region, needs_audio, makes, selection}]``, ``settings`` being fields as a
    ``config_schema`` has them.

    Signals
    -------
    patches_ready(request_id: str, manifest_path: str)
        The patches are written; ``manifest_path`` is their patches.json.
    patches_part(request_id: str, patches: list, through: int)
        Every frame before ``through`` is finished; ``patches`` are those
        written since the last time, as in patches.json. Optional.
    error(request_id: str, message: str)
    progress(request_id: str, value: float, message: str)
    """

    patches_ready = Signal(str, str)
    patches_part = Signal(str, list, int)
    error = Signal(str, str)
    progress = Signal(str, float, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_VIDEO_PATCH]

    @property
    def effects(self) -> list[dict]:
        return []

    def patch(self, request_id: str, params: dict) -> None:
        """Make the patches ``params`` asks for (see the add-on protocol in
        ``AddonVideoPatchProvider``); finish with ``patches_ready`` or
        ``error``."""
        raise NotImplementedError

    def cancel(self, request_id: str | None = None) -> None:
        """Best-effort cancellation. Default is a no-op."""


class VideoTrackProvider(Provider):
    """Motion tracking (MOTION_TRACKING_PLAN.md): given a stretch of the
    picture and a box on one of its frames, follow what the box holds
    through the stretch, both ways from that frame.

    The trackers it offers are in ``trackers``: ``[{id, name, kind, speed,
    frames}]``, ``kind`` 'surface' (flat, rigid things) or 'object', ``speed``
    'fast' or 'slow', ``frames`` 'ffv1', 'gray' or 'rgb' (how it reads them).

    Signals
    -------
    samples(request_id: str, samples: list)
        Some samples found so far, ``[frame, x, y, w, h, confidence]`` each,
        in fractions of the picture, for the preview to draw.
    tracked(request_id: str, samples: list)
        All of them, once it is done.
    error(request_id: str, message: str)
    progress(request_id: str, value: float, message: str)
    """

    samples = Signal(str, list)
    tracked = Signal(str, list)
    error = Signal(str, str)
    progress = Signal(str, float, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_VIDEO_TRACK]

    @property
    def trackers(self) -> list[dict]:
        return []

    def track(self, request_id: str, params: dict) -> None:
        """Track what ``params`` asks for (see the add-on protocol in
        ``AddonVideoTrackProvider``); finish with ``tracked`` or ``error``."""
        raise NotImplementedError

    def cancel(self, request_id: str | None = None) -> None:
        """Best-effort cancellation. Default is a no-op."""


class MediaDownloadProvider(Provider):
    """Getting the video a web page shows: a link to a page on YouTube or
    another video website, opened from the start screen (interface/open_url.py).
    A link straight to a video file needs none: Subtitld downloads it itself
    (modules/media_links.py).

    Signals
    -------
    progress(value: float, message: str)
        0..1 (negative while the size isn't known yet), with a free-form
        message.
    finished(path: str, info: dict)
        The video is at `path`; `info` may say its `title`. Exactly once.
    error(code: str, message: str)
        Terminal failure; no `finished` follows. `code` is one of
        protocol.ErrorCode ('unsupported_url' for a page with no video it
        can get, 'cancelled' once cancelled).
    """

    progress = Signal(float, str)
    finished = Signal(str, dict)
    error = Signal(str, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_MEDIA_DOWNLOAD]

    def download(self, url: str, output_dir: str, options: dict | None = None) -> None:
        """Get the video `url` shows into the folder `output_dir`."""
        raise NotImplementedError

    def cancel(self) -> None:
        """Best-effort cancellation; `error` with code 'cancelled' follows."""


class CameraProvider(Provider):
    """Filming with a camera of this computer while the video plays
    (interface/camera_recording.py). One recording at a time.

    Signals
    -------
    cameras_found(cameras: list)
        [{'id', 'name'}], after ``list_cameras``.
    live(size: dict)
        The camera gives pictures ({'width', 'height', 'fps'}); nothing is
        recorded until ``begin``.
    preview(jpeg: bytes)
        What the camera sees, about 15 times a second.
    recorded(take: dict)
        The file: {'path', 'width', 'height', 'fps', 'frames', 'duration', 'skipped'}.
    error(code: str, message: str)
        Terminal failure of the recording; no ``recorded`` follows.
    """

    cameras_found = Signal(list)
    live = Signal(dict)
    preview = Signal(bytes)
    recorded = Signal(dict)
    error = Signal(str, str)

    @property
    def tasks(self) -> list[str]:
        return [TASK_CAMERA_RECORD]

    def list_cameras(self) -> None:
        raise NotImplementedError

    def open(self, params: dict) -> None:  # noqa: A003
        """Open the camera for a recording (see ``AddonCameraProvider``)."""
        raise NotImplementedError

    def begin(self, at: float) -> None:
        """The recording's first frame is the moment ``at`` (time.time())."""
        raise NotImplementedError

    def stop(self, at: float) -> None:
        """The recording ends at the moment ``at``; ``recorded`` follows."""
        raise NotImplementedError

    def cancel(self) -> None:
        """Close the camera and keep nothing; no signal follows."""
