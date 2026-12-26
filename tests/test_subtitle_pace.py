"""The preview's subtitles when the helper that renders them is slower than
the video plays: a computer busy with something else, a heavy style, a big
preview. A subtitle drawn a frame at a time (an animated style) then takes
more layers a second than the helper makes, and the renderer has to choose
what it asks for, or the subtitle never shows.

The renderer's own code runs here; the helper and the clock are stood in
for, so nothing is rendered and nothing waits: a layer takes the helper as
long as the test says, on three views as subtitle_render_worker has them
(the first for urgent jobs alone, the others taking the urgent ones first),
and the video is played through a project's cues a frame at a time. What is
counted is what the preview would have drawn at each frame.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself: the venv holds a NON-editable install, and importing that
instead silently tests stale code.
"""
import json, os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import config, session, subtitle_styles as styles
from subtitld.interface import subtitle_renderer

fails = []
FPS = 24.0
FRAME = 1000 / FPS


def check(name, got, want=True):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'subtitld.config')
session.VIDEO = {'framerate': FPS}
folder = session.PATH_SUBTITLD_USER_DATA / 'subtitle_styles' / 'fade'
folder.mkdir(parents=True)
(folder / 'style.json').write_text(json.dumps({'id': 'test.fade', 'name': 'Fade', 'animated': True, 'fields': []}))
(folder / 'style.html').write_text('<!DOCTYPE html><style>.cue { animation: fade 400ms linear both; }</style>')
styles.available(reload=True)
styles.set_current('test.fade')


class Clock:
    """Stands for the time module in the renderer."""
    now = 1000.0

    def perf_counter(self):
        return self.now

    def monotonic(self):
        return self.now


class Helper:
    """Stands for the helper process: three views, a layer taking `cost`
    seconds on one."""

    def __init__(self, renderer, clock, cost):
        self.renderer, self.clock, self.cost = renderer, clock, cost
        self.pending, self.views = [], [None, None, None]
        self.pixels = bytes(4 * 8 * 8)
        self.most_passing = 0           # frames asked as the playhead passed, of one subtitle, with it at once
        self.rendered = []              # the jobs it made
        renderer._start = lambda: None
        renderer.process = object()     # there, as far as schedule() asks
        renderer.slots = 4
        renderer.size = (960, 540)
        renderer._send = self.take

    def take(self, message):
        if message.get('cmd') != 'render':
            return
        if message.get('urgent'):
            at = next((i for i, job in enumerate(self.pending) if not job.get('urgent')), len(self.pending))
            self.pending.insert(at, message)
        else:
            self.pending.append(message)

    def work(self):
        """Hand back what is done; start what can start."""
        busy = True
        while busy:
            busy = False
            for index, running in enumerate(self.views):
                if running is not None and running[1] <= self.clock.now + 1e-9:
                    self.views[index] = None
                    self.rendered.append(running[0])
                    self.renderer._answer({'id': running[0]['id'], 'rect': [0, 0, 8, 8], 'w': 8, 'h': 8,
                                           'bytes': len(self.pixels)}, self.pixels)
                    busy = True
            for index in range(3):
                if self.views[index] is None and self.pending and (index > 0 or self.pending[0].get('urgent')):
                    self.views[index] = (self.pending.pop(0), self.clock.now + self.cost)
                    busy = True
        owners = [job['moving'] for job in self.renderer.sent.values() if job.get('moving')]
        self.most_passing = max([self.most_passing] + [owners.count(owner) for owner in set(owners)])


def started(cost):
    clock = Clock()
    subtitle_renderer.time = clock
    renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
    return renderer, clock, Helper(renderer, clock, cost)


