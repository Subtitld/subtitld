"""Text on screen read into cues (modules.screen_text): a video drawn with
FFmpeg's drawtext at known places and times — lines in six of the nine
places at overlapping times, credits scrolling up, a title sliding across,
a line fading in — scanned, with an OCR stand-in that gives each picture a
word of its own. Each cue must start and end within a frame of its line,
sit in the right one of the nine places, follow the moving lines within 1 %
of the picture of their drawn paths (as keys from its 'tracking'), and,
with fades on, fade in as the line did. The classic detector (MSER, what a
platform whose OpenCV cannot run the network gets) must find the static
lines too.

With SUBTITLD_SCREEN_TEXT_OCR set to add-on folders (an installed
add-on's, or an unpacked release's), separated by the path separator, the
add-ons among them that serve ocr.recognize read the same video for real,
and their reading and speed are printed.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal  # noqa: E402

from subtitld.modules import appearance, cue_kinds, keyframes, markup, position, session, tracking  # noqa: E402
from subtitld.modules import video_layer_place  # noqa: E402
from subtitld.modules import screen_text  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, within):
    ok = got is not None and abs(got - want) <= within
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {within})'))
    if not ok:
        fails.append(name)


RATE = 25.0
W, H = 1280, 720
FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
STYLE = 'fontcolor=white:borderw=3:bordercolor=black'
# text, keypad, first and last second drawn (between(t, a, b): frames a*25 up
# to b*25, so the cue ends a frame after b), drawtext's place.
LINES = [
    ('Bottom centre subtitle', 2, 1.0, 4.0, f'fontsize=40:{STYLE}:x=(w-tw)/2:y=h-th-60'),
    ('TOP LEFT NOTE', 7, 2.0, 5.0, 'fontsize=36:fontcolor=yellow:borderw=2:bordercolor=black:x=60:y=50'),
    ('Top right label', 9, 2.5, 6.0, 'fontsize=34:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=8:x=w-tw-60:y=50'),
    ('Sliding title', 1, 4.5, 7.5, f'fontsize=44:{STYLE}:x=50+(t-4.5)*250:y=560'),
    ('Middle title', 5, 5.0, 7.0, f'fontsize=56:{STYLE}:x=(w-tw)/2:y=(h-th)/2'),
    ('Bottom right', 3, 7.0, 9.5, f'fontsize=36:{STYLE}:x=w-tw-60:y=h-th-60'),
    ('Directed by Someone', 2, 8.0, 11.0, f'fontsize=42:{STYLE}:x=(w-tw)/2:y=560-(t-8)*150'),
    # Invisible at 9.0 (alpha 0): first seen a frame later.
    ('Fading in', 4, 9.04, 11.5, f"fontsize=44:{STYLE}:alpha='min(1,(t-9))':x=60:y=(h-th)/2"),
]
# The background's seed (another one draws another picture behind the text).
SEED = int(os.environ.get('SUBTITLD_SCREEN_TEXT_SEED', '7'))
SLIDE_SPEED = 250.0          # pixels a second, right
SCROLL_SPEED = 150.0         # pixels a second, up


def make_video(folder):
    filters = []
    for text, _keypad, first, last, place in LINES:
        first = 9.0 if text == 'Fading in' else first
        filters.append(f"drawtext=fontfile={FONT}:text='{text}':{place}:enable='between(t,{first},{last})'")
    target = os.path.join(folder, 'screen_text.mp4')
    # A slow, colourful drift behind the text, worked out from the pixel and
    # the time alone, so the same seed draws the same video every time
    # (FFmpeg's gradients source does not, whatever its seed).
    a, b, c = 150 + 37 * (SEED % 5), 230 + 29 * (SEED % 7), 0.3 + 0.11 * (SEED % 4)
    background = (f"nullsrc=s={W}x{H}:r=25,geq=lum='128+90*sin((X+{SEED}*Y/3)/{a}+{c}*T)':"
                  f"cb='128+60*sin(X/{b}-{c}*T+{SEED})':cr='128+60*cos(Y/{a}+{c}*T*0.7)'")
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', background,
                    '-t', '12', '-vf', ','.join(filters), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20',
                    target], check=True)
    return target


WORDS = ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 'india', 'juliet', 'kilo',
         'lima', 'mike', 'november', 'oscar', 'papa']


class FakeOCR(QObject):
    """Reads each picture as a word of its own, sure of it."""
    partial = Signal(int, str, float)
    finished = Signal(list, list)
    error = Signal(str)
    progress = Signal(float, str)
    display_name = 'Fake OCR'

    def __init__(self):
        super().__init__()
        self.asked = []

    def recognize(self, paths, language, options=None):
        self.asked.append(list(paths))
        for path in paths:
            with open(path, 'rb') as handle:
                assert handle.read(2) == b'P5', path
        texts = [WORDS[int(os.path.basename(path).split('.')[0].split('-')[-1]) % len(WORDS)] for path in paths]
        QTimer.singleShot(0, lambda: self.finished.emit(texts, [0.9] * len(texts)))

    def cancel(self):
        pass


def run_job(app, path, provider, options=None):
    job = screen_text.ScanJob(path, provider, 'en', options, rate=RATE, size=(W, H), span=(0.0, 12.0), cuts=[])
    out = {}
    job.finished.connect(lambda cues, info: out.update(cues=cues, info=info))
    job.failed.connect(lambda message: out.update(error=message))
    started = time.time()
    job.start()
    while not out and time.time() - started < 300:
        app.processEvents()
        time.sleep(0.005)
    out['seconds'] = time.time() - started
    return out


def cue_for(cues, first, keypad):
    """The cue starting nearest `first` at `keypad`."""
    found = [cue for cue in cues if markup.alignment(cue['text']) == keypad]
    return min(found, key=lambda cue: abs(cue['start'] - first)) if found else None


def margin_at(cue, axis, into):
    return position.as_percent(getattr(position.at(cue, into), axis))


OFFSET_PATHS = {'h': appearance.X, 'v': appearance.Y}


def offset_at(cue, axis, into):
    """Its x ('h') or y ('v') offset, in percent of the picture."""
    return float(keyframes.value_at(cue, OFFSET_PATHS[axis], into) or 0.0)


DRAWN = {}


def measure_drawn(folder):
    """Where FFmpeg drew each line at its first second (x0, y0, x1, y1,
    fractions of the picture): its letters' box, drawn alone on black."""
    import cv2
    import numpy as np
    target = os.path.join(folder, 'one.png')
    for text, _keypad, first, _last, place in LINES:
        at = 9.6 if text == 'Fading in' else first      # the fade at full, a little later
        place = place.replace(":alpha='min(1,(t-9))'", '')
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'color=black:s={W}x{H}:r=25',
                        '-t', f'{at + 0.2}', '-vf', f"drawtext=fontfile={FONT}:text='{text}':{place},select='gte(t,{at})'",
                        '-frames:v', '1', target], check=True)
        picture = cv2.imread(target, cv2.IMREAD_GRAYSCALE)
        ys, xs = np.nonzero(picture > 40)
        DRAWN[text] = (xs.min() / W, ys.min() / H, (xs.max() + 1) / W, (ys.max() + 1) / H)


