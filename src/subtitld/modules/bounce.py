"""Bounce / render dub speeches to audio or video files, and write the
video out with its subtitles in it: as closed captions (embedded_captions)
or as subtitle tracks of their own (soft_subtitles)."""

import logging
import os
import shutil
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from PySide6.QtCore import Qt, QThread, Signal

from subtitld.modules import session
from subtitld.modules import utils

log = logging.getLogger(__name__)


def _safe_piece(name):
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in str(name)) or 'x'


def _separation_path(kind):
    """Path to the cached <kind>.flac (`background` or `vocals`) for the current video."""
    video_path = session.VIDEO.get('filepath') if isinstance(session.VIDEO, dict) else None
    if not video_path:
        return None
    key = utils.get_cache_key(video_path)
    if not key:
        return None
    path = os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION, f'{key}_{kind}.flac')
    return path if os.path.exists(path) else None


def _background_audio_path():
    return _separation_path('background')


def _vocals_audio_path():
    return _separation_path('vocals')


def _load_audio(path, samplerate):
    """Load audio file, resample to `samplerate`, return (frames, 2) float32."""
    data, sr = sf.read(path, dtype='float32', always_2d=True)
    if data.shape[1] == 1:
        data = np.tile(data, (1, 2))
    if sr != samplerate:
        # Linear resample — cheap and sufficient for dub mixing.
        ratio = samplerate / sr
        out_len = int(round(data.shape[0] * ratio))
        src_idx = np.arange(out_len, dtype=np.float64) / ratio
        i0 = np.floor(src_idx).astype(np.int64)
        i1 = np.minimum(i0 + 1, data.shape[0] - 1)
        frac = (src_idx - i0).astype(np.float32)
        data = (1.0 - frac[:, None]) * data[i0] + frac[:, None] * data[i1]
    return data.astype(np.float32, copy=False)


def _write_audio(path, buffer, samplerate, audio_format):
    """Write `buffer` (frames, 2) to `path`.

    WAV / FLAC → direct soundfile write.
    MP3 → ffmpeg libmp3lame.
    """
    audio_format = audio_format.upper()
    if audio_format in ('WAV', 'FLAC'):
        sf.write(path, buffer, samplerate, subtype='PCM_16' if audio_format == 'WAV' else 'PCM_16')
        return

    if audio_format == 'MP3':
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as tf:
            tmp_wav = tf.name
        try:
            sf.write(tmp_wav, buffer, samplerate, subtype='PCM_16')
            cmd = [
                session.FFMPEG_EXECUTABLE,
                '-hide_banner', '-loglevel', 'error',
                '-y', '-i', tmp_wav,
                '-codec:a', 'libmp3lame', '-qscale:a', '2',
                path,
            ]
            subprocess.run(cmd, startupinfo=session.STARTUPINFO, check=True)
        finally:
            try:
                os.unlink(tmp_wav)
            except Exception:
                pass
        return

    raise ValueError(f'Unsupported audio format: {audio_format}')


def _mux_mp4(video_path, audio_buffer, samplerate, output_path):
    """Copy the video stream from `video_path`, replace audio with AAC-encoded
    version of `audio_buffer`. Original audio/subtitle/data streams are dropped."""
    with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as tf:
        tmp_wav = tf.name
    try:
        sf.write(tmp_wav, audio_buffer, samplerate, subtype='PCM_16')
        cmd = [
            session.FFMPEG_EXECUTABLE,
            '-hide_banner', '-loglevel', 'error',
            '-y',
            '-an',                       # drop audio from the video input entirely
            '-i', video_path,
            '-i', tmp_wav,
            '-map', '0:v:0',             # only video stream from input 0
            '-map', '1:a:0',             # only audio from rendered WAV
            '-sn', '-dn',                # no subtitle, no data streams
            '-c:v', 'copy',
            '-c:a', 'aac', '-b:a', '192k',
            '-shortest',
            output_path,
        ]
        subprocess.run(cmd, startupinfo=session.STARTUPINFO, check=True)
    finally:
        try:
            os.unlink(tmp_wav)
        except Exception:
            pass


