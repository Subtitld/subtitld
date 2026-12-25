"""Scrubbing and drawing the picture (PERFORMANCE.md).

- modules.scrub_copy: the small all-intra copy of a video, made in the
  background, its colours turned as the preview reads the source's; kept
  under a size, the least recently used going first.
- interface.scrub_frames: seeks one after another while paused are a scrub:
  the copy's frame of each place, the player sent where the hand rests and
  its exact frame then taking the copy's place; without the copy, one player
  seek at a time.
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
probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                   'stream=height,color_space:frame=key_frame', '-of', 'json', copy],
                                  capture_output=True, text=True).stdout)
stream = probe['streams'][0]
keys = [frame.get('key_frame') for frame in probe['frames']]
check('360 lines, tagged BT.601', (stream.get('height'), stream.get('color_space')), (360, 'smpte170m'))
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
    calls = []
    _prefetch = renderer.prefetch
    renderer.prefetch = lambda segments, at: calls.append(at)
    player._prefetched = None
    for at in (1.0, 1.1, 1.3, 1.49, 1.51, 1.6, 0.9):
        session.SUBTITLE.position = at
        player.update_subtitle_layer()
    check('  rendered again only half a second on, or back', calls, [1.0, 1.51, 0.9])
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