def main():
    if not shutil.which('ffmpeg') or not os.path.isfile(FONT) or not screen_text.available():
        print('SKIP: needs ffmpeg with drawtext, DejaVu Sans Bold and OpenCV')
        return 0
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    session.FFMPEG_EXECUTABLE = shutil.which('ffmpeg')
    session.PATH_TEMP = tempfile.mkdtemp()
    folder = tempfile.mkdtemp()
    video = make_video(folder)
    measure_drawn(folder)

    print('Scan with the network (PP-OCRv3 DB), OCR stand-in')
    ocr = FakeOCR()
    result = run_job(app, video, ocr)
    check('no error', result.get('error'), None)
    cues = result.get('cues') or []
    info = result.get('info') or {}
    check('detector', info.get('detector'), 'ppocr-db')
    print(f'  scanned 12 s in {result["seconds"]:.2f} s ({12 / result["seconds"]:.1f} s of video a second), '
          f'{info.get("looked_at")} of {info.get("frames")} frames searched')
    check('one OCR batch (no retries: all sure)', len(ocr.asked), 1)
    check('cues', len(cues), len(LINES))
    frame = 1 / RATE
    for text, keypad, first, last, _place in LINES:
        cue = cue_for(cues, first, keypad)
        if cue is None:
            check(f'{text}: a cue at {keypad}', None, keypad)
            continue
        # A line fading in is found once it shows a little (a fifth of the
        # way, or less): with fades on, its cue starts where the fade does.
        near(f'{text}: start', cue['start'], first, (0.2 if text == 'Fading in' else 0) + frame + 1e-6)
        near(f'{text}: end', cue['end'], last + frame, frame + 1e-6)
        moving = text in ('Sliding title', 'Directed by Someone')
        check(f'{text}: tracked', tracking.tracked(cue), moving)

    # Margins where the static text was: TOP LEFT NOTE drawn at x=60, y=50.
    cue = cue_for(cues, 2.0, 7)
    if cue:
        near('top left: across margin (%)', margin_at(cue, 'h', 0), 60 / W * 100, 1.0)
        near('top left: down margin (%)', margin_at(cue, 'v', 0), 50 / H * 100, 1.5)

    # The moving lines' x and y keys follow the drawn paths within 1 % of the
    # picture (right and down count up), and their margins stay as at their
    # first frame.
    for text, keypad, first, axis, speed, size, sign in (
            ('Sliding title', 1, 4.5, 'h', SLIDE_SPEED, W, 1), ('Directed by Someone', 2, 8.0, 'v', SCROLL_SPEED, H, -1)):
        cue = cue_for(cues, first, keypad)
        if not cue or not tracking.tracked(cue):
            continue
        check(f'{text}: x/y keyed', keyframes.animates(cue, OFFSET_PATHS[axis]), True)
        check(f'{text}: margins not keyed', any(keyframes.animates(cue, path) for path in position.MARGIN_PATHS.values()),
              False)
        check(f'{text}: tracker', tracking.of(cue)['tracker'], 'screen-text')
        worst = 0.0
        duration = cue['end'] - cue['start']
        base = offset_at(cue, axis, 0.0)
        near(f'{text}: no offset at its first frame (%)', round(base, 3), 0.0, 0.5)
        for step in range(0, int(duration * RATE)):
            into = step / RATE
            want = sign * speed * into / size * 100
            got = offset_at(cue, axis, into) - base
            worst = max(worst, abs(got - want))
        near(f'{text}: worst miss of the drawn path (% of the picture)', round(worst, 3), 0.0, 1.0)
        other = 'v' if axis == 'h' else 'h'
        if keyframes.animates(cue, OFFSET_PATHS[other]):
            drift = max(abs(offset_at(cue, other, s / RATE) - offset_at(cue, other, 0.0))
                        for s in range(int(duration * RATE)))
            near(f'{text}: still across the other way (%)', round(drift, 3), 0.0, 1.0)

    print('Fades on')
    result = run_job(app, video, FakeOCR(), {'fades': True})
    cues = result.get('cues') or []
    cue = cue_for(cues, 9.0, 4)
    check('fading line: opacity keyed', bool(cue) and keyframes.animates(cue, 'opacity'), True)
    if cue and keyframes.animates(cue, 'opacity'):
        # Drawn from 9.0 s at opacity 0, full at 10 s.
        near('fading line: starts where the fade does', cue['start'], 9.0, 0.2)
        def opacity(at):
            return keyframes.value_at(cue, 'opacity', at - cue['start'])
        near('fading line: opacity at its start', opacity(cue['start']), 0.0, 0.05)
        near('fading line: opacity at 10 s', opacity(10.0), 1.0, 0.05)
        near('fading line: half way at 9.5 s', opacity(9.5), 0.5, 0.15)
    static = cue_for(cues, 1.0, 2)
    check('a line that does not fade: no opacity keys', bool(static) and keyframes.animates(static, 'opacity'), False)

    print('Removal layers')
    result = run_job(app, video, FakeOCR(), {'remove': 'fake-removal/remove'})
    found = result.get('cues') or []
    layers = [cue for cue in found if cue_kinds.kind_of(cue) == cue_kinds.VIDEO]
    subtitles = [cue for cue in found if cue_kinds.is_subtitle(cue)]
    check('a layer for each cue', len(layers), len(subtitles))
    check('the removal effect on each', sorted({layer['effects'][0]['id'] for layer in layers if layer['effects']}),
          ['fake-removal/remove'])
    for layer in layers:
        overlapping = [other for other in layers if other is not layer and other['layer'] == layer['layer']
                       and other['start'] < layer['end'] and layer['start'] < other['end']]
        if overlapping:
            check(f'{layer["text"]}: alone on its layer at its time', len(overlapping), 0)
    for text, keypad, first, last, place in LINES:
        cue = cue_for(subtitles, first, keypad)
        layer = next((found for found in layers if cue and found['start'] == cue['start'] and found['end'] == cue['end']),
                     None)
        if layer is None:
            check(f'{text}: a removal layer over its cue', None, 'layer')
            continue
        moving = text in ('Sliding title', 'Directed by Someone')
        check(f'{text}: layer tracked', tracking.tracked(layer), moving)
        # The drawn text's box at the cue's first frame, inside the region.
        region = video_layer_place.region_at(layer, 0.0)
        drawn = DRAWN[text]
        inside = (region['x'] <= drawn[0] and region['y'] <= drawn[1] and region['x'] + region['w'] >= drawn[2]
                  and region['y'] + region['h'] >= drawn[3])
        check(f'{text}: its region holds the text', bool(inside), True)
        if moving:
            axis, speed, size = ('x', SLIDE_SPEED, W) if text == 'Sliding title' else ('y', -SCROLL_SPEED, H)
            worst = 0.0
            for step in range(int((layer['end'] - layer['start']) * RATE)):
                into = step / RATE
                moved = video_layer_place.region_at(layer, into)[axis] - region[axis]
                worst = max(worst, abs(moved - speed * into / size))
            near(f'{text}: region follows the drawn path (% of the picture)', round(worst * 100, 3), 0.0, 1.0)

    print('Places only')
    result = run_job(app, video, FakeOCR(), {'places_only': True, 'follow_motion': False})
    cues = result.get('cues') or []
    check('no margins', [cue for cue in cues if 'position' in cue], [])
    check('no tracking', [cue for cue in cues if tracking.tracked(cue)], [])

    print('The classic detector (MSER) on its own')
    found = screen_text.scan(video, RATE, (W, H), found=screen_text.ClassicDetector())
    spans = sorted((round(line.start / RATE, 2), round(line.end / RATE, 2)) for line in found.lines
                   if line.end - line.start > 10)
    for text, keypad, first, last, _place in LINES:
        if text in ('Sliding title', 'Directed by Someone', 'Fading in'):
            continue
        hit = any(abs(start - first) <= 2 * frame and abs(end - last - frame) <= 2 * frame for start, end in spans)
        check(f'MSER: {text}', hit, True)

    if os.environ.get('SUBTITLD_SCREEN_TEXT_OCR'):
        real_ocr(app, video)

    shutil.rmtree(folder, ignore_errors=True)
    print()
    print('FAILED: ' + ', '.join(fails) if fails else 'All screen text checks passed.')
    return 1 if fails else 0