def bounce(output_path, audio_format, mode, audio_engine=None,
           include_background=False):
    """Bounce dubs to disk.

    mode: 'mixdown' | 'stems' | 'clips'
    audio_format: 'WAV' | 'FLAC' | 'MP3' | 'MP4'
    """
    audio_format = audio_format.upper()
    samplerate = audio_engine.samplerate if audio_engine else 48000

    if mode == 'clips':
        folder = os.path.splitext(output_path)[0] + '_clips'
        os.makedirs(folder, exist_ok=True)
        for segment in session.SUBTITLE.segments:
            dubs = segment.get('dubbing') or []
            if not dubs:
                continue
            src = dubs[0].get('path')
            if not src or not os.path.isfile(src):
                continue
            base = f'{segment["start"]:.3f}_{_safe_piece(segment.get("speaker", "A"))}.wav'
            shutil.copy(src, os.path.join(folder, base))
        return

    if audio_engine is None:
        raise ValueError('audio_engine is required for non-clip bounce modes')

    # Export must ignore the live playback slider's
    # `dub_separation_gain` (driven by the music/voice-separation
    # slider in playercontrols). That slider is a LISTENING preference
    # — fading dubs out so the user can hear the isolated original
    # vocals — and shouldn't bleed into rendered files. Pin the dub
    # gain to 1.0 for the duration of the export, restore on the way
    # out (return or exception).
    _restore_gain = getattr(audio_engine, 'dub_separation_gain', None)
    _set_gain = getattr(audio_engine, 'set_dub_separation_gain', None)
    _did_override = False
    if callable(_set_gain) and _restore_gain is not None:
        try:
            _set_gain(1.0)
            _did_override = True
        except Exception:
            pass

    try:
        duration = float(session.VIDEO.get('duration', 0.0))
        if duration <= 0.0:
            # Fall back to the latest dub endpoint
            for segment in session.SUBTITLE.segments:
                for dub in segment.get('dubbing') or []:
                    try:
                        duration = max(duration, float(dub.get('start', 0.0)) + float(dub.get('end', 0.0)) - float(dub.get('start', 0.0)))
                    except Exception:
                        pass

        bg_buffer = None
        if include_background:
            bg_path = _background_audio_path()
            if bg_path:
                bg_buffer = _load_audio(bg_path, samplerate)
                log.info('bounce: background from %s (frames=%d, peak=%.3f)', bg_path, len(bg_buffer), float(np.max(np.abs(bg_buffer))))
            else:
                log.warning('bounce: the background was asked for, but none is in the cache')
        else:
            log.info('bounce: no background (not asked for)')

        def _apply_background(buffer):
            if bg_buffer is None:
                return buffer
            length = max(len(buffer), len(bg_buffer))
            padded = np.zeros((length, 2), dtype=np.float32)
            padded[:len(buffer)] += buffer
            padded[:len(bg_buffer)] += bg_buffer
            np.clip(padded, -1.0, 1.0, out=padded)
            return padded

        dub_tracks = list((getattr(audio_engine, 'speaker_tracks', {}) or {}).values())

        if mode in ('background_only', 'vocals_only'):
            src = _background_audio_path() if mode == 'background_only' else _vocals_audio_path()
            if not src:
                raise ValueError(f'No cached audio available for mode {mode}')
            buffer = _load_audio(src, samplerate)
            if audio_format == 'MP4':
                video = session.VIDEO.get('filepath')
                if not video:
                    raise ValueError('No video loaded for MP4 mux')
                _mux_mp4(video, buffer, samplerate, output_path)
            else:
                _write_audio(output_path, buffer, samplerate, audio_format)
            return

        if mode == 'mixdown':
            buffer = audio_engine.render_buffer(start=0.0, end=duration, samplerate=samplerate, tracks=dub_tracks)
            buffer = _apply_background(buffer)
            if audio_format == 'MP4':
                video = session.VIDEO.get('filepath')
                if not video:
                    raise ValueError('No video loaded for MP4 mux')
                _mux_mp4(video, buffer, samplerate, output_path)
            else:
                _write_audio(output_path, buffer, samplerate, audio_format)
            return

        if mode == 'stems':
            stem, ext = os.path.splitext(output_path)
            stem_tracks = getattr(audio_engine, 'speaker_tracks', {}) or {}
            if not stem_tracks:
                # No per-speaker tracks — just write a single mixdown under the stem name.
                buffer = audio_engine.render_buffer(start=0.0, end=duration, samplerate=samplerate, tracks=dub_tracks)
                buffer = _apply_background(buffer)
                _write_audio(output_path, buffer, samplerate, audio_format)
                return
            for speaker_name, track in stem_tracks.items():
                buffer = audio_engine.render_buffer(start=0.0, end=duration, samplerate=samplerate, tracks=[track])
                if include_background:
                    buffer = _apply_background(buffer)
                speaker_path = f'{stem}-{_safe_piece(speaker_name)}{ext}'
                if audio_format == 'MP4':
                    video = session.VIDEO.get('filepath')
                    if not video:
                        raise ValueError('No video loaded for MP4 mux')
                    _mux_mp4(video, buffer, samplerate, speaker_path)
                else:
                    _write_audio(speaker_path, buffer, samplerate, audio_format)
            return

        raise ValueError(f'Unknown bounce mode: {mode}')
    finally:
        if _did_override and callable(_set_gain):
            try:
                _set_gain(_restore_gain)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Async wrapper