def play(cost, cues, start=0.0, end=None, jumps=(), seconds=None, rate=1.0):
    """The video played from `start` to `end` seconds, or for `seconds`
    with `jumps` ((after seconds, to position)). What was drawn."""
    renderer, clock, helper = started(cost)
    listed = sorted(cues, key=lambda cue: cue['start'])
    end = listed[-1]['end'] + 0.5 if end is None else end
    counts = {'frames': 0, 'hit': 0, 'stand_in': 0, 'nothing': 0}
    ages, first_drawn, blank, longest_blank = [], {}, 0, 0
    position, prefetched, last_frame = start, None, None
    jumps = sorted(jumps)
    begun = clock.now
    while (clock.now - begun < seconds) if seconds is not None else position < end:
        if jumps and clock.now - begun >= jumps[0][0]:
            position = jumps.pop(0)[1]
            prefetched = None
        helper.work()
        frame = int(position * FPS + 1e-6)
        # As the preview does: again every half second of video.
        if prefetched is None or not 0.0 <= position - prefetched < 0.5:
            prefetched = position
            renderer.prefetch(listed, position, rate=rate)
            helper.work()
        if frame != last_frame:
            last_frame = frame
            at = frame / FPS
            showing = next((cue for cue in listed if cue['start'] <= at < cue['end']), None)
            if showing is not None:
                hits = renderer.stats['hits']
                got = renderer.layers([showing], at, moving=True, rate=rate)
                helper.work()
                counts['frames'] += 1
                if renderer.stats['hits'] > hits:
                    counts['hit'] += 1
                    ages.append(0.0)
                elif got:
                    counts['stand_in'] += 1
                    ages.append(at * 1000 - renderer._nearest(showing, at)[0])
                else:
                    counts['nothing'] += 1
                if got:
                    first_drawn.setdefault(id(showing), (at - showing['start']) * 1000)
                    blank = 0
                else:
                    blank += 1
                    longest_blank = max(longest_blank, blank)
        clock.now += 0.004              # the presenter's period
        position += 0.004 * rate
    ages.sort()
    through = [cue for cue in listed if cue['start'] < end and cue['end'] > start] if seconds is None else []
    return {**counts, 'ages': ages,
            'age_median': ages[len(ages) // 2] if ages else None,
            'age_p90': ages[len(ages) * 9 // 10] if ages else None,
            'never': sum(1 for cue in through if id(cue) not in first_drawn),
            'first_drawn': max(first_drawn.values()) if first_drawn else None,
            'longest_blank': longest_blank * FRAME, 'rendered': len(helper.rendered),
            'most_passing': helper.most_passing, 'renderer': renderer}


def talk():
    """Cues as a talk has them: short ones a little apart, a long one."""
    cues, at = [], 1.0
    for number, length in enumerate((1.6, 0.9, 1.3, 1.4, 1.4, 1.6, 0.9, 7.3, 2.2, 1.1, 3.0, 1.5)):
        cues.append({'start': round(at, 3), 'end': round(at + length, 3), 'text': f'Cue {number} of the talk'})
        at += length + (0.25 if number % 3 else 1.2)
    return cues


print('a helper that keeps up: every frame its own layer')
for cost in (0.020, 0.060):
    result = play(cost, talk())
    check(f'{cost * 1000:.0f} ms a layer: every frame drawn with its own',
          (result['hit'], result['stand_in'], result['nothing']), (result['frames'], 0, 0))
    check(f'{cost * 1000:.0f} ms a layer: nothing left out', result['renderer'].stats['left_out'], 0)

print('a helper slower than the video plays: coarser, and on time')
for cost, oldest in ((0.120, 2 * FRAME), (0.250, 0.250 * 1000), (0.500, 0.500 * 1000), (1.000, 1.000 * 1000)):
    result = play(cost, talk())
    name = f'{cost * 1000:.0f} ms a layer'
    print(f"    ({name}: {result['frames']} frames, {result['hit']} their own, {result['stand_in']} stood in for,"
          f" {result['nothing']} with nothing; stand-ins' age {result['age_median']:.0f} ms at the middle,"
          f" {result['age_p90']:.0f} ms for nine in ten; {result['rendered']} layers rendered)")
    check(f'{name}: every subtitle shows', result['never'], 0)
    check(f'{name}: from its first frame, or the next', result['first_drawn'] <= 2 * FRAME + 1)
    check(f'{name}: no frame with nothing drawn, or one', result['nothing'] <= 1)
    check(f'{name}: what stands in is no older than a layer takes, nine times in ten', result['age_p90'] <= oldest + 1)
    check(f'{name}: no more rendered than the helper could', result['rendered'] <= result['frames'])
    check(f'{name}: one frame asked at once for a subtitle at a time', result['most_passing'] <= 1)

print('a jump into a subtitle nothing was rendered of')
cues = talk()
jumps = [(2.0, cues[7]['start'] + 1.0), (6.0, cues[10]['start'] + 0.3), (9.0, cues[3]['start'] + 0.2)]
for cost in (0.020, 0.120, 0.250, 0.500):
    result = play(cost, cues, jumps=jumps, seconds=12.0)
    name = f'{cost * 1000:.0f} ms a layer'
    print(f"    ({name}: {result['nothing']} of {result['frames']} frames with nothing, {result['longest_blank']:.0f} ms at most)")
    # Every view may have just taken something else: that, and its own layer.
    check(f'{name}: it shows within two layers\' time', result['longest_blank'] <= 2 * cost * 1000 + 2 * FRAME + 1)

print('played at another speed')
for rate in (0.5, 2.0):
    result = play(0.250, talk(), rate=rate)
    check(f'{rate}x, 250 ms a layer: every subtitle shows, from its first frame',
          (result['never'], result['first_drawn'] <= 2 * FRAME + 1, result['nothing'] <= 1), (0, True, True))

print('standing: everything ahead, and the very frame')
renderer, clock, helper = started(0.250)
cue = {'start': 10.0, 'end': 13.0, 'text': 'Standing on it'}
renderer.prefetch([cue], 10.5)
for _ in range(4000):
    helper.work()
    clock.now += 0.004
check('paused: every frame of the next two seconds is rendered', renderer.stats['left_out'], 0)
check('each of them', len(helper.rendered), int(subtitle_renderer.AHEAD_ANIMATED * FPS))
check('the frame under the playhead first', helper.rendered[0]['page']['offset'], 500)
exact = renderer._job(cue, 12.9, *renderer._style())[0]
renderer.layers([cue], 12.9)
check('a frame not rendered, asked for while standing: asked at once', exact in renderer.urgent)
got = renderer.layers([cue], 12.9)
check('the nearest before it stands in meanwhile', bool(got) and renderer._nearest(cue, 12.9)[0] < 12900)
for _ in range(200):
    helper.work()
    clock.now += 0.004
check('then itself', exact in renderer.cache)

print('whoever asks for many frames at once and waits gets them all')
renderer, clock, helper = started(0.250)
cue = {'start': 30.0, 'end': 32.0, 'text': 'An export of pictures'}
moments = [30.0 + number / FPS for number in range(12)]
for moment in moments:
    renderer.layers([cue], moment)
for _ in range(1500):
    helper.work()
    clock.now += 0.004
keys = [renderer._job(cue, moment, *renderer._style())[0] for moment in moments]
check('twelve frames of one subtitle asked for, not playing: twelve rendered',
      sum(1 for key in keys if key in renderer.cache), 12)
check('none given up', renderer.stats['given_up'], 0)

print('the playhead dragged: the latest place, not every one it passed')
renderer, clock, helper = started(0.250)
cue = {'start': 50.0, 'end': 60.0, 'text': 'Dragged across'}
for step in range(100):                 # a second across four seconds of it
    renderer.layers([cue], 51.0 + step * 0.04, moving=True)
    helper.work()
    clock.now += 0.01
check('a hundred places passed in a second: a few rendered', len(helper.rendered) + len(renderer.sent) <= 6)
check('one at a time', helper.most_passing <= 1)
rest = 51.0 + 99 * 0.04
wanted = renderer._job(cue, rest, *renderer._style())[0]
renderer.layers([cue], rest)            # the hand rests: the preview asks as when standing
for _ in range(300):
    helper.work()
    clock.now += 0.004
check('where the hand rests: that very frame', wanted in renderer.cache)

print('what stands in is the subtitle as it looks now')
renderer, clock, helper = started(0.020)
cue = {'start': 70.0, 'end': 72.0, 'text': 'Before the edit'}
renderer.prefetch([cue], 70.0)
for _ in range(600):
    helper.work()
    clock.now += 0.004
drawn = renderer.layers([cue], 70.5)
cue['text'] = 'After the edit'
check('an edit: none of the frames before it is taken for one of the new text', renderer._nearest(cue, 70.5), None)
check('the layer drawn last stands in, as ever', renderer.layers([cue], 70.5)[0][1] is drawn[0][1])

print('the helper\'s pace')
renderer, clock, helper = started(0.250)
play_through = play(0.250, talk())
pace = play_through['renderer'].pace
check('two views side by side, 250 ms a layer: about 125 ms from one layer to the next', 0.10 <= pace <= 0.16)
slow = play(0.250, talk())['renderer']
slow._paced_from = clock.now
subtitle_renderer.time.now += 3.0       # one layer the computer looked away from
slow.sent[999999] = {'key': 'x', 'urgent': False, 'style': None, 'size': None, 'since': 0.0}
slow._answer({'id': 999999, 'rect': None}, b'')
check('one layer that took three seconds changes little', slow.pace <= 0.2)

print('a subtitle that does not move: its one layer, from half a minute ahead')
styles.set_current('subtitld.classic')
renderer, clock, helper = started(1.0)
plain = [{'start': 5.0 + 3 * number, 'end': 7.0 + 3 * number, 'text': f'Plain {number}'} for number in range(12)]
renderer.prefetch(plain, 0.0, rate=1.0)
check('playing, a slow helper: none of them left out', renderer.stats['left_out'], 0)
check('those of the next half minute queued or with the helper', len(renderer.queue) + len(renderer.sent), 9)
for _ in range(1250):                   # five seconds
    helper.work()
    clock.now += 0.004
first = renderer._job(plain[0], 5.0, *renderer._style())[0]
check('the first is there before its time', first in renderer.cache)

print('timed word by word, playing: the piece the playhead is in and those to come')
renderer, clock, helper = started(0.250)
sung = {'start': 40.0, 'end': 44.0, 'text': [{'text': word, 'start': float(number), 'end': float(number + 1)}
                                             for number, word in enumerate(('one ', 'two ', 'three ', 'four'))]}
renderer.prefetch([sung], 42.5, rate=1.0)
check('two layers asked for, not four', len(renderer.queue) + len(renderer.sent), 2)
renderer, clock, helper = started(0.250)
renderer.prefetch([sung], 42.5)
check('standing: all four, as ever', len(renderer.queue) + len(renderer.sent), 4)

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
