"""A subtitle timed word by word, burned into a video: it reaches the
drawing with its pieces (export_options.prepare's keep_timing, which the
burn asks for), and a style that is not animated draws it a picture from
each word's start and a frame each while a word wipes or pops in
(subtitle_pictures.moments), as the preview draws it.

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
from subtitld.interface import subtitle_pictures
from subtitld.modules import bounce, burned_video, config, export_options, session, subtitle_styles
from subtitld.modules.segment import Segment, Subtitle, text_of, timed_pieces

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'test.config')
session.SUBTITLE = Subtitle(segments=[])
pieces = [{'text': '{\\an8}The ', 'start': 0.0, 'end': 0.4, 'level': 'word'},
          {'text': 'skies ', 'start': 0.4, 'end': 1.0, 'level': 'word'},
          {'text': 'are', 'start': 2.0, 'end': 2.5, 'level': 'word'}]
timed = Segment({'start': 10.0, 'end': 13.0, 'text': pieces, 'speaker': 'Ana',
                 'translations': {'pt-br': 'Os céus'}})

print('prepared for a burn')
kept = export_options.prepare([timed], {}, clamp=False, keep_timing=True)[0]
check('the pieces kept', timed_pieces(kept), pieces)
check('a copy of them', kept['text'] is not pieces and kept['text'][0] is not pieces[0], True)
check('the default still flattens', export_options.prepare([timed], {})[0]['text'], '{\\an8}The skies are')
named = export_options.prepare([timed], {'speakers': 'prefix'}, keep_timing=True)[0]['text']
check('a speaker: a piece that takes no time, after the codes',
      [(p['text'], p['start'], p['end']) for p in named[:2]], [('{\\an8}Ana: ', 0.0, 0.0), ('The ', 0.0, 0.4)])
check('the original untouched', pieces[0]['text'], '{\\an8}The ')
check('shown with its translation: text',
      export_options.prepare([timed], {'text': 'both', 'language': 'pt-br'}, keep_timing=True)[0]['text'],
      '{\\an8}The skies are\nOs céus')
check('the translation alone: text',
      export_options.prepare([timed], {'text': 'translation', 'language': 'pt-br'}, keep_timing=True)[0]['text'],
      'Os céus')
check('formatting removed: text', export_options.prepare([timed], {'formatting': 'remove'}, keep_timing=True)[0]['text'],
      'The skies are')
check('revealed: a copy a word', [text_of(c) for c in export_options.prepare([timed], {'timed': 'reveal'}, keep_timing=True)],
      ['{\\an8}The', '{\\an8}The skies', '{\\an8}The skies are'])

print('the burn asks for them')
seen = {}


def write_video(output, container, segments, **kwargs):
    seen['segments'] = segments


original = burned_video.write_video
burned_video.write_video = write_video
try:
    bounce._write_captioned_video('in.mp4', 'out.mp4', 'BURN MP4', {}, [timed],
                                  {'width': 1280, 'height': 720, 'framerate': 25, 'duration': 20})
finally:
    burned_video.write_video = original
check('burned in with its pieces', timed_pieces(seen['segments'][0]), pieces)

print('the moments a style that is not animated draws')
plain = Segment({'start': 10.0, 'end': 13.0, 'text': 'The skies are'})
check('untimed: one picture', subtitle_pictures.moments(plain, 25, 'subtitld.classic'), [(10.0, 10.0, 13.0)])
check('for a file (no fps): one picture', subtitle_pictures.moments(timed, None, 'subtitld.classic'),
      [(10.0, 10.0, 13.0)])
subtitle_styles.set_value('karaoke_effect', 'fill', 'subtitld.classic')
check('fill: a picture from each word', [(round(a, 3), round(b, 3)) for _at, a, b in
                                         subtitle_pictures.moments(timed, 25, 'subtitld.classic')],
      [(10.0, 10.4), (10.4, 12.0), (12.0, 13.0)])
subtitle_styles.set_value('karaoke_effect', 'wipe', 'subtitld.classic')
shots = subtitle_pictures.moments(timed, 25, 'subtitld.classic')
check('wipe: a frame each through the words, then held',
      (len(shots), round(shots[24][1], 3), round(shots[25][1], 3), round(shots[25][2], 3),
       round(shots[26][1], 3), round(shots[-1][2], 3)),
      (40, 10.96, 11.0, 12.0, 12.0, 13.0))
check('wipe: each drawn at its own moment', all(at == begin for at, begin, _until in shots), True)
check('wipe: one after the other', all(abs(a[2] - b[1]) < 1e-9 for a, b in zip(shots, shots[1:])), True)
own = Segment(dict(timed, text=[dict(p, effect='pop') for p in pieces]))
popped = subtitle_pictures.moments(own, 25, 'subtitld.classic')
check("a piece's own effect (pop): frames for its first 0.15 s only",
      [(round(a, 2), round(b, 2)) for _at, a, b in popped][:5], [(10.0, 10.04), (10.04, 10.08), (10.08, 10.12),
                                                                 (10.12, 10.15), (10.15, 10.4)])

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
