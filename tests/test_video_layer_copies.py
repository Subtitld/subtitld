"""Preview copies of the video files laid over the video (modules.
video_layer_copies): which files get one, what is in it (the same picture,
its transparency kept, frame for frame), the preview reading it once it is
made and exports never, those kept under a limit, and one being made
stopped with the app.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import (cue_kinds, scrub_copy, session, video_layer_builtin as builtin, video_layer_chain,
                              video_layer_copies as copies, video_layer_media as media)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def done():
    print()
    print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
    sys.stdout.flush()
    os._exit(1 if fails else 0)


if not shutil.which('ffmpeg'):
    print('  [SKIP] FFmpeg is not installed')
    done()
session.CONFIG = {'videoplayer': {}}
session.VIDEO = {'filepath': '', 'framerate': 30.0, 'duration': 8.0, 'width': 640, 'height': 360}
folder = Path(tempfile.mkdtemp())


def clip(name, source, *codec):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source, *codec, str(folder / name)], check=True)
    return str(folder / name)


SHAPES = 'testsrc2=size=2560x1440:rate=30:duration=0.7'
clear = clip('clear.mkv', SHAPES + ",format=rgba,colorchannelmixer=aa=0.5", '-c:v', 'ffv1', '-pix_fmt', 'bgra')
solid = clip('solid.mp4', SHAPES, '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p')
small = clip('small.mp4', SHAPES.replace('2560x1440', '640x360'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p')
settings = {path: media.probe(path)[0] for path in (clear, solid, small)}

print('which files get one')
check('much larger than the picture: one its size, within reason', copies.size_for(settings[clear]), (1280, 720))
check('a small one: none', copies.size_for(settings[small]), None)
check('one read by Qt: none', copies.size_for(dict(settings[clear], reader='qt')), None)
session.VIDEO.update(width=3840, height=2160)
check('a large project: no larger than 1080 lines', copies.size_for(dict(settings[clear], width=7680, height=4320)), (1920, 1080))
check('hardly larger than its copy: none', copies.size_for(dict(settings[clear], width=2048, height=1152)), None)
session.VIDEO.update(width=1080, height=1920)
check('an upright one', copies.size_for(dict(settings[clear], width=2160, height=3840)), (1080, 1920))
session.VIDEO.update(width=640, height=360)

print('made in the background')
check('until then the file itself', copies.find(clear, settings[clear])[0], clear)
session.CONFIG['scrub_copies'] = False
check('none while copies are turned off', copies.ensure(clear, settings[clear]), False)
del session.CONFIG['scrub_copies']
told = []
media.signals().ready.connect(lambda: told.append(True))
cue = cue_kinds.new_video_layer(0.0, 2.0, layer=1)
video_layer_chain.set_effects(cue, [video_layer_chain.new_entry(builtin.VIDEO, settings[clear])])
builtin.ensure_copies(cue)
check('asked for by the layer', copies.making(), True)
check('asked again: not twice', copies.ensure(clear, settings[clear]), False)
has_x264 = scrub_copy.encoder() == 'libx264'
check('another waits its turn', copies.ensure(solid, settings[solid]), True)
check('made', wait(lambda: not copies.making()), True)
app.processEvents()
check('the preview told', bool(told), True)
path, used = copies.find(clear, settings[clear])
check('read in the file\'s place', (path != clear, used['width'], used['height'], used['alpha']), (True, 1280, 720, True))
check('nothing half made left', [name for name in os.listdir(os.path.dirname(path)) if '.part' in name], [])

print('the same picture')


def pixels(path, settings, at):
    command = media._ffmpeg_command(path, settings, 30.0, (640, 360), start=at, count=1)
    return subprocess.run(command, capture_output=True, check=True).stdout


def apart(one, other):
    import numpy
    a, b = (numpy.frombuffer(data, numpy.uint8).astype(int) for data in (one, other))
    return (len(a) == len(b) == 640 * 360 * 4, float(abs(a - b).mean()), int(abs(a[3::4] - b[3::4]).max()))


pairs = [('see-through', clear, 1.0)] + ([('opaque', solid, 4.0)] if has_x264 else [])
for name, source, by in pairs:
    path, used = copies.find(source, settings[source])
    for at in (0.0, 10 / 30 + 0.001):
        same, off, alpha = apart(pixels(source, settings[source], at), pixels(path, used, at))
        check(f'{name}, at {at:.2f}: within {by} of the file ({off:.2f})', (same, off <= by, alpha <= 1), (True, True, True))
        if at:
            _same, other, _alpha = apart(pixels(source, settings[source], at + 5 / 30), pixels(path, used, at))
            check('and it is that frame, not another', other > off * 2, True)

print('who reads it')
asked = []
kept, media.reader = media.reader, lambda path, *rest, **more: asked.append(path) or kept(path, *rest, **more)
builtin.video_frames(cue, builtin.live_settings(cue), 0.1, 640, 360, 30.0)
check('the preview: the copy', asked, [copies.find(clear, settings[clear])[0]])
media.reader = kept
commands = []
popen, media.subprocess.Popen = media.subprocess.Popen, lambda command, *a, **k: commands.append(command) or popen(command, *a, **k)
list(media.frames(settings[clear], 30.0, 0, 2, (64, 36)))
media.subprocess.Popen = popen
check('an export: the file', clear in commands[0], True)

print('kept within a limit')
folder_kept = Path(copies.find(clear, settings[clear])[0]).parent
newest = copies.find(clear, settings[clear])[0]
scrub = folder_kept / ('other' + scrub_copy.SUFFIX)
scrub.write_bytes(b'x' * 1000)
scrub_copy.prune(keep=newest, limit=1, suffix=copies.SUFFIX)
check('the newest stays, the others go, the scrub copies are left alone',
      sorted(name.name for name in folder_kept.iterdir()), sorted([Path(newest).name, scrub.name]))
copies.COPY_BYTES, kept_bytes = 200_000, copies.COPY_BYTES
os.remove(newest)
copies._found.clear()
check('one that takes too much room: tried', copies.ensure(clear, settings[clear]), True)
check('given up on', (wait(lambda: not copies.making()), copies.find(clear, settings[clear])[0]), (True, clear))
check('and not tried again', copies.ensure(clear, settings[clear]), False)
copies.COPY_BYTES = kept_bytes

print('the end of the app')
copies._failed.clear()
copies.ensure(clear, settings[clear])
wait(lambda: copies._process is not None, 5)
copies.cancel_all()
check('the one being made stops', wait(lambda: copies._worker is None, 10), True)
check('nothing half made left', [name for name in os.listdir(folder_kept) if '.part' in name], [])
check('none starts after', copies.ensure(clear, settings[clear]), False)
done()
