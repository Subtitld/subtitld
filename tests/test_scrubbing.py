"""Scrubbing and drawing the picture (PERFORMANCE.md).

- modules.scrub_copy: the small all-intra copy of a video, made in the
  background, its colours turned as the preview reads the source's; kept
  under a size, the least recently used going first. Made with x264 where
  the FFmpeg in use has it and with MPEG-4 part 2 where it has not (as
  Haiku's): the same frames at the same times, in the same colours.
- interface.scrub_frames: seeks one after another while paused are a scrub:
  the copy's frame of each place, the player sent where the hand rests and
  its exact frame then taking the copy's place; without the copy, one player
  seek at a time. Without OpenCV nothing reads a copy, and none is made.
- interface.video_frames: the player's frames turned into images the size
  drawn, off the GUI thread, by the matrix Qt reads them with. A frame that
  cannot be brought from the GPU is never handed to Qt (which crashes on
  it), and the frame on screen is in memory before the player is sent on.
- The subtitles ahead rendered again only half a second of playhead on.
- cue_kinds' filters read the cues' kind straight, kind_of for anything else.

A real clip (FFmpeg lavfi, untagged 720p, keyframes 5 s apart) in the real
preview, offscreen; no sound device.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself: the venv holds a NON-editable install, and importing that
instead silently tests stale code.
"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
# QMediaPlayer's preview, which the video engine has taken the place of by
# default (modules.video_engine): the old player's scrubbing is what this
# looks inside. The engine's is in test_video_engine_player.py.
os.environ['SUBTITLD_VIDEO_ENGINE'] = '0'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEventLoop, QSize, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import audioengine, cue_kinds, scrub_copy, session
from subtitld.modules.segment import Subtitle
from subtitld.interface import preview_panel, scrub_frames, video_frames

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(seconds, until=lambda: False):
    deadline = time.monotonic() + seconds
    loop = QEventLoop()
    while time.monotonic() < deadline and not until():
        QTimer.singleShot(10, loop.quit)
        loop.exec()


print('cue kinds read straight')
cues = [{'start': 0, 'end': 1}, {'kind': 'mark', 'start': 1}, {'kind': 'title', 'start': 2, 'end': 3},
        {'kind': 'video', 'start': 3, 'end': 4}, {'kind': 'subtitle', 'start': 4, 'end': 5}, {'kind': 'other', 'start': 5, 'end': 6}]
check('subtitles: no kind, "subtitle" and one unknown', [c['start'] for c in cue_kinds.subtitles(cues)], [0, 4, 5])
check('the same as kind_of says', cue_kinds.subtitles(cues), [c for c in cues if cue_kinds.kind_of(c) == cue_kinds.SUBTITLE])
for kind in (cue_kinds.MARK, cue_kinds.TITLE, cue_kinds.VIDEO, cue_kinds.SUBTITLE):
    check(f'of_kind {kind} as kind_of says', cue_kinds.of_kind(cues, kind), [c for c in cues if cue_kinds.kind_of(c) == kind])


class NotADict:
    pass


odd = [NotADict(), {'kind': ['a list'], 'start': 0}, {'kind': 'mark'}]
check('anything else: kind_of decides', len(cue_kinds.subtitles(odd)), 2)
check('None: nothing', cue_kinds.subtitles(None), [])

print()
print('what the copy is made with')
# What `ffmpeg -encoders` prints (lines of FFmpeg 8's), with x264 and without.
LISTING = '''Encoders:
 V..... = Video
 A..... = Audio
 S..... = Subtitle
 .F.... = Frame-level multithreading
 ..S... = Slice-level multithreading
 ...X.. = Codec is experimental
 ....B. = Supports draw_horiz_band
 .....D = Supports direct rendering method 1
 ------
 V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 (codec h264)
 V....D libx264rgb           libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 RGB (codec h264)
 VFS..D mjpeg                MJPEG (Motion JPEG)
 V.S..D mpeg4                MPEG-4 part 2
 V....D libxvid              libxvidcore MPEG-4 part 2 (codec mpeg4)
 V....D libvpx               libvpx VP8 (codec vp8)
 V....D libvpx-vp9           libvpx VP9 (codec vp9)
 A....D aac                  AAC (Advanced Audio Coding)
 S..... ass                  ASS (Advanced SubStation Alpha) subtitle (codec ass)
'''
WITHOUT_X264 = ''.join(line for line in LISTING.splitlines(True) if 'libx264' not in line)
check('the video encoders FFmpeg lists, by name',
      scrub_copy.video_encoders(LISTING), {'libx264', 'libx264rgb', 'mjpeg', 'mpeg4', 'libxvid', 'libvpx', 'libvpx-vp9'})
check('a name, never a word said of another encoder',
      scrub_copy.video_encoders(' V....D libxvid              libxvidcore MPEG-4 part 2 (codec mpeg4)\n'), {'libxvid'})
check('none in nothing', scrub_copy.video_encoders(''), set())
_ffmpeg_in_use, _listing = session.FFMPEG_EXECUTABLE, scrub_copy._listing
asked = []


def chosen(executable, listing):
    """What the copy is made with by `executable`, an FFmpeg that prints `listing`."""
    session.FFMPEG_EXECUTABLE = executable
    scrub_copy._listing = lambda: (asked.append(executable), listing)[1]
    return scrub_copy.encoder()


check('x264 where FFmpeg has it', chosen('ffmpeg-with', LISTING), 'libx264')
check('MPEG-4 part 2 where it has not', chosen('ffmpeg-without', WITHOUT_X264), 'mpeg4')
check('each FFmpeg asked once', ([chosen('ffmpeg-with', LISTING), chosen('ffmpeg-without', WITHOUT_X264),
                                  chosen('ffmpeg-with', LISTING)], asked), (['libx264', 'mpeg4', 'libx264'], ['ffmpeg-with', 'ffmpeg-without']))
asked.clear()
check('one that cannot be asked: x264, as ever', [chosen('ffmpeg-silent', None), chosen('ffmpeg-silent', '')], ['libx264', 'libx264'])
check('  and asked again the next time', (chosen('ffmpeg-silent', WITHOUT_X264), chosen('ffmpeg-silent', None), asked),
      ('mpeg4', 'mpeg4', ['ffmpeg-silent'] * 3))
session.FFMPEG_EXECUTABLE, scrub_copy._listing = _ffmpeg_in_use, _listing
colors = {'matrix': 'bt709', 'range': 'tv'}
with_x264 = scrub_copy.command('in.mp4', 'out.mkv', colors, made_with='libx264')
check('with x264: the command it has always been', with_x264, [
    str(session.FFMPEG_EXECUTABLE), '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-threads', '4', '-i', 'in.mp4',
    '-map', '0:v:0', '-an', '-sn', '-dn',
    '-vf', "scale=-2:'min(360,trunc(ih/2)*2)':in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=tv",
    '-pix_fmt', 'yuv420p', '-colorspace', 'smpte170m', '-color_primaries', 'smpte170m', '-color_trc', 'smpte170m', '-color_range', 'tv',
    '-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'fastdecode', '-crf', '30', '-g', '1', '-x264-params', 'keyint=1:scenecut=0',
    '-threads', '4', 'out.mkv'])
with_mpeg4 = scrub_copy.command('in.mp4', 'out.mkv', colors, made_with='mpeg4')
start = with_x264.index('-c:v')
check('with MPEG-4: the same but for the encoder', (with_mpeg4[:start], with_mpeg4[-3:]), (with_x264[:start], with_x264[-3:]))
encode = with_mpeg4[start:-3]
check('  every frame a keyframe, nothing of x264\'s', (encode[:2], encode[-2:], [word for word in encode if 'x264' in word or word in ('-crf', '-preset', '-tune')]),
      (['-c:v', 'mpeg4'], ['-g', '1'], []))
# A quantiser of 4 at most: above it MPEG-4 rounds a block's mean, and flat
# colours come out shifted. The detail is made coarser by the matrix.
matrix = [int(weight) for weight in encode[encode.index('-intra_matrix') + 1].split(',')]
check('  the mean of each block kept as it is, the detail coarser',
      (int(encode[encode.index('-q:v') + 1]) <= 4, encode[encode.index('-mpeg_quant') + 1], len(matrix), matrix[0], min(matrix[1:]) > 17, max(matrix) <= 255),
      (True, '1', 64, 8, True, True))

ffmpeg = shutil.which('ffmpeg')
if not ffmpeg:
    print('  [SKIP] FFmpeg is not installed: no clip to open')
    print()
    print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
    sys.exit(1 if fails else 0)


def no_device(**_kwargs):
    raise audioengine.sd.PortAudioError('no device in the test')


audioengine.sd.OutputStream = no_device

folder = Path(tempfile.mkdtemp())
clip = folder / 'clip.mp4'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=1280x720:r=25:d=12',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '125', '-pix_fmt', 'yuv420p', str(clip)], check=True)

print()
print('the scrub copy')
check('kept with the proxies', Path(scrub_copy.path_for(str(clip))).parent, Path(session.PATH_SUBTITLD_DATA_PROXY))
check('a copy is not copied again', scrub_copy.is_copy(scrub_copy.path_for(str(clip))), True)
check('none yet', scrub_copy.ready(str(clip)), None)
check('none for a file that is not there', scrub_copy.ready(str(folder / 'gone.mp4')), None)
check('sound alone has none', scrub_copy.ensure(str(clip), kind='audio'), False)
check('nor a file that is not there', scrub_copy.ensure(str(folder / 'gone.mp4')), False)
session.CONFIG['scrub_copies'] = False
check('nor when switched off', scrub_copy.ensure(str(clip)), False)
session.CONFIG['scrub_copies'] = True
check('this FFmpeg has x264', scrub_copy.encoder(), 'libx264')
command = scrub_copy.command(str(clip), 'out.mkv', {'matrix': 'bt709', 'range': 'tv'})
joined = ' '.join(command)
check('every frame a keyframe', '-g 1' in joined and 'keyint=1' in joined, True)
check('turned from the matrix the preview reads into BT.601',
      'in_color_matrix=bt709' in joined and 'out_color_matrix=bt601' in joined and '-colorspace smpte170m' in joined, True)
check('no sound', '-an' in command, True)
made = []
check('made in the background', scrub_copy.ensure(str(clip), done=lambda source, path: made.append((source, path))), True)
check('once: asked again while it is made, not again', scrub_copy.ensure(str(clip)), False)
wait(60, lambda: made)
check('it says so when made', made[:1], [(str(clip), scrub_copy.path_for(str(clip)))])
copy = scrub_copy.ready(str(clip))
check('there', copy is not None and os.path.getsize(copy) > 0, True)
import json


def probed(path):
    """The video of `path`: its stream, and its frames' keyframe flags and times."""
    probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                       'stream=codec_name,height,color_space:frame=key_frame,pts_time', '-of', 'json', path],
                                      capture_output=True, text=True).stdout)
    return (probe['streams'][0], [frame.get('key_frame') for frame in probe['frames']],
            [frame.get('pts_time') for frame in probe['frames']])