# ---------------------------------------------------------------------------
class BounceThread(QThread):
    """Run :func:`bounce` on a background thread so the UI stays responsive
    while ffmpeg muxes / the audio engine renders the mixdown — both
    blocking operations that used to freeze the main loop for
    seconds-to-minutes on long projects.

    Mirrors :class:`file_io.SaveFileThread`'s shape so the caller pattern
    is consistent: spawn → connect ``bounce_finished`` → start → forget.
    The signal carries ``(output_path, success, error_message)``.
    """
    bounce_finished = Signal(str, bool, str)

    def __init__(self, output_path, audio_format, mode,
                 audio_engine=None, include_background=False, parent=None):
        super().__init__(parent)
        self._output_path = output_path
        self._audio_format = audio_format
        self._mode = mode
        # The audio engine lives on the main thread (QObject) but
        # `render_buffer` is read-only from its caches; calling it from
        # the worker is safe under the current implementation. If this
        # ever stops being true, snapshot the rendered buffer on the
        # main thread before kicking off the bounce.
        self._audio_engine = audio_engine
        self._include_background = include_background

    def run(self):
        try:
            bounce(self._output_path, self._audio_format, self._mode,
                   audio_engine=self._audio_engine,
                   include_background=self._include_background)
            self.bounce_finished.emit(self._output_path, True, '')
        except Exception as exc:
            self.bounce_finished.emit(self._output_path, False, str(exc))


# Module-level reference holder so threads aren't garbage-collected
# mid-run. Mirrors the pattern in `file_io._active_save_threads`.
_active_bounce_threads = []


def bounce_async(output_path, audio_format, mode, audio_engine=None,
                 include_background=False, on_done=None, parent=None):
    """Spawn a :class:`BounceThread`, optionally wire
    ``on_done(path, ok, error)``, and keep a reference so the QThread
    survives until ``run()`` returns.

    Returns the thread so the caller can chain extra signal connections
    if needed (progress bars, etc.)."""
    thread = BounceThread(output_path, audio_format, mode,
                          audio_engine=audio_engine,
                          include_background=include_background,
                          parent=parent)

    def _cleanup(path, success, error):
        if on_done is not None:
            on_done(path, success, error)
        if thread in _active_bounce_threads:
            _active_bounce_threads.remove(thread)
        thread.deleteLater()

    thread.bounce_finished.connect(_cleanup, Qt.QueuedConnection)
    _active_bounce_threads.append(thread)
    thread.start()
    return thread