def real_ocr(app, video):
    """Each installed OCR add-on reading the video for real."""
    from subtitld.modules.addons.manager import get_manager
    from subtitld.modules.addons.provider import TASK_OCR_RECOGNIZE
    folder = tempfile.mkdtemp()
    for found in os.environ['SUBTITLD_SCREEN_TEXT_OCR'].split(os.pathsep):
        found = os.path.abspath(os.path.expanduser(found))
        with open(os.path.join(found, 'manifest.json'), encoding='utf-8') as handle:
            import json
            os.symlink(found, os.path.join(folder, json.load(handle)['id']))
    manager = get_manager()
    manager.discover(folder)
    for provider in manager.providers_for_task(TASK_OCR_RECOGNIZE):
        print(f'Real OCR: {provider.display_name}')
        run_job(app, video, provider)               # its model loaded once
        result = run_job(app, video, provider)
        print(f'  {result.get("error") or ""}  {12 / result["seconds"]:.2f} s of video a second '
              f'({result["seconds"]:.1f} s for 12 s)')
        for cue in result.get('cues') or []:
            print(f'  {cue["start"]:6.2f} {cue["end"]:6.2f} {markup.alignment(cue["text"])} '
                  f'{markup.split_lead(cue["text"])[1]!r}{"  tracked" if tracking.tracked(cue) else ""}')
        manager.shutdown_all()


if __name__ == '__main__':
    sys.exit(main())
