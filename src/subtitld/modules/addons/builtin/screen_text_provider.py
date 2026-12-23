"""Built-in "On-screen text" engine.

Text burned into the picture (subtitles, titles, credits, signs), read off
the video's frames into cues (modules.screen_text): OpenCV finds it, the
OCR add-on installed (`ocr.recognize`: Tesseract, PP-OCRv5) reads it. It
sits in the transcription picker as the video's own captions and subtitle
tracks do; the import panel shows it only while an OCR add-on is installed,
with its options (`_ScreenTextPanel`).

`transcribe` takes the video's path, not an audio file's, and options
{'span': [first, last] seconds to scan or None for all of it, 'language':
what the text is read as, and screen_text.DEFAULT_OPTIONS' keys}.
`transcript_finished` gives the cues, `error` says why there are none, and
`cancel` stops it, after which nothing is heard of that run.
"""

from __future__ import annotations

from PySide6.QtCore import QObject

from subtitld.modules.addons.provider import ASRProvider


class ScreenTextProvider(ASRProvider):
    """The text on screen in a video, as cues."""

    PROVIDER_ID = 'screen-text'

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._job = None
        self.last_info = {}

    @property
    def id(self) -> str:  # noqa: A003
        return self.PROVIDER_ID

    @property
    def display_name(self) -> str:
        return 'On-screen text'

    @property
    def is_builtin(self) -> bool:
        return True

    @property
    def languages(self) -> list[str]:
        return []                                    # the OCR add-on's

    @property
    def config_schema(self) -> dict | None:
        return None                                  # the panel offers the options

    def transcribe(self, audio_path: str, language: str, options: dict | None = None) -> None:
        """Scan the video at `audio_path` for text on screen."""
        from subtitld.modules import picture_ocr, screen_text
        self.cancel()
        options = dict(options or {})
        engine = picture_ocr.ocr_provider()
        if engine is None:
            self.error.emit('No OCR add-on is installed to read the text on screen.')
            return
        span = options.pop('span', None)
        language = str(options.pop('language', '') or language or '')
        job = screen_text.ScanJob(audio_path, engine, language, options, span=tuple(span) if span else None)
        job.progress.connect(lambda share, _message: self.progress.emit(share, ''))
        job.finished.connect(lambda cues, info: self._done(job, cues, info))
        job.failed.connect(lambda message: self._failed(job, message))
        self._job = job
        self.transcript_started.emit()
        job.start()

    def _done(self, job, cues, info):
        if job is self._job:
            self._job = None
            self.last_info = info
            self.transcript_finished.emit(cues)

    def _failed(self, job, message):
        if job is self._job:
            self._job = None
            self.error.emit(message)

    def cancel(self) -> None:
        if self._job is not None:
            self._job.cancel()
            self._job = None


_provider_instance: ScreenTextProvider | None = None


def get_provider() -> ScreenTextProvider:
    global _provider_instance
    if _provider_instance is None:
        _provider_instance = ScreenTextProvider()
    return _provider_instance