class CaptionsThread(QThread):
    """Write the video out with its subtitles in it as closed captions, off
    the main thread: FFmpeg copies or re-encodes a whole video, which takes
    as long as it takes. Mirrors BounceThread's shape, and its signal
    carries (output_path, success, error_message)."""
    captions_finished = Signal(str, bool, str)
    progressed = Signal(float)                    # 0 to 1, from the exports that know it

    def __init__(self, output_path, container, options=None, parent=None, audio_engine=None):
        super().__init__(parent)
        self._output_path = output_path
        self._container = container
        self._options = dict(options or {})
        self._audio_engine = audio_engine
        self._told = 0.0

    def _progress(self, value):
        """Told on every frame: passed on a hundredth at a time, never back."""
        if value >= self._told + 0.01:
            self._told = value
            self.progressed.emit(value)

    def run(self):
        folder = None
        try:
            from subtitld.modules import burned_video
            video = (session.VIDEO or {}).get('filepath')
            if not video and not burned_video.is_alpha(self._container):
                raise ValueError('No video loaded to write captions into')
            if is_open_video(self._output_path):
                raise ValueError('The export cannot be written over the video that is open')
            sound = None
            if self._options.get('audio') in VIDEO_AUDIO and not burned_video.is_alpha(self._container):
                folder = tempfile.mkdtemp(prefix='subtitld_sound_')
                sound = os.path.join(folder, 'sound.wav')
                bounce(sound, 'WAV', self._options['audio'], audio_engine=self._audio_engine,
                       include_background=bool(self._options.get('audio_background')))
            write_captioned_video(video, self._output_path, self._container, self._options,
                                  session.SUBTITLE.segments, session.VIDEO,
                                  session.SUBTITLE.language or '', sound=sound,
                                  progress=self._progress)
            error = ''
        except Exception as exc:
            error = str(exc) or exc.__class__.__name__
        finally:
            if folder:
                shutil.rmtree(folder, ignore_errors=True)
        self.captions_finished.emit(self._output_path, not error, error)


# What a video export's sound can be besides the video's own: those of
# bounce()'s modes that make one file.
VIDEO_AUDIO = ('mixdown', 'background_only', 'vocals_only')


