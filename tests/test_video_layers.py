"""Video layers (VIDEO_LAYERS_PLAN.md): cues of their own kind that change
the picture. M1: the kind and its helpers, USF keeping them in its metadata
(where an older Subtitld looks for nothing of theirs), the formats of
subtitles leaving them out, and editing keeping each layer on its lane.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import cue_kinds, file_io, session, subtitles, usf, xmltree
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = {}
session.VIDEO = {'duration': 100.0}
session.SUBTITLE = Subtitle(segments=[])

print('the kind')
layer = cue_kinds.new_video_layer(12, 15.4, layer=2, effect='addon-x/blur', settings={'amount': 3},
                                  region={'x': 0.8, 'y': 0.05, 'w': 0.15, 'h': 0.1}, text='Logo')
check('new', {k: layer[k] for k in ('kind', 'start', 'end', 'layer', 'text')},
      {'kind': 'video', 'start': 12.0, 'end': 15.4, 'layer': 2, 'text': 'Logo'})
check('its pile: the one effect, its settings', [(e['id'], e['settings'], bool(e['uid'])) for e in layer['effects']],
      [('addon-x/blur', {'amount': 3}, True)])
cues = [{'start': 1, 'end': 2, 'text': 'a'}, layer, {'kind': 'title', 'start': 0, 'end': 5, 'text': 't'},
        cue_kinds.new_mark(3, 'm')]
check('kind_of', [cue_kinds.kind_of(c) for c in cues], ['subtitle', 'video', 'title', 'mark'])
check('Segment.kind()', [s.kind() for s in Subtitle(segments=cues).segments], ['subtitle', 'video', 'title', 'mark'])
check('subtitles() leaves it out', [c['text'] for c in cue_kinds.subtitles(cues)], ['a'])
check('draws no text', [cue_kinds.draws_text(c) for c in cues], [True, False, True, False])

print('layers and regions')
check('layer number clamped', [cue_kinds.layer_number(v) for v in (0, 1, '3', 500, None, 'x')], [1, 1, 3, 99, 1, 1])
check('region clamped into the picture', cue_kinds.clean_region({'x': 0.9, 'y': -1, 'w': 0.5, 'h': 0.2}),
      {'x': 0.9, 'y': 0.0, 'w': 0.1, 'h': 0.2})
check('no area, no region', [cue_kinds.clean_region(r) for r in ({'x': 0.1, 'y': 0.1, 'w': 0, 'h': 1}, None, {'x': 1},
                                                                  {'x': float('nan'), 'y': 0, 'w': 1, 'h': 1})],
      [None, None, None, None])
low = cue_kinds.new_video_layer(10, 14, layer=1, region={'x': 0.7, 'y': 0, 'w': 0.3, 'h': 0.3})
apart = cue_kinds.new_video_layer(10, 14, layer=1, region={'x': 0, 'y': 0.8, 'w': 0.3, 'h': 0.2})
later = cue_kinds.new_video_layer(20, 30, layer=1)
anywhere = cue_kinds.new_video_layer(13, 14, layer=1)
above = cue_kinds.new_video_layer(11, 13, layer=3, region={'x': 0.75, 'y': 0.02, 'w': 0.1, 'h': 0.1})
segments = [layer, low, apart, later, anywhere, above]
check('layer numbers', cue_kinds.layer_numbers(segments), [1, 2, 3])
check('below: overlapping in time and picture, lowest first',
      [id(c) for c in cue_kinds.below(layer, segments)], [id(low), id(anywhere)])
check('below the top one (lowest layer first; one that starts as it ends is not under it)',
      [id(c) for c in cue_kinds.below(above, segments)], [id(low), id(layer)])
check('nothing below the lowest', cue_kinds.below(low, segments), [])

print('USF keeps them in its metadata')
project = [
    {'id': 's1', 'start': 1.0, 'end': 3.0, 'text': 'Hello', 'speaker': 'A', 'translations': {'pt-br': 'Olá'}},
    dict(layer, id='v1'),
    dict(cue_kinds.new_video_layer(0.4, 2.0), id='v2'),
    {'id': 't1', 'kind': 'title', 'start': 0.5, 'end': 4.0, 'text': 'Lisbon', 'title_theme': 'subtitld.plain'},
]
content = usf.USFWriter().write(project, language='en-us')
tree = xmltree.parse(content, prefixes={usf.SUBTITLDCC_NAMESPACE: 'subtitldcc'})
in_blocks = [element.attrs.get('subtitldcc:kind') for block in tree.find_all('subtitles')
             for element in block.find_all('subtitle', recursive=False)]
check('not a <subtitle> in any block (an older Subtitld shows none)', 'video' in in_blocks, False)
check('the subtitle and the title still are', sorted(k or 'subtitle' for k in in_blocks),
      ['subtitle', 'subtitle', 'title', 'title'])  # the primary block and the pt-br one
meta = tree.find('metadata')
check('in <metadata>', len(meta.find('video-layers').find_all('video-layer')), 2)
reader = usf.USFReader()
back = {s['id']: s for s in reader.read(content)}
check('read back', {k: back['v1'].get(k) for k in ('kind', 'start', 'end', 'layer', 'effects', 'region', 'text')},
      {k: layer[k] for k in ('kind', 'start', 'end', 'layer', 'effects', 'region', 'text')})
check('a bare one', {k: back['v2'].get(k) for k in ('layer', 'effects', 'region', 'text')},
      {'layer': 1, 'effects': [], 'region': None, 'text': ''})
from subtitld.modules import video_layer_chain
piled = dict(layer, id='v9')
video_layer_chain.set_effects(piled, [{'uid': 'a', 'id': 'subtitld/fill', 'settings': {'kind': 'color'}},
                                      {'uid': 'b', 'id': 'addon-x/blur', 'settings': {'amount': 2}, 'enabled': False}])
again = usf.USFReader().read(usf.USFWriter().write([piled]))[0]
from subtitld.modules import video_layer_builtin  # noqa: E402
svg_text = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:subtitld="https://subtitld.org/ns/shapes" viewBox="0 0 10 10">'
            '<rect x="1" y="1" width="4" height="4" fill="#ff0000" subtitld:softness="3"/>'
            '<path d="M0 0 L5 0 Z" fill="black"/></svg>')
shaped = dict(cue_kinds.new_video_layer(1, 2, layer=1), id='sh')
video_layer_chain.set_effects(shaped, [video_layer_chain.new_entry(video_layer_builtin.SHAPES, {'svg': svg_text})])
shaped_again = usf.USFReader().read(usf.USFWriter().write([shaped]))[0]
check('a Shapes SVG kept as it was through USF', shaped_again['effects'][0]['settings']['svg'], svg_text)
check('a pile of two, one switched off, read back in order', again['effects'], piled['effects'])
older = usf.USFWriter().write([dict(cue_kinds.new_video_layer(1, 2, layer=1), id='o')]).replace(
    'id="o"', 'id="o" effect="addon-x/old"').replace(
    'stop="00:00:02.000"/>', 'stop="00:00:02.000">{"settings":{"amount":7}}</subtitldcc:video-layer>', 1)
read_older = [s for s in usf.USFReader().read(older) if s.get('kind') == 'video']
check('a layer written before piles: a pile of its one effect',
      [(e['id'], e['settings']) for s in read_older for e in s['effects']], [('addon-x/old', {'amount': 7})])
check('in start order with the rest', [s['id'] for s in reader.read(content)], ['v2', 't1', 's1', 'v1'])
check('translations untouched', back['s1'].get('translations'), {'por': 'Olá'})
check('no subtitles at all: the layers still read',
      [s['kind'] for s in usf.USFReader().read(usf.USFWriter().write([dict(layer, id='v1')]))], ['video'])
check('the namespace is declared', 'xmlns:subtitldcc' in usf.USFWriter().write([dict(layer, id='v1')]), True)
broken = content.replace('start="00:00:12.000"', 'start="nonsense"') if isinstance(content, str) else content
check('a layer with times that do not read is left out',
      sorted(s['id'] for s in usf.USFReader().read(broken) if s.get('kind') == 'video'), ['v2'])

print('formats of subtitles leave them out')
session.SUBTITLE = Subtitle(segments=project)
folder = tempfile.mkdtemp()
session.FORMAT = {'format': 'SRT', 'options': {}}
file_io.save_file(os.path.join(folder, 'a.srt'), 'SRT')
srt_text = open(os.path.join(folder, 'a.srt'), encoding='utf-8').read()
check('SRT: the subtitle alone', (srt_text.count('-->'), 'Logo' in srt_text), (1, False))
session.FORMAT = {'format': 'ASS', 'options': {'titles': True}}
file_io.save_file(os.path.join(folder, 'a.ass'), 'ASS')
ass_text = open(os.path.join(folder, 'a.ass'), encoding='utf-8').read()
check('ASS with titles: no layer', ('Lisbon' in ass_text, 'Logo' in ass_text), (True, False))
check('the session keeps them', len(session.SUBTITLE.segments), 4)

print('editing keeps a layer on its lane')
one = dict(cue_kinds.new_video_layer(0, 10, layer=1), id='a')
two = dict(cue_kinds.new_video_layer(5, 8, layer=2), id='b')
session.SUBTITLE = Subtitle(segments=[{'id': 's', 'start': 0, 'end': 20, 'text': 'x'}, one, two])
one, two = session.SUBTITLE.segments[1], session.SUBTITLE.segments[2]
check('lane: its layer', [c['id'] for c in subtitles.lane_segments(two)], ['b'])
added = subtitles.add_subtitle(position=6.0, duration=2.0,
                               kind_fields={'kind': 'video', 'layer': 1, 'effects': []})
check('added on layer 1 trims the one before it on layer 1, not layer 2', (one['end'], two['end']), (6.0, 8.0))
check('the new one', (added['kind'], added['layer'], added['start']), ('video', 1, 6.0))
session.SUBTITLE.segments.remove(added)
one['end'] = 10.0
one['region'] = {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}
video_layer_chain.set_effects(one, [{'uid': 'k', 'id': 'addon-x/blur', 'settings': {'amount': 1}}])
subtitles.slice_subtitle(selected_subtitle=one, position=4.0)
halves = [c for c in session.SUBTITLE.segments if c.get('kind') == 'video' and cue_kinds.layer_of(c) == 1]
check('cut in two, both halves keep the layer, effect and region',
      [(round(c['start'], 3), c['layer'], c['effects'][0]['id'], c['region']) for c in halves],
      [(0, 1, 'addon-x/blur', {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}),
       (4.0, 1, 'addon-x/blur', {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})])
check('the region is a copy, not shared', halves[0]['region'] is halves[1]['region'], False)
check('and the pile, to its settings', halves[0]['effects'][0]['settings'] is halves[1]['effects'][0]['settings'], False)
check('subtitle under the playhead is never a layer', subtitles.subtitle_under_current_position(5.0)['id'], 's')

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
