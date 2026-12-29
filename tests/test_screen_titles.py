"""Titles told from subtitles among the text read off a picture (modules.screen_titles), what belongs to one
title, and a cue turned into a title and back (modules.title_themes). The scans are made up: lines of text at
known places and times, as screen_text.scan gives them.

Standalone script, like the other suites here. It puts this checkout's src/ on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from subtitld.modules import cue_kinds, keyframes, markup, position, screen_text, screen_titles, title_themes  # noqa: E402
from subtitld.modules.screen_titles import LEAVE, SUBTITLE, TITLE  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


RATE, SIZE = 25.0, (1280, 720)


class Line:
    """A closed line as the scan gives it."""
    fades = None

    def __init__(self, number, start, end, x, y, w, h, angle=0.0, move=(0, 0)):
        self.number, self.start, self.end = number, int(start * RATE), int(end * RATE)
        self.looks = [(frame, x + move[0] * (frame - self.start), y + move[1] * (frame - self.start), w, h, angle, 1.0)
                      for frame in range(self.start, self.end, 4)]


def scan(rows):
    """rows: (text, start, end, x, y, w, h[, angle[, move]])"""
    lines = [Line(number, *row[1:]) for number, row in enumerate(rows)]
    texts = {number: row[0] for number, row in enumerate(rows)}
    return screen_text.Scan(lines, SIZE, RATE, 'made up', 0, 0), texts, {number: 1.0 for number in texts}


def told(rows, **options):
    return screen_titles.sort_out(*scan(rows), options)


SAID = ['Where were you last night?', 'I went down to the harbour.', 'Nobody saw you there.', 'It was raining, as always.',
        'Then who took the boat?']
SPOKEN = [(text, 2 * n + 1, 2 * n + 2.8, 640, 640, 420, 34) for n, text in enumerate(SAID)]

print('Subtitles and titles')
found = told(SPOKEN + [('LISBON, 1755', 3, 6, 300, 200, 380, 60)])
check('the run is subtitles', [one.kind for one in found if one.text in SAID], [SUBTITLE] * 5)
check('... for sure', all(one.sure for one in found), True)
check('the other is a title', [(one.text, one.kind) for one in found if one.kind == TITLE], [('LISBON, 1755', TITLE)])
title = next(one for one in found if one.kind == TITLE)
check('at its time', (title.cue['start'], title.cue['end']), (3.0, 6.0))

found = told([('MARIA SOUZA', 2, 6, 300, 560, 360, 60), ('Marine biologist', 2.1, 6, 262, 612, 284, 26)] + SPOKEN)
titles = [one for one in found if one.kind == TITLE]
check('a big name over a small role is one title', [one.text for one in titles], ['MARIA SOUZA\nMarine biologist'])
check('its biggest line first', [line.text for line in titles[0].lines], ['MARIA SOUZA', 'Marine biologist'])

found = told([('Chapter one', 2, 4, 400, 300, 380, 50), ('Chapter one', 4.2, 7, 402, 301, 380, 50)])
check('lost at a shot change, one title', [(one.text, one.start, one.end) for one in found if one.kind == TITLE],
      [('Chapter one', 50, 175)])
found = told([('Chapter 1', 2, 4, 400, 300, 380, 50), ('Chapter 2', 4.2, 7, 400, 300, 380, 50)])
check('two numbers, two titles', [one.text for one in found if one.kind == TITLE], ['Chapter 1', 'Chapter 2'])
found = told([('EXIT NOW', 2, 6, 400, 300, 380, 50, 8.0), ('Bakery', 2, 6, 700, 300, 180, 50, 0.0, (3, 2))])
check('leaning, and moving with the camera: left out', [one.kind for one in found], [LEAVE, LEAVE])
found = told([('Flash', 2, 2.8, 400, 300, 380, 50)])
check('too short to make again: left out, unsure', [(one.kind, one.sure) for one in found], [(LEAVE, False)])
found = told([('MY CHANNEL', 10 * n, 10 * n + 3, 1100, 60, 200, 26) for n in range(4)])
check('a mark that keeps coming back: left out', {one.kind for one in found}, {LEAVE})
found = told([(f'Place {chr(65 + n)}{chr(66 + n)}{chr(67 + n)}', 5, 9, 120 + 200 * (n % 5), 120 + 160 * (n // 5), 100, 22) for n in range(14)])
check('the names on a map: left out', {one.kind for one in found}, {LEAVE})
found = told([('No subtitles here', 3, 6, 640, 660, 420, 34)])
check('one alone where subtitles stand: a subtitle, unsure', [(one.kind, one.sure) for one in found], [(SUBTITLE, False)])
found = told([('Directed by', 1, 5, 640, 600, 300, 30, 0.0, (0, -4)), ('Somebody Else', 1, 5, 640, 650, 300, 30, 0.0, (0, -4))])
check('credits scrolling stay subtitles', {one.kind for one in found}, {SUBTITLE})
every = SPOKEN + [('LISBON, 1755', 3, 6, 300, 200, 380, 60), ('EXIT NOW', 2, 6, 900, 300, 280, 50, 8.0)]
check('nothing found is lost', sorted(one.text for one in told(every)), sorted(row[0] for row in every))
check('nothing read, nothing found', told([]), [])

found = told(SPOKEN + [('LISBON, 1755', 3, 6, 300, 200, 380, 60)], remove='addon/effect')
check('each with the layer that removes it', all(one.layer and one.layer['kind'] == 'video' for one in found), True)
check('... over its own time', all(one.layer['start'] == one.cue['start'] for one in found), True)
check('subtitles look alike', screen_titles.look_alike(*[one for one in found if one.kind == SUBTITLE][:2]), True)
check('a title and a subtitle do not', screen_titles.look_alike(next(o for o in found if o.kind == SUBTITLE), next(o for o in found if o.kind == TITLE)), False)
title = title_themes.make_title(dict(next(one for one in found if one.kind == TITLE).cue))
screen_titles.leave_what_is_there(found, [title])
check('a title there already is left out', [(one.kind, one.there) for one in found if one.text == 'LISBON, 1755'], [(LEAVE, True)])

print('A subtitle made a title, and back')
cue = {'id': 'x1', 'start': 1.0, 'end': 3.0, 'text': '{\\an7}<i>Lisbon</i>, 1755', 'speaker': 'A',
       'translations': {'pt': 'Lisboa, 1755'}, 'position': {'h': '5%', 'v': '8%'}}
title = title_themes.make_title(cue)
check('the same cue', title is cue and cue['id'], 'x1')
check('a title of the theme in use', (cue_kinds.kind_of(cue), cue['title_theme']), (cue_kinds.TITLE, title_themes.current_id()))
check('its words and place', (cue['text'], cue['position']), ('{\\an7}Lisbon, 1755', {'h': '5%', 'v': '8%'}))
check('its translation kept, its speaker gone', (cue['translations'], 'speaker' in cue), ({'pt': 'Lisboa, 1755'}, False))
title_themes.make_subtitle(cue)
check('and back', {key: value for key, value in cue.items()},
      {'id': 'x1', 'start': 1.0, 'end': 3.0, 'text': '{\\an7}Lisbon, 1755', 'translations': {'pt': 'Lisboa, 1755'},
       'position': {'h': '5%', 'v': '8%'}})
cue = title_themes.make_title({'start': 1.0, 'end': 3.0, 'text': 'Down here'})
check('bottom centre is said', cue['text'], '{\\an2}Down here')
check('... and unsaid again', title_themes.make_subtitle(cue)['text'], 'Down here')
cue = {'start': 1.0, 'end': 3.0, 'text': 'Moves'}
keyframes.store(cue, {'position.v': [{'t': 0.0, 'value': '8%'}, {'t': 1.0, 'value': '20%'}],
                      'appearance.scale': [{'t': 0.0, 'value': 1.0}, {'t': 1.0, 'value': 2.0}]})
title_themes.make_title(cue)
check('only the keys a title can have', list(keyframes.of(cue) or {}), ['position.v'])
check('one with a dub stays a subtitle', title_themes.can_be_title({'start': 0, 'end': 1, 'text': 'a', 'dubbing': [{'uid': 'd'}]}), False)
check('a title is not made one again', title_themes.can_be_title(cue), False)

print(f'\n{len(fails)} failed: {fails}' if fails else '\nALL PASS')
sys.exit(1 if fails else 0)