def _with_sound(video, sound, folder, container, duration=None):
    """`video` written in `folder` with the sound file `sound` in place of
    its own, its picture copied: what the writers that copy a video's sound
    are given. The sound is in a codec the file they write takes."""
    # An MP4's clock is kept by a QuickTime file; Matroska takes the rest.
    quicktime = os.path.splitext(str(video))[1].lower() in ('.mp4', '.mov', '.m4v', '.3gp')
    out = os.path.join(folder, 'video.mov' if quicktime else 'video.mkv')
    codec = {'MXF': ['pcm_s16le'], 'AVI XSUB': ['libmp3lame', '-b:a', '192k']}.get(container, ['aac', '-b:a', '192k'])
    cut = ['-t', f'{duration:.6f}'] if duration else []
    run = subprocess.run([str(session.FFMPEG_EXECUTABLE), '-hide_banner', '-loglevel', 'error', '-y', '-nostdin',
                          '-i', str(video)] + cut + ['-i', str(sound), '-map', '0:v'] +
                         ([] if quicktime else ['-map', '0:t?']) +
                         ['-map', '1:a:0', '-c', 'copy', '-c:a'] + codec + [out],
                         capture_output=True, startupinfo=session.STARTUPINFO, check=False)
    if run.returncode != 0:
        said = (run.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(said[0] if said else 'FFmpeg could not put the sound in the video')
    return out


def write_captioned_video(video, output, container, options, segments, info, language='', layer_segments=None,
                          layer_offset=0.0, sound=None, progress=None):
    """`_write_captioned_video`, and then, where asked, the chapter marks
    as the file's chapters (modules.chapters). `sound`, a sound file, is
    the video's sound in place of its own."""
    from subtitld.modules import burned_video
    folder = None
    try:
        if sound and not burned_video.is_burned(container):
            folder = tempfile.mkdtemp(prefix='subtitld_sound_')
            video = _with_sound(video, sound, folder, container, float(info.get('duration') or 0) or None)
            sound = None
        _write_captioned_video(video, output, container, options, segments, info, language, layer_segments,
                               layer_offset, sound, progress)
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    if (options or {}).get('chapters'):
        from subtitld.modules import chapters
        chapters.embed(output, segments, duration=float(info.get('duration') or 0) or None,
                       ffmpeg=session.FFMPEG_EXECUTABLE, startupinfo=session.STARTUPINFO)


def _write_captioned_video(video, output, container, options, segments, info, language='', layer_segments=None,
                           layer_offset=0.0, sound=None, progress=None):
    """Write `video` out as `output` with `segments` in it: as closed
    captions, or (soft_subtitles) as a track of their own. `info` is what
    is known of the video (session.VIDEO's 'framerate', 'duration', 'width'
    and 'height'); `language`, what the subtitles are in. The export runs
    it on the whole video, and the export dialog's preview on a few seconds
    of it. Burned in, the video layers made (modules.video_layer_export)
    are laid in too (over the video, or on the clear picture), unless the options say not to
    ('video_layers'); `layer_segments` are the project's cues they are
    worked out from, when `segments` are not (the dialog's preview shifts
    them), and `layer_offset` where in the media `video` starts. The
    options' 'subtitles' False leaves the subtitles out, and 'titles' the
    titles (both, when only 'subtitles' is said). `progress`, if any, is told
    how far a burned-in or clear export is, 0 to 1."""
    from subtitld.modules import burned_video, cue_kinds, embedded_captions, export_options, soft_subtitles
    options = dict(options or {})
    if burned_video.is_burned(container):
        layers, layer_colors = None, None
        made = 0.0                    # the part of the work that was making the layers
        media = info.get('filepath')
        if options.get('video_layers', True) and media and info.get('kind') != 'audio':
            from subtitld.modules import video_layer_export, video_layer_render, video_layers
            # The export makes its layers at the video's own size first; the dialog's preview
            # (with `layer_segments`) shows the preview's.
            full = layer_segments is None
            rate = float(info.get('framerate') or 0) or None
            if full:
                if video_layer_render.needs_full(segments or [], media, rate):
                    made = 0.5
                video_layer_render.make_full(segments or [], media, rate,
                                             **({'progress': lambda value: progress(value * made)} if progress else {}))
            layers = video_layer_export.ready_layers(layer_segments if layer_segments is not None else segments or [],
                                                     media, rate=rate, full=full)
            layer_colors = video_layers.picture_colors(media)
        # Titles are burned in with the subtitles; marks and video layers draw no text
        # (modules.cue_kinds).
        with_subtitles = bool(options.get('subtitles', True))
        with_titles = bool(options.get('titles', with_subtitles))
        segments = [segment for segment in segments or [] if cue_kinds.draws_text(segment)
                    and (with_titles if cue_kinds.kind_of(segment) == cue_kinds.TITLE else with_subtitles)]
        # The subtitles in the picture, drawn in a style: over the video, or
        # alone on a clear picture the video's size (or the size asked for).
        alpha = burned_video.is_alpha(container)
        size = (options.get('width'), options.get('height')) if alpha and options.get('width') else \
            (info.get('width'), info.get('height')) if info.get('width') else None
        layer_area = None
        if layers and alpha:
            from subtitld.modules import video_layer_export
            layer_area = video_layer_export.picture_area(size, (info.get('width'), info.get('height')))
        prepared = export_options.prepare(segments, options, clamp=False, keep_timing=True)
        duration = float(info.get('duration') or 0) or None
        # Sound alone: burned over its canvas (modules.canvas), the video made of it.
        still = None
        if not alpha and info.get('kind') == 'audio' and session.SUBTITLE.canvas:
            from subtitld.interface import canvas_picture
            handle, still = tempfile.mkstemp(prefix='subtitld_canvas_', suffix='.png')
            os.close(handle)
            canvas_picture.save_png(session.SUBTITLE.canvas, still, info)
            size = (session.SUBTITLE.canvas['width'], session.SUBTITLE.canvas['height'])
        try:
            burned_video.write_video(output, container, prepared, video=video, size=size,
                                     fps=(options.get('fps') if alpha else None) or info.get('framerate'),
                                     duration=duration, quality=options.get('quality'), style_id=options.get('style'),
                                     codec=options.get('video_codec'), still=still, layers=layers,
                                     layer_colors=layer_colors, layer_offset=layer_offset,
                                     layer_rate=float(info.get('framerate') or 0) or None,
                                     layer_area=layer_area,
                                     subtitles=with_subtitles or with_titles, sound=sound,
                                     progress=(lambda value: progress(made + value * (1.0 - made))) if progress
                                     else None)
        finally:
            if still:
                try:
                    os.remove(still)
                except OSError:
                    pass
        return
    # A track of subtitles, or captions: the subtitles alone.
    segments = cue_kinds.subtitles(segments)
    if soft_subtitles.is_soft(container):
        _write_tracks(video, output, container, options, segments, info, language)
        return
    prepared = export_options.prepare(segments, options)
    # OP-47 asked for in an MXF: the same subtitles as teletext page 888.
    teletext_tracks = [{'segments': prepared, 'language': language}] \
        if options.get('teletext') and container == 'MXF' else None
    embedded_captions.write_video(
        video, output, prepared,
        fps=float(info.get('framerate') or 0),
        duration=float(info.get('duration') or 0),
        container=container,
        codec=options.get('codec') or embedded_captions.DEFAULT_CODEC,
        mode=options.get('caption_mode') or 'pop',
        channel=options.get('caption_channel') or 1,
        speaker_changes=options.get('speakers') == 'voice',
        ffmpeg=session.FFMPEG_EXECUTABLE, startupinfo=session.STARTUPINFO, teletext_tracks=teletext_tracks,
        ffprobe=session.FFPROBE_EXECUTABLE)


def _write_tracks(video, output, container, options, segments, info, original):
    """The video written out with the subtitles as a track of their own
    (soft_subtitles): the project's language, and, when asked, a track
    for each of its translations, each named by its language."""
    from subtitld.modules import export_options, soft_subtitles, subtitle_styles
    names = {code: name for name, code in session.LANGUAGE_DICT_LIST.items()}
    original = str(original or '')
    tracks = [{'segments': export_options.prepare(segments, dict(options, text='original')),
               'language': original, 'title': names.get(original, '')}]
    if options.get('translations'):
        for language in export_options.translation_languages(segments):
            tracks.append({'segments': export_options.prepare(segments, dict(options, text='translation',
                                                                             language=language)),
                           'language': language, 'title': names.get(language, '')})
    soft_subtitles.write_video(
        video, output, tracks, container=container,
        codec=options.get('subtitle_codec'),
        forced=bool(options.get('forced')) and container not in soft_subtitles.UNFORCED,
        width=info.get('width'), height=info.get('height'),
        look='preview', preview=subtitle_styles.preview_look(),
        ffmpeg=session.FFMPEG_EXECUTABLE, startupinfo=session.STARTUPINFO)


def is_open_video(path):
    """Whether `path` is the video that is open: an export written there
    would destroy the picture it is made from."""
    video = (session.VIDEO or {}).get('filepath')
    try:
        return bool(video) and os.path.exists(path) and os.path.samefile(path, video)
    except OSError:
        return False


def captioned_video_async(output_path, container, options=None, on_done=None, parent=None, audio_engine=None,
                          on_progress=None):
    """Spawn a CaptionsThread, wire `on_done(path, ok, error)` and
    `on_progress(0 to 1)`, and keep a reference so the thread survives
    until it is done. `audio_engine` mixes the speeches, where the options'
    'audio' asks for them (VIDEO_AUDIO)."""
    thread = CaptionsThread(output_path, container, options, parent=parent, audio_engine=audio_engine)

    def _cleanup(path, success, error):
        if on_done is not None:
            on_done(path, success, error)
        if thread in _active_bounce_threads:
            _active_bounce_threads.remove(thread)
        thread.deleteLater()

    thread.captions_finished.connect(_cleanup, Qt.QueuedConnection)
    if on_progress is not None:
        thread.progressed.connect(on_progress, Qt.QueuedConnection)
    _active_bounce_threads.append(thread)
    thread.start()
    return thread


def wait_for_bounce_threads():
    """Block until every in-flight bounce thread finishes. Call before
    exit so an export-in-progress doesn't lose its output file when the
    window closes. This thread's events go on meanwhile: an export has the
    video layers made on it (video_layer_render.make_full)."""
    from PySide6.QtCore import QCoreApplication
    for thread in list(_active_bounce_threads):
        try:
            while not thread.wait(50):
                QCoreApplication.processEvents()
        except RuntimeError:
            pass
