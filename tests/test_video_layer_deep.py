"""Many video layers over one another, as text taken out of the picture makes
them: each layer's render key is worked out once a pass (video_layers.one_pass),
not once for every way down through the layers below it, which doubled with
each layer and froze the window. The keys themselves are as they were."""
import hashlib
import json
import os
import random
import sys
import tempfile
import time

FOLDER = tempfile.mkdtemp()
for name in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[name] = os.path.join(FOLDER, name)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from subtitld.modules import cue_kinds, video_layer_chain, video_layer_masks, video_layer_place, video_layers  # noqa: E402

failures = 0


def check(name, got, want):
    global failures
    if got != want:
        failures += 1
    print(('ok  ' if got == want else 'FAIL') + f' {name}' + ('' if got == want else f': {got!r}, not {want!r}'))


def layer(number, start, end, **more):
    region = more.pop('region', {'x': 0.1, 'y': 0.1, 'w': 0.5, 'h': 0.5})
    return {'kind': cue_kinds.VIDEO, 'id': f'{number}-{start}', 'layer': number, 'start': start, 'end': end, 'text': '',
            'region': region, 'effects': [{'id': 'a/b', 'uid': 'u', 'settings': {'n': number}}], **more}


def plainly(cue, segments, full=False):
    """The key as it is defined, each one below worked out anew."""
    below = []
    for other in cue_kinds.below(cue, segments):
        key = plainly(other, segments, full)
        masked = video_layer_masks.signature(other, segments, 'media', 25.0, full=full)
        placed = video_layer_place.signature(other)
        entry = {'key': key}
        if masked is not None:
            entry['mask'] = masked
        if placed is not None:
            entry['place'] = placed
        below.append(key if len(entry) == 1 else entry)
    what = {'v': video_layers.KEY_VERSION, 'media': 'media', 'fps': 25.0, 'effects': video_layer_chain.key_part(cue),
            'size': 'full' if full else video_layers.PREVIEW_HEIGHT, 'region': cue_kinds.clean_region(cue.get('region')),
            'frames': list(video_layers.frame_range(cue, 25.0)), 'below': below}
    text = json.dumps(what, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:40]


# The keys are what they were, whichever way they are asked for.
chance = random.Random(7)
wrong = 0
for _round in range(25):
    segments = []
    for number in range(1, 9):
        start = round(chance.uniform(0, 4), 2)
        segments.append(layer(number, start, round(start + chance.uniform(0.5, 4), 2), region={
            'x': round(chance.uniform(0, 0.5), 2), 'y': round(chance.uniform(0, 0.5), 2), 'w': 0.4, 'h': 0.4}))
    segments.append(layer(9, 0.0, 9.0, role=cue_kinds.MASK_ROLE))
    chance.choice(segments[:8])['mask'] = {'id': segments[8]['id']}
    chance.shuffle(segments)
    for full in (False, True):
        shared = video_layers.keys(segments, 'media', 25.0, full=full)
        for cue in segments:
            want = plainly(cue, segments, full)
            wrong += video_layers.render_key(cue, segments, 'media', 25.0, full=full) != want
            wrong += shared[id(cue)] != want
check('the keys are as they are defined', wrong, 0)

# 40 layers over one another: a million million ways down.
deep = [layer(number, 0.0, 10.0) for number in range(1, 41)]
asked = {'n': 0}
work_out = video_layers._work_out_key


def counted(*args):
    asked['n'] += 1
    if asked['n'] > 5000:
        raise RuntimeError('worked out over and over')
    return work_out(*args)


video_layers._work_out_key = counted
began = time.monotonic()
found = video_layers.keys(deep, 'media', 25.0)
print(f'     40 deep in {time.monotonic() - began:.3f} s')
check('each worked out once', (asked['n'], len(set(found.values()))), (40, 40))
asked['n'] = 0
with video_layers.one_pass():
    for _again in range(3):
        for cue in deep:
            video_layers.render_key(cue, deep, 'media', 25.0)
check('once in a pass, however often asked', asked['n'], 40)
video_layers._work_out_key = work_out

# Nothing is kept past the pass: a change made after it counts.
top = video_layers.render_key(deep[-1], deep, 'media', 25.0)
deep[0]['effects'][0]['settings']['n'] = 'changed'
check('a change to the lowest is seen by the highest', video_layers.render_key(deep[-1], deep, 'media', 25.0) != top, True)
try:
    with video_layers.one_pass():
        video_layers.render_key(deep[0], deep, 'media', 25.0)
        raise ValueError
except ValueError:
    pass
check('nor past one that failed', getattr(video_layers._pass, 'keys', None), None)

print('all passed' if not failures else f'{failures} FAILED')
sys.exit(1 if failures else 0)