stream, keys, times = probed(copy)
check('360 lines, H.264, tagged BT.601', (stream.get('height'), stream.get('codec_name'), stream.get('color_space')), (360, 'h264', 'smpte170m'))
check('every frame a keyframe', (len(keys) >= 299, set(keys)), (True, {1}))
check('no partial file left', [p.name for p in Path(copy).parent.iterdir() if '.part' in p.name], [])

# Pruned the least recently used first, never the one kept.
proxy_folder = Path(session.PATH_SUBTITLD_DATA_PROXY)
old = []
for index in range(3):
    path = proxy_folder / f'old{index}{scrub_copy.SUFFIX}'
    path.write_bytes(b'x' * 1000)
    os.utime(path, (1000 + index, 1000 + index))
    old.append(path)
scrub_copy.prune(keep=copy, limit=os.path.getsize(copy) + 1500)
check('pruned to the limit, oldest first, the one kept kept',
      [path.exists() for path in old] + [os.path.exists(copy)], [False, False, True, True])
old[2].unlink()

print()
print('reading the copy')
got = []
decoder = scrub_frames.Decoder(copy, lambda image, at, asked: got.append((image.size().toTuple(), round(at, 3), asked)))
decoder.size = (640, 360)
decoder.start()
decoder.request(7.33)
wait(5, lambda: got)
check('the frame of the place asked for (7.33 s is frame 183)', got[:1], [((640, 360), 7.32, 7.33)])
got.clear()
decoder.size = (800, 450)
decoder.request(2.0)
wait(5, lambda: got)
check('at the size the preview draws', got[:1], [((800, 450), 2.0, 2.0)])
decoder.stop()

