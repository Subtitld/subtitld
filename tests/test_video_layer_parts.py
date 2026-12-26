"""A video layer's frames shown as they are finished, before its render is whole: an add-on telling them in
`partial` messages (the mock's Steady), Subtitld's own Blur, the preview drawing them and not the ones still to
come, the timeline's box opaque over just those, and what is left when the render is stopped or ends otherwise.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
sys.path.insert(0, str(HERE / 'addons_mock'))

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

import mock_patch_addon  # noqa: E402
from subtitld.interface import timeline, video_layer_patches  # noqa: E402
from subtitld.modules import (cue_ids, cue_kinds, session, video_layer_builtin, video_layer_chain,  # noqa: E402
                              video_layer_render, video_layer_store, video_layers)
from subtitld.modules.addons.manager import get_manager  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


clip = os.path.join(tempfile.mkdtemp(), 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=3',
                '-pix_fmt', 'yuv420p', clip], check=True)
mock_patch_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
session.CONFIG = {}
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
region = {'x': .25, 'y': .25, 'w': .25, 'h': .25}
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids(
    [cue_kinds.new_video_layer(0.4, 1.2, layer=1, effect='mock-patch/steady', region=region)]))
layer = session.SUBTITLE.segments[0]
FIRST, END = 10, 30
fingerprint = video_layers.media_fingerprint(clip)
store = video_layer_store.for_media(fingerprint)
hub = video_layer_render.hub
painter = video_layer_patches.PatchPainter()
hub.made.connect(painter.forget)
hub.partly.connect(painter.more)
hub.dropped.connect(painter.forget)
wait(lambda: painter.render_keys())


def pile(*entries):
    video_layer_chain.set_effects(layer, [video_layer_chain.new_entry(effect, settings)
                                          for effect, settings in entries])
    video_layer_render.forget_states()


def drawn(frame):
    """Whether the preview draws the layer at `frame`, once it has read it."""
    def look():
        return bool(painter.layers(frame / 25.0 + 0.001))
    look()
    wait(lambda: not painter.asked, 5)
    return look()


def start():
    job, ended = video_layer_render.make(layer), []
    job.finished.connect(lambda made, message: ended.append((made, message)))
    return job, ended


BOX = QRectF(0, 0, 200, 20)

print('an add-on that tells its frames as they are finished')
pile(('mock-patch/steady', {'pace': 150}))
check('nothing yet', (drawn(FIRST), drawn(END - 1)), (False, False))
job, ended = start()
check('some finished while it works', (wait(lambda: job.through >= FIRST + 4), bool(ended)), (True, False))
through = job.through
check('the finished ones are drawn', (drawn(FIRST), drawn(through - 1)), (True, True))
check('the last one is not, though looked for', (drawn(END - 1), bool(ended)), (False, False))
check('the render is not taken as made', (store.ready(job.key), video_layer_render.state(layer)),
      (False, video_layer_render.MAKING))
scene, through = painter.scene(), job.through
check('the video engine: the same scene while nothing comes', painter.scene() is scene, True)
check('another once more frames are finished, so it asks again', (wait(lambda: painter.scene() is not scene, 5),
                                                                  job.through > through, bool(ended)),
      (True, True, False))
plans = [painter.scene().plan(frame) for frame in (FIRST, END - 1)]
check('a finished frame has its picture, a coming one is not waited for',
      [(len(plan.items), plan.pending) for plan in plans], [(1, False), (0, False)])
passes = timeline._video_box_passes(BOX, layer)
check('the box: opaque over just those', round(passes[-1][0].right()),
      round(200 * (job.through - FIRST) / (END - FIRST)))
check('though the work has come further (the picture was read first)',
      job.value > (job.through - FIRST) / (END - FIRST), True)
check('made', (wait(lambda: ended), ended), (True, [(True, '')]))
check('every frame', store.frames(job.key), list(range(FIRST, END)))
check('the last is drawn now, and the box is whole', (drawn(END - 1), timeline._video_box_passes(BOX, layer)),
      (True, timeline._PLAIN_BOX_PASS))
told = [store.patch(job.key, frame) for frame in range(FIRST, END)]
pile(('mock-patch/invert', {}))
whole, ended = start()
wait(lambda: ended)
check('the same as made at one go', [store.patch(whole.key, frame) for frame in range(FIRST, END)] == told, True)

print('changed since: the frames finished are the new ones, the rest the ones before')
pile(('mock-patch/steady', {'pace': 151}))
job, ended = start()
wait(lambda: job.through >= FIRST + 3)
painter.layers(FIRST / 25 + 0.001)
wait(lambda: not painter.asked)
painter.layers(FIRST / 25 + 0.001)
check('a finished one from the new render', painter.shown[layer['id']][2], job.key)
drawn(END - 1)
check('a coming one from the one before', painter.shown[layer['id']][2], whole.key)

print('stopped')
video_layer_render.cancel(layer)
wait(lambda: ended)
check('nothing of it kept or drawn from', (ended, store.frames(job.key), store.render(job.key),
                                           video_layer_render.frame_made(job.key, FIRST),
                                           [item for item in painter.images if item[0] == job.key]),
      ([(False, '')], [], None, False, []))

print('the playhead on a frame still to come: it is made beside the render')
automatic = video_layer_render.automatic
painter.latest_keys.clear()
layer['id'] = 'never-made'      # no render from before to stand in for it
pile(('mock-patch/steady', {'pace': 400}))
job, ended = start()
wait(lambda: job.through > FIRST)
session.SUBTITLE.position = 25 / 25.0
automatic.tick()
check('moving: not yet', video_layer_render._ahead, {})
automatic.tick()
beside = video_layer_render._ahead.get(layer['id'])
check('at rest: a glimpse of that frame', beside and beside.glimpse, 25)
automatic.tick()
check('one at a time', list(video_layer_render._ahead.values()), [beside])
check('drawn while the render has not come to it', (wait(lambda: not video_layer_render._ahead, 10), drawn(25),
                                                    job.through <= 25, bool(ended)), (True, True, True, False))
through = job.through
check('and the render goes on', wait(lambda: job.through > through), True)
automatic.tick()
check('made once', video_layer_render._ahead, {})
session.SUBTITLE.position = FIRST / 25.0
automatic.tick(), automatic.tick()
check('a finished frame needs none', video_layer_render._ahead, {})
session.SUBTITLE.position = 27 / 25.0
automatic.tick(), automatic.tick()
beside = video_layer_render._ahead.get(layer['id'])
check('moved on: the next one', beside and beside.glimpse, 27)
pile(('mock-patch/steady', {'pace': 401}))
automatic.tick()
check('the layer changed: both stopped', (wait(lambda: ended, 10), wait(lambda: not video_layer_render._ahead, 10),
                                          ended), (True, True, [(False, '')]))
automatic.tick()
check('and the playhead\'s frame first again', video_layer_render.job_for(layer).glimpse, 27)
wait(lambda: not video_layer_render._jobs)

print('patches.json has the last word')
pile(('mock-patch/steady', {'pace': 60, 'recant': True}))
job, ended = start()
check('shown at first', (wait(lambda: job.through > FIRST), FIRST in store.frames(job.key)), (True, True))
wait(lambda: ended)
check('gone in the end', (ended, store.frames(job.key)), ([(True, '')], list(range(FIRST + 1, END))))
pile(('mock-patch/steady', {'pace': 40, 'stray': True}))
job, ended = start()
wait(lambda: ended)
check('a part that is not there: shown when whole', (ended, job.through, store.frames(job.key)),
      ([(True, '')], FIRST, list(range(FIRST, END))))

print('a pile')
pile(('mock-patch/invert', {}), ('mock-patch/steady', {'pace': 100}))
job, ended = start()
wait(lambda: job.through >= FIRST + 3)
early = store.patch(job.key, FIRST)
wait(lambda: ended)
check('laid over the effect before it, as in the end', (ended, early == store.patch(job.key, FIRST), early is not None),
      ([(True, '')], True, True))
pile(('mock-patch/steady', {'pace': 40}), ('mock-patch/invert', {}))
job, ended = start()
wait(lambda: ended)
check('one that is not the last shows nothing: more is to come over it', (ended, job.through), ([(True, '')], FIRST))

print('masks and full-size renders are used whole')
pile(('mock-patch/steady', {'pace': 30}))
full = video_layer_render.make(layer, full=True)
ended = []
full.finished.connect(lambda *found: ended.append(found))
wait(lambda: ended)
check('full size', (ended, full.through), ([(True, '')], FIRST))
layer['role'] = 'mask'
job, ended = start()
wait(lambda: ended)
check('a mask', (ended, job.through), ([(True, '')], FIRST))
del layer['role']

print('Subtitld\'s own')
from subtitld.modules import video_layer_blur  # noqa: E402
real_monotonic = time.monotonic


class _Hurried:
    """time, its clock running fast in video_layer_blur: every look at the folder is one to tell at."""
    sleep = staticmethod(time.sleep)

    @staticmethod
    def monotonic():
        return real_monotonic() * 1000


video_layer_blur.time = _Hurried
layer['end'] = 3.0
pile((video_layer_builtin.BLUR, {'strength': 60}))
seen, last = [], 75
publish = video_layer_render.Job._publish
video_layer_render.Job._publish = lambda self, before, patches, through: (
    publish(self, before, patches, through), seen.append(self.through))[0]
job, ended = start()
wait(lambda: ended)
video_layer_render.Job._publish = publish
video_layer_blur.time = time
check('Blur tells its frames as FFmpeg writes them', (ended, bool(seen) and seen[0] < last, seen == sorted(seen)),
      ([(True, '')], True, True))
check('and all are there, each a whole picture',
      (store.frames(job.key), all(store.patch(job.key, frame)[5][:4] in (b'RIFF', b'\x89PNG')
                                  for frame in range(FIRST, last))), (list(range(FIRST, last)), True))
pile((video_layer_builtin.FILL, {}))
check('Fill is drawn from its settings: its box whole, made or not',
      (video_layer_render.state(layer) == video_layer_render.READY, timeline._video_box_passes(BOX, layer)),
      (False, timeline._PLAIN_BOX_PASS))

print('left by an app that quit')
store.begin('old', '', 25, 8, 8, 0, 5)
store.begin('now', '', 25, 8, 8, 0, 5)
store._db().execute('UPDATE renders SET made_at = 1 WHERE key = ?', ('old',))
store._db().commit()
video_layer_store.close_all()
again = video_layer_store.for_media(fingerprint)
check('goes after a day', (again.render('old'), again.render('now') is not None), (None, True))

painter.close()
get_manager().shutdown() if hasattr(get_manager(), 'shutdown') else None
print(f'\n{len(fails)} failed' if fails else '\nall passed')
sys.exit(1 if fails else 0)