print()
print('with an FFmpeg that has no x264')
if os.name == 'posix':
    import numpy
    # FFmpeg as Haiku's is: x264 is not among its encoders, and asked to
    # encode with it, it fails.
    without = folder / 'ffmpeg-without-x264'
    without.write_text(f'''#!/bin/sh
for arg in "$@"; do
    case "$arg" in
        libx264|libx264rgb) echo "Unknown encoder '$arg'" >&2; exit 1 ;;
        -encoders) "{ffmpeg}" "$@" | grep -v libx264; exit 0 ;;
    esac
done
exec "{ffmpeg}" "$@"
''')
    without.chmod(0o755)
    session.FFMPEG_EXECUTABLE = str(without)
    check('asked, it has MPEG-4 part 2', scrub_copy.encoder(), 'mpeg4')
    as_before = subprocess.run(scrub_copy.command(str(clip), str(folder / 'before.mkv'), made_with='libx264'), capture_output=True)
    check('the copy as it was made before: not made', (as_before.returncode != 0, (folder / 'before.mkv').exists()), (True, False))
    again = folder / 'again.mp4'            # the same video, another file: a copy of its own
    shutil.copy(clip, again)
    made.clear()
    check('the copy made in the background all the same', scrub_copy.ensure(str(again), done=lambda source, path: made.append((source, path))), True)
    wait(60, lambda: made)
    session.FFMPEG_EXECUTABLE = _ffmpeg_in_use
    check('  and said so', made[:1], [(str(again), scrub_copy.path_for(str(again)))])
    fallback = scrub_copy.ready(str(again))
    check('there, where the copies are', fallback is not None and scrub_copy.is_copy(fallback) and os.path.getsize(fallback) > 0, True)
    check('nothing partial left behind', [p.name for p in Path(copy).parent.iterdir() if '.part' in p.name], [])
    if fallback:
        stream, fallback_keys, fallback_times = probed(fallback)
        check('360 lines, MPEG-4 part 2, tagged BT.601',
              (stream.get('height'), stream.get('codec_name'), stream.get('color_space')), (360, 'mpeg4', 'smpte170m'))
        check('every frame a keyframe, as many as x264\'s copy has', (set(fallback_keys), len(fallback_keys)), ({1}, len(keys)))
        check('at the same times', fallback_times == times, True)

        def frames_of(path, places):
            """The frames of `path` at `places`, as the scrubber reads them: (time, pixels) each."""
            read = []

            def take(image, at, asked):
                lines = numpy.frombuffer(image.constBits(), numpy.uint8).reshape(image.height(), image.bytesPerLine())
                read.append((round(at, 3), lines[:, :image.width() * 4].reshape(image.height(), image.width(), 4)[:, :, :3].astype(int)))

            reader = scrub_frames.Decoder(path, take)
            reader.size = (640, 360)
            reader.start()
            for index, seconds in enumerate(places):
                reader.request(seconds)
                wait(5, lambda: len(read) > index)
            reader.stop()
            return read

        def apart(a, b):
            return float(numpy.abs(a - b).mean())

        places = (0.0, 2.0, 7.33, 11.96)
        ours = frames_of(fallback, places)
        check('read as x264\'s copy is: the frame of each place asked for', [at for at, _pixels in ours], [0.0, 2.0, 7.32, 11.96])
        # Around each place, x264's copy: the frame before, the frame there, the frame after.
        theirs = dict(frames_of(copy, [place + step for place in places for step in (-0.04, 0, 0.04) if 0 <= place + step < 12]))
        check('x264\'s frames of those places and around them', sorted(theirs), [0.0, 0.04, 1.96, 2.0, 2.04, 7.28, 7.32, 7.36, 11.92, 11.96])
        check('the same picture: nearer x264\'s frame of that time than the frames around it',
              [all(apart(pixels, theirs[at]) < apart(pixels, theirs[other]) for other in (round(at - 0.04, 3), round(at + 0.04, 3)) if other in theirs)
               for at, pixels in ours], [True] * len(places))
        check('  and near it (the two encoders\' own loss: under 4 levels a pixel)', all(apart(pixels, theirs[at]) < 4 for at, pixels in ours), True)

        def bars(pixels):
            """The colours of the pattern's six bars, each the mean of a flat patch at its foot."""
            return [tuple(pixels[335:355, x - 15:x + 15].reshape(-1, 3).mean(axis=0)) for x in (53, 160, 267, 373, 480, 587)]

        check('the same colours (flat patches of the six bars, within 2)',
              [all(max(abs(c - d) for c, d in zip(mine, yours)) <= 2 for mine, yours in zip(bars(pixels), bars(theirs[at])))
               for at, pixels in ours if at in (0.0, 7.32)], [True, True])
else:
    print('  [SKIP] the stand-in for an FFmpeg with no x264 is a shell script')

print()
print('the picture turned as Qt reads it')


def frame_of(y, u, v, space, height, pixel=QVideoFrameFormat.Format_NV12, full=False):
    """A frame of one colour, (y, u, v), `height` lines high."""
    fmt = QVideoFrameFormat(QSize(64, height), pixel)
    fmt.setColorSpace(space)
    fmt.setColorRange(QVideoFrameFormat.ColorRange_Full if full else QVideoFrameFormat.ColorRange_Video)
    frame = QVideoFrame(fmt)
    frame.map(QVideoFrame.WriteOnly)
    import numpy
    numpy.frombuffer(frame.bits(0), numpy.uint8)[:] = y
    if pixel == QVideoFrameFormat.Format_NV12:
        chroma = numpy.frombuffer(frame.bits(1), numpy.uint8).reshape(-1, 2)
        chroma[:, 0], chroma[:, 1] = u, v
    else:
        numpy.frombuffer(frame.bits(1), numpy.uint8)[:] = u
        numpy.frombuffer(frame.bits(2), numpy.uint8)[:] = v
    frame.unmap()
    return frame


def rgb(image, x=10, y=10):
    return QColor(image.pixel(x, y)).getRgb()[:3]


def by_formula(y, u, v, name, full):
    """(R, G, B) of (y, u, v) by the matrix `name`, as a GPU turns it."""
    kr, kb = video_frames._MATRICES[name]
    kg = 1 - kr - kb
    k, kc, y0 = (1, 1, 0) if full else (255 / 219, 255 / 224, 16)
    y, u, v = (y - y0) * k, (u - 128) * kc, (v - 128) * kc
    return tuple(int(max(0, min(255, round(c)))) for c in
                 (y + 2 * (1 - kr) * v, y - 2 * kb * (1 - kb) / kg * u - 2 * kr * (1 - kr) / kg * v, y + 2 * (1 - kb) * u))


def near(a, b):
    return max(abs(x - y) for x, y in zip(a, b)) <= 2


if video_frames.available():
    # By the tags, as Qt on a GPU turns them (seen on the real window).
    for space, height, name, matrix in ((QVideoFrameFormat.ColorSpace_BT601, 480, 'BT.601', 'bt601'),
                                        (QVideoFrameFormat.ColorSpace_BT709, 720, 'BT.709', 'bt709'),
                                        (QVideoFrameFormat.ColorSpace_Undefined, 720, 'untagged HD', 'bt709'),
                                        (QVideoFrameFormat.ColorSpace_Undefined, 480, 'untagged SD', 'bt601'),
                                        (QVideoFrameFormat.ColorSpace_BT2020, 720, 'BT.2020', 'bt2020')):
        for pixel in (QVideoFrameFormat.Format_NV12, QVideoFrameFormat.Format_YUV420P):
            frame = frame_of(120, 90, 200, space, height, pixel)
            image, _array = video_frames.convert(frame, (32, height // 2))
            check(f'{name}, {pixel.name}: by its matrix (within 2)', near(rgb(image), by_formula(120, 90, 200, matrix, False)), True)
    frame = frame_of(120, 90, 200, QVideoFrameFormat.ColorSpace_BT709, 720, full=True)
    image, _array = video_frames.convert(frame, (32, 360))
    check('full range (within 2)', near(rgb(image), by_formula(120, 90, 200, 'bt709', True)), True)
    # Without a GPU (as here, offscreen) Qt turns every frame by BT.601
    # limited: asked, it says so, and the frames are turned so.
    qt = rgb(frame.toImage())
    reads = video_frames.qt_reads_tags()
    check('Qt here: by the tags or by BT.601 limited, as it does', reads, near(qt, by_formula(120, 90, 200, 'bt709', True)))
    image, _array = video_frames.convert(frame, (32, 360), by_tags=reads)
    check('  turned as Qt turns it here (within 2)', near(rgb(image), qt), True)
    check('the size asked for, four bytes a pixel', (image.size().toTuple(), image.format()), ((32, 360), QImage.Format_RGB32))
    turned = frame_of(120, 90, 200, QVideoFrameFormat.ColorSpace_BT709, 720)
    turned.setMirrored(True)
    check('a mirrored frame: left to Qt', video_frames.convert(turned, (32, 360)), None)
    other = QVideoFrame(QVideoFrameFormat(QSize(64, 64), QVideoFrameFormat.Format_ARGB8888))
    check('a frame of another pixel format: left to Qt', video_frames.convert(other, (32, 32)), None)
else:
    print('  [SKIP] OpenCV is not installed')

print()
print('a frame that cannot be brought from the GPU')


class Refused(QVideoFrame):
    """A hardware frame FFmpeg would not bring into memory, as Qt 6.11
    leaves it: the first map says no, every one after says yes with planes
    that are not there. Qt crashes making its image, so nothing may ask."""

    def __init__(self):
        super().__init__(QVideoFrameFormat(QSize(64, 64), QVideoFrameFormat.Format_NV12))
        self.maps = self.images = 0

    def map(self, mode):
        self.maps += 1
        return self.maps > 1

    def unmap(self):
        pass

    def bytesPerLine(self, plane):
        return 0

    def bits(self, plane):
        return None

    def toImage(self):
        self.images += 1
        return QImage()


good = QVideoFrame(QVideoFrameFormat(QSize(64, 64), QVideoFrameFormat.Format_NV12))
check('a frame in memory can be read, asked twice', (video_frames.fetch(good), video_frames.fetch(good)), (True, True))
check('its image is Qt\'s', video_frames.image(good).size().toTuple(), (64, 64))
check('no frame cannot', (video_frames.fetch(None), video_frames.image(None)), (False, None))
refused = Refused()
check('one refused cannot', video_frames.fetch(refused), False)
check('nor asked again, when Qt says yes and hands out nothing', (video_frames.fetch(refused), refused.maps), (False, 2))
check('Qt is not asked for its image', (video_frames.image(refused), refused.images), (None, 0))
if video_frames.available():
    for name, frame in (('the first time it is mapped', Refused()), ('and after', refused)):
        try:
            got = video_frames.convert(frame, (32, 32))
        except video_frames.Unreadable:
            got = 'unreadable'
        check(f'not turned into a picture either: {name}', got, 'unreadable')
    scaler = video_frames.Scaler()
    scaler.resize(32, 32)
    scaler.submit(good)
    wait(3, lambda: scaler.image is not None)
    check('a frame made', scaler.image is not None, True)
    for frame in (Refused(), refused):
        scaler.submit(frame)
        wait(1, lambda: scaler._wanted is None)
        wait(0.1)
        check('one refused after it: the frame before stays drawn', scaler.image is not None, True)
    scaler.image = None
    scaler.submit(frame_of(60, 90, 200, QVideoFrameFormat.ColorSpace_BT709, 64))
    wait(3, lambda: scaler.image is not None)
    check('and the next frame is made', scaler.image is not None, True)
    scaler.stop()

print()
print('the preview')
session.SUBTITLE = Subtitle({'segments': [{'start': i * 0.5, 'end': i * 0.5 + 0.4, 'text': f'line {i}'} for i in range(24)],
                             'selected': None, 'position': 0.0})
session.VIDEO = {'filepath': str(clip), 'duration': 12.0, 'framerate': 25}
player = preview_panel.PlayerWidget()
player.resize(640, 360)
player.show()
frames = []
player._graphics_video_item.videoSink().videoFrameChanged.connect(
    lambda frame: frame.isValid() and frames.append(round(frame.startTime() / 1e6, 3)))
player.loadfile(str(clip))
wait(10, lambda: frames)
scrubber = player._scrubber
check('the copy, made already, is read', scrubber.source, copy)
wait(1)
sent = []
_set = player._media_player.setPosition


def noting(ms):
    sent.append(ms)
    _set(ms)


player._media_player.setPosition = noting

print(' a scrub')
player.seek(3.0)                         # a click: the player goes there
check('  the first seek goes to the player', sent, [3000])
check('  not a scrub yet', scrubber.active(), False)
for at in (3.5, 4.0, 4.5, 5.0, 5.5, 6.0):
    player.seek(at)
check('  seeks one after another: a scrub', scrubber.active(), True)
check('  the player is left alone meanwhile', sent, [3000])
check('  the playhead where the hand is', session.SUBTITLE.position, 6.0)
wait(2, lambda: scrubber.image is not None and scrubber.time == 6.0)
check('  the copy\'s frame of where it is', (scrubber.image is not None, scrubber.time), (True, 6.0))
check('  the subtitles go with that frame', player._picture_time(), 6.0)
wait(3, lambda: not scrubber.active() and scrubber.image is None)
check('  at rest, the player sent there', sent[-1], 6000)
# The player shows the frame under the place: 6.0 s, or the one ending there.
check('  and its frame takes the copy\'s place', (scrubber.image, abs(frames[-1] - 6.0) <= 0.041), (None, True))

print(' played straight from a scrub')
sent.clear()
player.seek(7.0)
player.seek(7.5)
check('  scrubbing', scrubber.active(), True)
player.play()
check('  the player goes where the playhead is before it plays', sent[-1:], [7500])
check('  no scrub left', scrubber.active(), False)
player.pause()
wait(0.5)

print(' without OpenCV')
# A platform's package may leave OpenCV out (test_optional_packages.py):
# without it nothing here reads a copy. What the scrubber asks to have made
# is noted, and nothing made (no FFmpeg behind the checks that follow).
_cv2, _ensure = scrub_frames.cv2, scrub_copy.ensure
wanted = []
scrub_copy.ensure = lambda source, **more: bool(wanted.append(source))
unread = str(folder / 'unread.mp4')         # a video with no copy
scrub_frames.cv2 = None
scrubber.set_media(unread)
check('  no copy is asked for', (wanted, scrubber.source), ([], None))
scrubber.set_media(str(clip))
check('  nor is the one made already read', (wanted, scrubber.source, scrubber.decoder), ([], None, None))
# The video engine reads the copy itself: there it is made all the same.
scrubber.engine, _told = True, scrubber._tell_engine
scrubber._tell_engine = lambda: None        # (the player here is not the engine)
scrubber.set_media(unread)
check('  on the video engine it is asked for, OpenCV or not', wanted, [unread])
scrubber.engine, scrubber._tell_engine = False, _told
del wanted[:]
scrub_frames.cv2 = _cv2
scrubber.set_media(unread)
check('  with OpenCV it is asked for', wanted, [unread])
scrub_copy.ensure = _ensure
scrubber.set_media(str(clip))
check('  and the one made already is read', (scrubber.source, scrubber.decoder is not None), (copy, True))

print(' without the copy')
scrubber._stop_decoder()
scrubber.source = None
sent.clear()
frames.clear()
order = []
player._media_player.setPosition = lambda ms: (order.append('seek'), noting(ms))
# A frame, as the scrubber hears of it (it may send the next place from there).
_frame_shown = scrubber.frame_shown
scrubber.frame_shown = lambda frame: (order.append('frame'), _frame_shown(frame))
# The frame on screen asked into memory (before the player is sent on).
_fetch = video_frames.fetch
video_frames.fetch = lambda frame: (order.append('held' if frame is player._last_video_frame else 'asked'), _fetch(frame))[1]
player.seek(2.0)
for at in (2.04, 2.08, 2.12, 2.16, 2.2, 2.24, 2.28):
    player.seek(at)
check('  the player not sent each place: one at a time', sent, [2000])
wait(0.01)
for step in range(30):
    player.seek(2.3 + step * 0.03)
    wait(0.008)
scrub_order = [step for step in order if step in ('seek', 'frame')]
check('  never sent again before a frame of the last came',
      all(not (a == b == 'seek') for a, b in zip(scrub_order, scrub_order[1:])), True)
check('  but sent on as frames come', len(sent) > 1, True)
player.seek(3.2)
wait(3, lambda: not scrubber.active() and frames and abs(frames[-1] - 3.2) <= 0.041)
check('  at rest, where the hand is', (sent[-1], bool(frames) and abs(frames[-1] - 3.2) <= 0.041), (3200, True))
# After a seek the decoder's hardware context is made again: a frame still
# on the GPU then may not be had any more (video_frames.fetch).
check('  the frame on screen in memory before every seek',
      (order.count('seek') > 2, all(a == 'held' for a, b in zip(order, order[1:]) if b == 'seek')), (True, True))
check('  what the player shows is Qt\'s to draw', player._qt_may_draw(), True)
video_frames.fetch = lambda frame: False
check('  but not a frame that cannot be had', player._qt_may_draw(), False)
video_frames.fetch = _fetch
still = player.current_frame()
check('  the frame on screen as an image', still is not None and still.size().toTuple(), (1280, 720))

print(' the frames drawn')
if video_frames.available():
    wait(2, lambda: player._frames.image is not None)
    check('  made off the GUI thread, the size drawn', player._frames.image is not None
          and player._frames.image.size().toTuple() == player._frames.size, True)
    check('  of the frame on screen', player._frames.frame_time, player._last_video_frame.startTime())

print(' the subtitles ahead')
renderer = player._subtitle_renderer
if renderer is not None:
    calls, rates = [], []
    _prefetch = renderer.prefetch
    renderer.prefetch = lambda segments, at, rate=0.0: (calls.append(at), rates.append(rate))
    player._prefetched = None
    for at in (1.0, 1.1, 1.3, 1.49, 1.51, 1.6, 0.9):
        session.SUBTITLE.position = at
        player.update_subtitle_layer()
    check('  rendered again only half a second on, or back', calls, [1.0, 1.51, 0.9])
    check('  as for a playhead standing: everything ahead', set(rates), {0.0})
    for callback in list(session._document_change_callbacks):
        callback()
    session.SUBTITLE.position = 1.0
    player.update_subtitle_layer()
    check('  and after an edit', calls[-1:], [1.0])
    renderer.prefetch = _prefetch
    renderer.close()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
