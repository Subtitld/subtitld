"""A theme file's animations as tracks with keys, for the title editor's
timeline (interface/title_timeline.py, TITLE_EDITOR_PLAN.md).

`Motion(design)` reads them from a theme_design.Design and changes them
through it, so a change is a small replacement in the text here too. The CSS
is the only copy of anything: a track is an entry of an element's `animation`
and the @keyframes it names, in the intro ('in') or, under `.theme-out`, in
the outro ('out').

    #card { animation: card-opacity-in 400ms 100ms both; }
    @keyframes card-opacity-in { 0% { opacity: 0; animation-timing-function: ease-out; } }

A track is of an element, or of each of its lines, words or letters (`each`),
which start one after the other by their number (`step`). A key the file does
not write (the 100% above) is the element's own look: the intro ends there and
the outro starts there, so the middle is the element's own CSS.

An animation other elements share is read as any other. The first change makes
the element's own copy of it, and the others keep theirs. One this does not
understand (a loop, a time worked out from a setting) is `locked`: shown, and
changed in the code only.

Times are milliseconds from the start of the part the track is in.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache

from subtitld.modules import keyframes, theme_design, theme_doc
from subtitld.modules.theme_design import split_top

IN, OUT = 'in', 'out'
WHOLE, LINE, WORD, CHAR, BEFORE, AFTER = '', 'line', 'word', 'char', 'before', 'after'
LEVELS = ('none', 'lines', 'words', 'chars')            # a manifest's `slice`, each with the ones before it
DEEP = {LINE: 1, WORD: 2, CHAR: 3}
COUNTED = {LINE: 'lines', WORD: 'words', CHAR: 'chars'}
EASE = 'animation-timing-function'
# What a property is with nothing said of it.
PLAIN = {'translate': '0 0', 'rotate': '0deg', 'scale': '1', 'opacity': '1', 'clip-path': 'inset(-40px -40px -40px -40px)',
         'letter-spacing': '0px', 'border-radius': '0px'}
MOST = 60000                    # an intro's or outro's length (modules.themes.MAX_TIMING)
NEAR = 8                        # a key this near the moment is the one meant

# --- an `animation` value ----------------------------------------------

_LONG = {'animation-name': 'name', 'animation-duration': 'duration', EASE: 'ease', 'animation-delay': 'delay',
         'animation-iteration-count': 'count', 'animation-direction': 'direction', 'animation-fill-mode': 'fill',
         'animation-play-state': 'state'}
_USUAL = {'name': 'none', 'duration': '0s', 'ease': 'ease', 'delay': '0s', 'count': '1', 'direction': 'normal',
          'fill': 'none', 'state': 'running'}
_WORDS = {'ease': re.compile(r'(?:linear|ease|ease-in|ease-out|ease-in-out|step-start|step-end)$|(?:cubic-bezier|steps|linear)\('),
          'count': re.compile(r'infinite$|\d*\.?\d+$'),
          'direction': re.compile(r'(?:normal|reverse|alternate|alternate-reverse)$'),
          'fill': re.compile(r'(?:forwards|backwards|both)$'), 'state': re.compile(r'(?:running|paused)$')}
_TIME = r'([-+]?(?:\d+\.?\d*|\.\d+))(ms|s)'
_IMPORTANT = re.compile(r'\s*!\s*important\s*$', re.I)


def ms(text):
    """The milliseconds of "700ms" or ".7s"; None for anything else."""
    found = re.fullmatch(_TIME, (text or '').strip())
    return float(found.group(1)) * (1000 if found.group(2) == 's' else 1) if found else None


def css_ms(value):
    return f'{round(value)}ms'


def _pieces(text, mark):
    """[(start, end)] of what stands between each `mark` outside brackets and
    strings, trimmed."""
    out, depth, quote, start = [], 0, '', 0
    for i, c in enumerate(text + mark):
        if i < len(text):
            if quote:
                quote = '' if c == quote else quote
                continue
            if c in '"\'':
                quote = c
                continue
            depth += (c == '(') - (c == ')')
        if (c == mark or mark == ' ' and c.isspace()) and (not depth or i == len(text)):
            a, b = start, i
            while a < b and text[a].isspace():
                a += 1
            while b > a and text[b - 1].isspace():
                b -= 1
            if b > a:
                out.append((a, b))
            start = i + 1
    return out


@lru_cache(maxsize=512)
def entries(text):
    """[{part: (start, end)}] of an `animation` value: where each entry has
    its name, times and the rest. An entry with something not known has
    'odd'."""
    out = []
    for a, b in _pieces(_IMPORTANT.sub('', text), ','):
        entry = {'all': (a, b)}
        for c, d in _pieces(text[a:b], ' '):
            word, place = text[a + c:a + d], (a + c, a + d)
            kind = next((kind for kind, pattern in _WORDS.items() if kind not in entry and pattern.match(word)), None)
            if kind is None and (ms(word) is not None or re.match(r'(?:calc|min|max|clamp)\(', word)):
                kind = 'duration' if 'duration' not in entry else 'delay'
            elif kind is None:
                kind = 'name' if 'name' not in entry and re.fullmatch(r'-?[A-Za-z_][\w-]*|"[^"]*"|\'[^\']*\'', word) else 'odd'
            entry[kind] = place
        out.append(entry)
    return out


_COUNT = r'(?:var\(--(\w+)(?:, ?\d+)?\)|max\(var\(--(\w+)(?:, ?\d+)?\), ?1\))'
_STAGGER = re.compile(rf'calc\((?:{_TIME} \+ )?var\(--i(?:, ?0)?\) \* (?:{_TIME}|min\({_TIME}, ?(?:calc\()?{_TIME} / {_COUNT}\)?\))\)')


@lru_cache(maxsize=512)
def delay_of(text):
    """(the first one's delay, how long after it each next one, the most all
    of them may take or None) of an `animation-delay`; None: not known."""
    plain = ms(text)
    if plain is not None:
        return plain, 0, None
    found = _STAGGER.fullmatch(re.sub(r'\s+', ' ', text.strip()))
    if not found:
        return None

    def value(n):
        return ms(found.group(n) + found.group(n + 1)) if found.group(n) else None
    base = value(1) or 0
    if found.group(3):
        return base, value(3), None
    return base, value(5), value(7)


def css_delay(base, step, most=None, each=WORD):
    if not step:
        return css_ms(base)
    lead = f'{css_ms(base)} + ' if round(base) else ''
    way = css_ms(step) if most is None else f'min({css_ms(step)}, {css_ms(most)} / var(--{COUNTED.get(each, "words")}, 1))'
    return f'calc({lead}var(--i) * {way})'


# --- tracks ------------------------------------------------------------

@dataclass
class Key:
    at: float                           # 0 to 1 of the track's length
    values: dict = field(default_factory=dict)          # {property: value}; none: the element's own look
    ease: str = ''                      # how it goes on to the next one, '': as the track says
    time: float = 0.0
    rules: list = field(default_factory=list)           # the rules it is written in, none: not written


@dataclass
class Track:
    n: int
    part: str
    each: str
    name: str                           # of its @keyframes
    place: int = 0                      # among the element's animations
    names: tuple = ()                   # the properties it moves
    start: float = 0.0
    length: float = 0.0
    step: float = 0.0                   # between one line, word or letter and the next
    most: float = None                  # what all the steps together may take
    ease: str = 'ease'
    keys: list = field(default_factory=list)
    locked: str = ''                    # why it can only be changed in the code: '', 'loop', 'custom'

    @property
    def id(self):
        return self.n, self.part, self.each, self.name

    @property
    def end(self):
        return self.start + self.length

    def last_end(self, count=1):
        """When the last of `count` lines, words or letters is done."""
        tail = self.step * max(0, count - 1)
        return self.end + (min(tail, self.most * max(0, count - 1) / max(1, count)) if self.most is not None else tail)

    def ease_of(self, index):
        return self.keys[index].ease or self.ease


def moves(track, name):
    return name in track.names


class NotDone(ValueError):
    """A change this cannot make without touching what is not its own."""


class Motion:
    def __init__(self, design):
        self.design = design
        self._seen = None
        self._tracks = None

    # --- the elements, and the letters the page cuts them in ---------------------
    def _views(self):
        """The design in the intro and in the outro, for its rules."""
        design = self.design
        if self._seen is None or self._seen[0] is not design.doc:
            html = next((e for e in design.elements if e.tag == 'html'), None)
            classes = ((html.attrs.get('class') or '') if html else '') + ' theme-out'
            leaving = theme_design.Design.__new__(theme_design.Design)
            leaving.attributes = {**design.attributes, 'class': classes.strip()}
            leaving.text, leaving.doc, leaving.elements = design.text, design.doc, design.elements
            leaving._nodes, leaving._selectors, leaving._matched = {}, {}, {}
            self._seen = (design.doc, {IN: design, OUT: leaving}, {}, self._targets())
            self._tracks = None
        return self._seen

    def depth(self):
        level = self.design.manifest().get('slice', 'words')
        return LEVELS.index(level) if level in LEVELS else 2

    def cut(self, n):
        """Whether the page cuts the element's text into lines, words and
        letters: only what a cue fills is."""
        return n in self._holders()

    def _holders(self):
        """{the element a cue's text is put in: its number}."""
        found = set()
        for n, element in enumerate(self.design.elements):
            slot = element.attrs.get('data-slot')
            if slot is None or element.tag in theme_design.OUTSIDE:
                continue
            kind = self.design._kind(element)
            if kind == theme_design.TEXT:
                found.add(n)
            elif kind == theme_design.LIST and element.children:
                pattern = element.children[0]
                inner = [e for e in self.design.elements if 'data-item' in e.attrs and pattern.start <= e.start < pattern.end]
                found.add(self.design.number_of(inner[0] if inner else pattern))
        return found

    def _targets(self):
        found = []
        holders, depth = self._holders(), self.depth()
        for n, element in enumerate(self.design.elements):
            if element.tag in theme_design.OUTSIDE:
                continue
            found += [(n, WHOLE), (n, BEFORE), (n, AFTER)]
            if n in holders:
                found += [(n, each) for each, deep in DEEP.items() if deep <= depth]
        return found

    def _node(self, view, target):
        n, each = target
        node = view._node(view.elements[n])
        for one in (LINE, WORD, CHAR)[:DEEP.get(each, 0)]:
            node = theme_design._Node('span', {'class': one}, node)
        return node

    def _is_of(self, part, selector, target):
        """Whether a selector is of a target; None: not known."""
        _doc, views, memo, _all = self._views()
        key = (part, selector, target)
        if key not in memo:
            memo[key] = self._work_out(views[part], selector, target)
        return memo[key]

    def _work_out(self, view, selector, target):
        chain = theme_design._complex(selector)
        if chain is None:
            return None
        drawn = [p for p in chain[-1][1] if p.group('element')]
        wanted = {BEFORE: 'before', AFTER: 'after'}.get(target[1])
        if bool(drawn) != bool(wanted):
            return False
        if drawn:
            if drawn[0].group('element').lstrip(':') != wanted:
                return False
            rest = [p for p in chain[-1][1] if not p.group('element')]
            chain = chain[:-1] + [(chain[-1][0], rest)]
        return view._matches(self._node(view, target), chain)

    # --- the cascade, for `animation` ----------------------------------------------
    def _said(self, part, target, wanted):
        """[(order, declaration, rule)] of the declarations `wanted`
        (names) a target has, and whether one it may have is not understood."""
        found, unsure = [], False
        for place, rule in enumerate(self.design.doc.rules):
            if rule.prelude.startswith('@'):
                continue
            mine = [(at, d) for at, d in enumerate(rule.declarations) if d.name in wanted]
            if not mine:
                continue
            selectors = split_top(rule.prelude)
            each = [self._is_of(part, one, target) for one in selectors]
            if None in each:
                unsure = True
            if True not in each:
                continue
            weight = max(theme_design.specificity(one) for one, ok in zip(selectors, each) if ok)
            for at, declaration in mine:
                strong = bool(_IMPORTANT.search(declaration.text))
                found.append(((strong, False, weight, place, at), declaration, rule))
        if target[1] == WHOLE:
            for at, declaration in enumerate(self.design._inline(target[0])):
                if declaration.name in wanted:
                    strong = bool(_IMPORTANT.search(declaration.text))
                    found.append(((strong, True, (0, 0, 0), 0, at), declaration, None))
        return found, unsure

    def _own_already(self, part, target, best):
        """Whether everything that says how a target's animations go is that
        target's in that part alone."""
        its = {id(declaration) for _order, declaration, _rule in
               self._entries(OUT if part == IN else IN, target)[1].values()}
        return all(id(declaration) not in its and self._alone(part, target, rule) for _order, declaration, rule in best.values())

    def _alone(self, part, target, rule):
        """Whether a rule that is of a target is of nothing else: of no other
        target, and one of the outro's not of the intro too."""
        if rule is None:                    # its style attribute, which is of both
            return part == IN
        selectors = split_top(rule.prelude)
        return (part == IN or all(self._is_of(IN, one, target) is False for one in selectors)) and \
            all(self._is_of(part, one, other) is False for one in selectors for other in self._views()[3] if other != target)

    def _animation(self, part, target):
        """([{part of an animation: its text}], {part: where it is set}, unsure)."""
        said, unsure = self._said(part, target, {'animation', *_LONG})
        best = {}
        for order, declaration, rule in said:
            for kind in _LONG.values() if declaration.name == 'animation' else (_LONG[declaration.name],):
                if kind not in best or order > best[kind][0]:
                    best[kind] = (order, declaration, rule)
        if 'name' not in best:
            return [], {}, unsure
        lists = {}
        for kind, (_order, declaration, _rule) in best.items():
            text = declaration.text
            if declaration.name == 'animation':
                lists[kind] = [text[slice(*one[kind])] if kind in one else _USUAL[kind] for one in entries(text)]
                unsure = unsure or '/*' in text or any('odd' in one for one in entries(text))
            else:
                lists[kind] = [text[a:b] for a, b in _pieces(_IMPORTANT.sub('', text), ',')]
        found = []
        for i, name in enumerate(lists['name']):
            entry = {kind: (lists[kind][i % len(lists[kind])] if lists.get(kind) else usual) for kind, usual in _USUAL.items()}
            entry['name'] = name.strip('"\'')
            found.append(entry)
        if [one['name'] for one in found] == ['none']:
            found = []
        return found, best, unsure

    def _entries(self, part, target):
        """What `_animation` gives, for the outro only when it has its own."""
        found, best, unsure = self._animation(part, target)
        if part == OUT and best:
            _before, was, _unsure = self._animation(IN, target)
            if was and was['name'][1] is best['name'][1]:
                return [], {}, False
        return found, best, unsure

    def tracks(self):
        """Every track of the file, in the elements' order."""
        self._views()
        if self._tracks is None:
            found, frames = [], self.design.doc.keyframes()
            for target in self._views()[3]:
                staying = set()
                for part in (IN, OUT):
                    listed, _best, unsure = self._entries(part, target)
                    for place, entry in enumerate(listed):
                        if part == IN:
                            staying.add(entry['name'])
                        elif entry['name'] in staying:
                            continue            # the intro's, kept while it leaves
                        if entry['name'] in frames:
                            found.append(self._track(part, target, place, entry, frames[entry['name']], unsure))
            self._tracks = found
        return self._tracks

    def _track(self, part, target, place, entry, rule, unsure):
        track = Track(target[0], part, target[1], entry['name'], place, ease=re.sub(r'\s+', ' ', entry['ease']))
        length, delay = ms(entry['duration']), delay_of(entry['delay'])
        if unsure or length is None or delay is None or 'var(' in track.ease:
            track.locked = 'custom'
        if entry['count'] != '1' or entry['direction'] != 'normal':
            track.locked = 'loop' if entry['count'] == 'infinite' else 'custom'
        track.length = length or 0.0
        track.start, track.step, track.most = delay or (0.0, 0.0, None)
        keys = {}
        for stop in rule.rules:
            for one in split_top(stop.prelude):
                at = {'from': 0.0, 'to': 100.0}.get(one.lower())
                if at is None:
                    try:
                        at = float(one.rstrip('%'))
                    except ValueError:
                        track.locked = 'custom'
                        continue
                key = keys.setdefault(at, Key(at / 100))
                key.rules.append(stop)
                for declaration in stop.declarations:
                    if declaration.name == EASE:
                        key.ease = re.sub(r'\s+', ' ', declaration.text)
                    else:
                        key.values[declaration.name] = _IMPORTANT.sub('', declaration.text)
        for at in (0.0, 100.0):
            keys.setdefault(at, Key(at / 100))
        track.keys = [keys[at] for at in sorted(keys)]
        for key in track.keys:
            key.time = track.start + key.at * track.length
        track.names = tuple(dict.fromkeys(name for key in track.keys for name in key.values))
        if not track.names:
            track.locked = track.locked or 'custom'
        return track

    def track(self, id_):
        return next((track for track in self.tracks() if track.id == tuple(id_)), None)

    def of(self, n, part=None, each=WHOLE, name=None):
        return [t for t in self.tracks() if t.n == n and part in (None, t.part) and t.each == each
                and (name is None or name in t.names)]

    def lengths(self):
        """{'in': the intro's, 'out': the outro's} milliseconds."""
        timing = self.design.manifest().get('timing')
        timing = timing if isinstance(timing, dict) else {}
        return {IN: timing.get('intro', 0), OUT: timing.get('outro', 0)}

    def set_length(self, part, value):
        """The intro's or outro's length, and with it what words that wait
        for each other may take."""
        value = max(0, min(MOST, round(value)))
        if value == self.lengths()[part]:
            return
        self._write_length(part, value)
        for one in [t.id for t in self.tracks() if t.part == part and t.most is not None and not t.locked]:
            track = self.track(one)
            most = value - track.start - track.length
            if most > 0 and round(most) != round(track.most):
                self._set(track, 'delay', css_delay(track.start, track.step, most, track.each))

    def _write_length(self, part, value):
        design = self.design
        now, timing = self.lengths(), design.manifest().get('timing')
        now[part] = value
        design._read(theme_doc.set_manifest(design.text, 'timing', {
            **(timing if isinstance(timing, dict) else {}), 'intro': now[IN], 'outro': now[OUT]}))

    def fit(self, part, counts=None):
        """The intro or outro made as long as what is in it takes, when it is
        shorter. `counts(n, each)`: how many lines, words or letters."""
        ends = [t.last_end(counts(t.n, t.each) if counts and t.each in DEEP else 1) for t in self.tracks()
                if t.part == part and not t.locked]
        most = max(ends, default=0)
        if round(most) > self.lengths()[part]:
            if most > MOST:
                raise NotDone('longer than an intro may be')
            self.set_length(part, most)

    # --- one part of an `animation` changed ----------------------------------------
    def selector(self, n, each, part=IN):
        name = '#' + self.design.ensure_id(n)
        name += {WHOLE: '', BEFORE: '::before', AFTER: '::after'}.get(each, f' .{each}')
        return ('.theme-out ' if part == OUT else '') + name

    def _write(self, part, target, listed):
        """The target's own `animation`, whatever rules give it one now."""
        def text(entry):
            words = [entry['name'], entry['duration']]
            words += [entry['delay']] if ms(entry['delay']) != 0 else []
            words += [entry[kind] for kind in ('ease', 'count', 'direction', 'fill', 'state') if entry[kind] != _USUAL[kind]]
            return ' '.join(words)
        design = self.design
        leaving = [text(entry) for entry in self._entries(OUT, target)[0]] if part == IN else []
        leaving_entries = self._entries(OUT, target)[0] if leaving else []
        selector = self.selector(*target, part)
        value = 'none' if not listed else text(listed[0]) if len(listed) == 1 else \
            '\n      ' + ',\n      '.join(text(entry) for entry in listed)
        want = [text(entry) for entry in listed]
        for strong in ('', ' !important'):
            rules = [r for r in design.doc.rules if r.prelude == selector]
            if rules:
                for name in ('animation', *_LONG):
                    while True:
                        found = [d for r in design.doc.rules if r.prelude == selector for d in r.declarations if d.name == name]
                        if not found or name == 'animation' and len(found) == 1:
                            break
                        design._drop(found[0])
                rule = [r for r in design.doc.rules if r.prelude == selector][-1]
                found = next((d for r in design.doc.rules if r.prelude == selector for d in r.declarations
                              if d.name == 'animation'), None)
                if found:
                    design._replace(found.value_start, found.value_end, value + strong)
                else:
                    design._add(rule, 'animation', value + strong)
            else:
                design._read(self._with_rule(selector, value))
            now = [text(entry) for entry in self._animation(part, target)[0]]
            if now == want:
                # A rule by its id outweighs one the outro has by a class.
                if [text(entry) for entry in self._entries(OUT, target)[0]] != leaving and leaving:
                    self._write(OUT, target, leaving_entries)
                if self._own_already(part, target, self._entries(part, target)[1]):
                    return
        raise NotDone('another rule has the last word')

    def _with_rule(self, selector, value):
        self.design.add_rule(selector, [('animation', value)])
        return self.design.text

    def _own(self, track):
        """The track with an `animation` and @keyframes only it uses."""
        if track is None or track.locked:
            raise NotDone('written in a way of its own')
        target = track.n, track.each
        listed, best, _unsure = self._entries(track.part, target)
        if not self._own_already(track.part, target, best):
            self._write(track.part, target, listed)
            track = self.track(track.id)
        if self._uses(track.name) > 1:
            rule = self.design.doc.keyframes()[track.name]
            name = self.free_name(track.n, track.each, track.names, track.part)
            whole = self.design.text[rule.start:rule.body_end + 1]
            copied = re.sub(r'^(@(?:-webkit-)?keyframes\s+)("[^"]*"|\'[^\']*\'|[\w-]+)', lambda m: m.group(1) + name, whole)
            self.design._replace(rule.body_end + 1, rule.body_end + 1, '\n' + self._indent(rule.start) + copied)
            self._put(track, 'name', name)
            track = self.track((track.n, track.part, track.each, name))
        return track

    def _uses(self, name):
        found = 0

        def look(rules):
            nonlocal found
            for rule in rules:
                found += sum(theme_doc._animations(d.text).count(name) for d in rule.declarations
                             if d.name in ('animation', 'animation-name'))
                look(rule.rules)
        look(self.design.doc.rules)
        for n, element in enumerate(self.design.elements):
            if 'style' in element.attrs:
                found += sum(theme_doc._animations(d.text).count(name) for d in self.design._inline(n)
                             if d.name in ('animation', 'animation-name'))
        return found

    def _indent(self, at):
        text = self.design.text
        lead = text[text.rfind('\n', 0, at) + 1:at]
        return lead if not lead.strip() else '  '

    def free_name(self, n, each, names, part):
        words = [self.design.ensure_id(n), each, '-'.join(names[:1]) or 'move', part]
        base = '-'.join(word for word in words if word)
        found, more, taken = base, 2, self.design.doc.keyframes()
        while found in taken:
            found, more = f'{base}-{more}', more + 1
        return found

    def _put(self, track, kind, value):
        """One part of a track's entry, where it is set (its own already)."""
        listed, best, _unsure = self._entries(track.part, (track.n, track.each))
        if kind in best and best[kind][1].name != 'animation':
            declaration = best[kind][1]
            count = len(listed)
            places = _pieces(_IMPORTANT.sub('', declaration.text), ',')
            if len(places) == count:
                a, b = places[track.place]
                self.design._replace(declaration.value_start + a, declaration.value_start + b, value)
            else:
                each = [entry[kind] for entry in listed]
                each[track.place] = value
                strong = _IMPORTANT.search(declaration.text)
                self.design._replace(declaration.value_start, declaration.value_end,
                                     ', '.join(each) + (strong.group() if strong else ''))
            return
        declaration = best['name'][1]
        if declaration.name != 'animation':             # names alone, and the rest nowhere: written whole
            listed[track.place][kind] = value
            self._write(track.part, (track.n, track.each), listed)
            return
        entry, at = entries(declaration.text)[track.place], declaration.value_start
        if kind in entry:
            a, b = entry[kind]
            self.design._replace(at + a, at + b, value)
        else:
            if kind == 'delay' and 'duration' not in entry:
                value = '0s ' + value
            after = entry['duration'] if kind == 'delay' and 'duration' in entry else entry['name'] if 'name' in entry else entry['all']
            self.design._replace(at + after[1], at + after[1], ' ' + value)

    def _set(self, track, kind, value):
        _listed, best, _unsure = self._entries(track.part, (track.n, track.each))
        if track.locked or kind not in best or best[kind][1].name == 'animation' or \
                not self._own_already(track.part, (track.n, track.each), {kind: best[kind]}):
            track = self._own(track)
        self._put(track, kind, value)
        return self.track(track.id)

    def set_step(self, track, step):
        """How long after a line, word or letter the next one starts."""
        step = max(0, step)
        most = self._most(track) if track.most is not None or not track.step else None
        return self._set(track, 'delay', css_delay(track.start, step, most, track.each))

    def _most(self, track):
        """What all the steps may take for the last one to be done in time."""
        return max(1, self.lengths()[track.part] - track.start - track.length)

    # --- keys ------------------------------------------------------------------------
    def set_times(self, track, times):
        """The keys at `times`, in their order: the track starts at the first
        and ends at the last."""
        times = [max(0, round(t)) for t in times]
        for i in range(1, len(times)):
            times[i] = max(times[i], times[i - 1] + 1)
        track = self._own(track)
        start, length = times[0], times[-1] - times[0]
        self._percents(track, [(t - start) / length * 100 for t in times])
        if round(track.length) != length:
            self._put(track, 'duration', css_ms(length))
            track = self.track(track.id)
        if round(track.start) != start:
            most = track.most
            if most is not None:
                most = max(1, self.lengths()[track.part] - start - length)
            self._put(track, 'delay', css_delay(start, track.step, most, track.each))
        elif track.most is not None:
            self._put(track, 'delay', css_delay(start, track.step, self._most(track), track.each))
        return self.track(track.id)

    def _percents(self, track, percents):
        if any(len(split_top(rule.prelude)) > 1 or len(key.rules) > 1 for key in track.keys for rule in key.rules):
            if all(abs(p - key.at * 100) < 0.005 for p, key in zip(percents, track.keys)):
                return
            self._plain_keys(track)
            track = self.track(track.id)
        for key, percent in sorted(zip(track.keys, percents), key=lambda one: -(one[0].rules[0].start if one[0].rules else 0)):
            if key.rules and abs(percent - key.at * 100) >= 0.005:
                rule = key.rules[0]
                end = rule.start + len(self.design.text[rule.start:rule.body_start - 1].rstrip())
                self.design._replace(rule.start, end, _percent(percent))
        return

    def _plain_keys(self, track):
        """The @keyframes written again, a rule for each moment."""
        rule = self.design.doc.keyframes()[track.name]
        lead = self._indent(rule.start)
        lines = []
        for key in track.keys:
            words = [f'{name}: {value};' for name, value in key.values.items()] + ([f'{EASE}: {key.ease};'] if key.ease else [])
            if words:
                lines.append(f'{lead}  {_percent(key.at * 100)} {{ {" ".join(words)} }}\n')
        self.design._replace(rule.body_start, rule.body_end, '\n' + ''.join(lines) + lead)

    def _declare(self, track, index, name, value):
        """A declaration of a key, which is written when it was not."""
        key = track.keys[index]
        if key.rules:
            if len(key.rules) > 1 or len(split_top(key.rules[0].prelude)) > 1:
                self._plain_keys(track)
                return self._declare(self.track(track.id), index, name, value)
            found = [d for d in key.rules[0].declarations if d.name == name]
            if found:
                self.design._replace(found[-1].value_start, found[-1].value_end, value)
            else:
                self.design._add(key.rules[0], name, value)
            return self.track(track.id)
        self._stop(track, key.at * 100, [(name, value)])
        return self.track(track.id)

    def _stop(self, track, percent, declarations):
        """A key more, in its place among the others."""
        rule = self.design.doc.keyframes()[track.name]
        words = f'{_percent(percent)} {{ ' + ' '.join(f'{name}: {value};' for name, value in declarations) + ' }'
        before = [r for key in track.keys if key.at * 100 < percent for r in key.rules]
        if before:
            last = max(before, key=lambda r: r.start)
            at = last.body_end + 1
        else:
            last, at = (rule.rules[0] if rule.rules else None), rule.body_start
        lead = self.design.text[self.design.text.rfind('\n', 0, last.start) + 1:last.start] if last else None
        self.design._replace(at, at, ('\n' + lead if lead is not None and not lead.strip() else ' ') + words)

    def set_value(self, track, index, name, value):
        return self._declare(self._own(track), index, name, value)

    def set_ease(self, track, index, ease):
        """How the track goes on from a key to the next."""
        return self._declare(self._own(track), index, EASE, ease)

    def value_at(self, track, name, time, look=None):
        """A property's value at a moment, worked out as the page would."""
        keys = [k for k in track.keys if name in k.values or k.at in (0.0, 1.0)]
        own = (look or {}).get(name) or PLAIN.get(name, '')

        def of(key):
            return key.values.get(name) or own
        if time <= keys[0].time:
            return of(keys[0])
        for one, other in zip(keys, keys[1:]):
            if time < other.time:
                share = (time - one.time) / max(1e-6, other.time - one.time)
                return between(name, of(one), of(other), ease_share(one.ease or track.ease, share))
        return of(keys[-1])

    def key_near(self, track, time, by=NEAR):
        near = min(range(len(track.keys)), key=lambda i: abs(track.keys[i].time - time))
        return near if abs(track.keys[near].time - time) <= by else -1

    def add_key(self, track, time, values=None, look=None):
        """A key at a moment, with `values` or what the track has there; the
        one already there keeps its place. (the track, the key's index)."""
        time = max(0, round(time))
        track = self._own(track)
        values = values or {name: self.value_at(track, name, time, look) for name in track.names}
        near = self.key_near(track, time)
        if near < 0 and (time < track.start or time > track.end):
            # Further than it went: what was its end is a key like the others now.
            first = time < track.start
            old = track.keys[0 if first else -1]
            for name in track.names:
                if name not in old.values:
                    track = self._declare(track, 0 if first else len(track.keys) - 1, name,
                                          (look or {}).get(name) or PLAIN.get(name, 'initial'))
            begin, end = min(time, track.start), max(time, track.end)
            leaves = not first and track.part == IN     # it ends on its own look all the same
            if leaves:
                end = max(self.lengths()[IN], time + 100)
            comes = first and track.part == OUT
            if comes:
                begin = 0 if time > 0 else time
            length = end - begin
            self._percents(track, [(key.time - begin) / length * 100 for key in track.keys])
            self._put(track, 'duration', css_ms(length))
            track = self.track(track.id)
            if round(begin) != round(track.start):
                most = None if track.most is None else max(1, self.lengths()[track.part] - end)
                self._put(track, 'delay', css_delay(begin, track.step, most, track.each))
                track = self.track(track.id)
            near = self.key_near(track, time, 0.6)
        if near >= 0:
            for name, value in values.items():
                track = self._declare(track, near, name, value)
            return track, near
        # The part of the curve it cuts goes on as it was, near enough.
        before = [k for k in track.keys if k.time < time][-1]
        more = [(EASE, before.ease)] if before.ease else []
        self._stop(track, (time - track.start) / track.length * 100, [*values.items(), *more])
        track = self.track(track.id)
        return track, self.key_near(track, time, 0.6 + track.length / 10000)

    def remove_key(self, track, index):
        """A key gone; with the last one written, the track. Returns it, or
        None when it is gone."""
        track = self._own(track)
        key = track.keys[index]
        written = [k for k in track.keys if k.values]
        if not key.values:
            return track                        # the element's own look: there is nothing to take out
        if written == [key]:
            self.remove(track)
            return None
        times = [k.time for k in track.keys]
        # The start of an intro and the end of an outro move in to the next key.
        outer = 0 if track.part == IN else len(track.keys) - 1
        if any(len(split_top(r.prelude)) > 1 or len(k.rules) > 1 for k in track.keys for r in k.rules):
            self._plain_keys(track)
            track = self.track(track.id)
            key = track.keys[index]
        for rule in sorted(key.rules, key=lambda r: -r.start):
            self._cut_rule(rule)
        track = self.track(track.id)
        if index == outer and len(times) > 2:
            kept = times[1:] if index == 0 else times[:-1]
            length = kept[-1] - kept[0]
            for k, t in sorted(zip(track.keys[1:] if index == 0 else track.keys[:-1], kept),
                               key=lambda one: -(one[0].rules[0].start if one[0].rules else 0)):
                if k.rules:
                    rule = k.rules[0]
                    end = rule.start + len(self.design.text[rule.start:rule.body_start - 1].rstrip())
                    self.design._replace(rule.start, end, _percent((t - kept[0]) / length * 100))
            track = self.track(track.id)
            self._put(track, 'duration', css_ms(length))
            if index == 0:
                self._put(self.track(track.id), 'delay', css_delay(
                    kept[0], track.step, None if track.most is None else track.most + times[1] - times[0], track.each))
        return self.track(track.id)

    def _cut_rule(self, rule):
        text, start, end = self.design.text, rule.start, rule.body_end + 1
        line = text.rfind('\n', 0, start)
        after = re.compile(r'[ \t]*(?=\r?\n)').match(text, end)
        if line >= 0 and not text[line + 1:start].strip() and after:
            start, end = line - (text[line - 1:line] == '\r'), after.end()
        self.design._replace(start, end, '')

    # --- whole tracks ----------------------------------------------------------------
    def add(self, n, part, names, keys, length, start=0, step=0, each=WHOLE, ease=''):
        """A track more: `keys` [(0 to 100, {property: value}, ease)]."""
        target = n, each
        if each in DEEP:
            if not self.cut(n):
                raise NotDone('only what a title fills in is cut')
            if self.depth() < DEEP[each]:
                self.design._read(theme_doc.set_manifest(self.design.text, 'slice', LEVELS[DEEP[each]]))
        if start + length > self.lengths()[part]:
            self.set_length(part, start + length)
        name = self.free_name(n, each, names, part)
        listed, best, unsure = self._entries(part, target)
        if unsure and best:
            raise NotDone('written in a way of its own')
        if part == OUT and not best:
            # What the intro leaves an element at, when it is not its own look.
            listed = [dict(entry) for entry in self._animation(IN, target)[0] if self._holds(entry['name'])]
        self._add_frames(name, keys)
        most = max(1, self.lengths()[part] - start - length) if step else None
        entry = {**_USUAL, 'name': name, 'duration': css_ms(length), 'delay': css_delay(start, step, most, each), 'fill': 'both',
                 'ease': ease or 'ease'}
        self._write(part, target, listed + [entry])
        if each in DEEP and {'translate', 'rotate', 'scale'} & set(names):
            self._blocks(n, each)
        return self.track((n, part, each, name))

    def _holds(self, name):
        rule = self.design.doc.keyframes().get(name)
        return rule is not None and any(one.lower() in ('to', '100%') for stop in rule.rules for one in split_top(stop.prelude)
                                        if any(d.name != EASE for d in stop.declarations))

    def _blocks(self, n, each):
        """Words and letters that move have to be boxes; the letters of a word
        stay together."""
        for one in ((WORD,) if each == WORD else (WORD, CHAR) if each == CHAR else ()):
            said, _unsure = self._said(IN, (n, one), {'display'})
            if not said:
                selector = self.selector(n, one)
                rule = next((r for r in self.design.doc.rules if r.prelude == selector), None)
                if rule is not None:
                    self.design._add(rule, 'display', 'inline-block')
                else:
                    self.design.add_rule(selector, [('display', 'inline-block')])

    def _add_frames(self, name, keys):
        """A @keyframes more, after the others."""
        design = self.design
        lines = []
        for at, values, ease in keys:
            words = [f'{one}: {value};' for one, value in values.items()] + ([f'{EASE}: {ease};'] if ease else [])
            lines.append(f'    {_percent(at)} {{ {" ".join(words)} }}')
        body = f'@keyframes {name} {{\n' + '\n'.join(lines) + '\n  }'
        others = [r for r in design.doc.rules if r.body_start > 0]
        if others:
            at = max(r.body_end for r in others) + 1
            design._replace(at, at, f'\n  {body}')
        else:
            design.add_rule('#subtitld-none', [('color', 'red')])
            rule = next(r for r in design.doc.rules if r.prelude == '#subtitld-none')
            design._replace(rule.start, rule.body_end + 1, body)

    def remove(self, track):
        """A track gone, and its @keyframes with it when nothing else has them."""
        target = track.n, track.each
        listed, best, unsure = self._entries(track.part, target)
        if unsure:
            raise NotDone('written in a way of its own')
        listed = [entry for place, entry in enumerate(listed) if place != track.place]
        kinds = {id(declaration) for _order, declaration, _rule in best.values()}
        whole = self._own_already(track.part, target, best)
        declaration = best['name'][1]
        if whole and len(kinds) == 1 and declaration.name == 'animation' and listed:
            places = entries(declaration.text)
            a, b = places[track.place]['all']
            if track.place + 1 < len(places):
                b = places[track.place + 1]['all'][0]
            else:
                a = places[track.place - 1]['all'][1]
            self.design._replace(declaration.value_start + a, declaration.value_start + b, '')
        elif whole and not listed:
            self._drop_all(track.part, target)
        else:
            self._write(track.part, target, listed)
        if not self._uses(track.name):
            rule = self.design.doc.keyframes().get(track.name)
            if rule is not None:
                self._cut_rule(rule)

    def _drop_all(self, part, target):
        """No animation of its own; where a rule of others' gives it one then,
        `none`."""
        while True:
            said, _unsure = self._said(part, target, {'animation', *_LONG})
            mine = [declaration for _order, declaration, rule in said if self._alone(part, target, rule)]
            if not mine:
                break
            self.design._drop(mine[0])
        for rule in [r for r in self.design.doc.rules if r.body_start > 0 and not r.prelude.startswith('@')][::-1]:
            if not rule.declarations and not rule.rules and rule.prelude == self._named(part, target) \
                    and not self.design.text[rule.body_start:rule.body_end].strip():
                self._cut_rule(rule)
        if self._entries(part, target)[0]:
            self._write(part, target, [])

    def _named(self, part, target):
        """The selector `_write` gives a target, '' when it has no id."""
        id_ = self.design.elements[target[0]].attrs.get('id')
        return self.selector(*target, part) if id_ else ''

    def clear(self, n, part):
        """Everything that moves an element in the intro or the outro, gone."""
        for each in (WHOLE, LINE, WORD, CHAR):
            while True:
                found = self.of(n, part, each)
                if not found:
                    break
                self.remove(found[0])

    # --- an element changed ------------------------------------------------------------
    def apply(self, changes):
        """Design.apply, with an element's moves kept: when it is put
        somewhere else, the places it comes from and goes to go with it."""
        for n, name, value in changes:
            if name == 'translate' and value is not None:
                self._carry(n, value)
            self.design.set(n, name, value)

    def _carry(self, n, value):
        old, new = (_two(text) for text in (self.design.declared(n, 'translate') or '0 0', value))
        if old is None or new is None or old == new:
            return
        for id_ in [t.id for t in self.of(n, name='translate') if not t.locked]:
            track = self._own(self.track(id_))
            for index in range(len(track.keys)):
                if 'translate' in track.keys[index].values:
                    track = self._declare(track, index, 'translate', theme_design.moved_by(
                        track.keys[index].values['translate'], new[0] - old[0], new[1] - old[1]))

    # --- ready-made ----------------------------------------------------------------------
    def preset(self, n, part, name, each=WHOLE, counts=None):
        """One of PRESETS in the place of what moves the element in this part;
        '' for nothing."""
        self.clear(n, part)
        if not name:
            return []
        kind = PRESETS[name]
        if kind.get('each'):
            each = kind['each']
        length, step = {WHOLE: (500, 0), LINE: (400, 120), WORD: (350, 60), CHAR: (300, 30)}[each]
        length, step = kind.get('length', length), kind.get('step', step) if each else 0
        # Room for a few of them to follow each other; a longer text goes
        # faster. An intro or outro with room for that stays as long as it is.
        room = self.lengths()[part]
        needed = length + step * min(max((counts(n, each) if counts and each else 1) - 1, 3 if each else 0), 20)
        if not each and room >= 250:
            length = needed = min(length, room)
        elif each and not kind.get('each') and room >= length + 150:
            needed = 0
        if room < needed:
            self.set_length(part, needed)
        own = self.design.declared(n, 'translate') if each == WHOLE else ''
        found = []
        for names, keys in kind['tracks']:
            written = []
            for at, value, ease in keys:
                if names == 'translate':
                    x, y = value
                    value = theme_design.moved_by(own, x * 120, y * 120) if not each else f'{x * 0.6:g}em {y * 0.6:g}em'.replace('0em', '0')
                written.append((at, value, ease))
            if part == OUT:
                written = _backwards(written)
            keys = [(at, {names: value} if value is not None else {}, ease) for at, value, ease in written]
            some = min(length, 300) if names == 'opacity' and len(kind['tracks']) > 1 else length
            begin = length - some if part == OUT else 0
            found.append(self.add(n, part, (names,), keys, some, begin, step, each))
        return found


def _backwards(keys):
    """Keys [(percent, value or None: its own look, ease)] of a way in, as
    the same way out."""
    whole = keys if keys[-1][0] == 100 else [*keys, (100, None, '')]
    return [(100 - at, value, flipped(whole[i - 1][2]) if i else '') for i, (at, value, _ease) in reversed(list(enumerate(whole)))]


def _percent(value):
    return f'{round(value, 2):g}%'


def _two(translate):
    """(x, y) pixels of a `translate`; None when it is not in pixels."""
    parts = split_top(translate if translate != 'none' else '0 0', ' ')
    parts += ['0'] * (2 - len(parts))
    found = [theme_design.as_px(one) for one in parts[:2]]
    return None if None in found else found


# --- values between two keys ---------------------------------------------

_NUMBER = re.compile(r'(?<![\w#])[-+]?(?:\d+\.?\d*|\.\d+)')


def between(name, one, other, share):
    """The value `share` of the way from one to the other; the nearer of the
    two when they are not of the same shape."""
    if theme_design.hex_color(one) and theme_design.hex_color(other):
        a, b = theme_design.hex_color(one), theme_design.hex_color(other)
        mixed = [round(max(0, min(255, int(a[i:i + 2], 16) + (int(b[i:i + 2], 16) - int(a[i:i + 2], 16)) * share))) for i in (1, 3, 5, 7)]
        return theme_design.css_color('#' + ''.join(f'{v:02x}' for v in mixed))
    if name == 'translate':
        one, other = (text if len(split_top(text, ' ')) > 1 else f'{text} 0' for text in
                      ('0 0' if text in ('none', '') else text for text in (one, other)))
    pieces = [split_top(text, ' ') for text in (one, other)]
    if name == 'translate' and len(pieces[0]) == len(pieces[1]):
        # "0" and "12px" are of the same kind.
        for k, (a, b) in enumerate(zip(*pieces)):
            for mine, its, side in ((a, b, 0), (b, a, 1)):
                unit = re.search(r'[a-z%]+$', its)
                if mine == '0' and unit:
                    pieces[side][k] = '0' + unit.group()
        one, other = (' '.join(piece) for piece in pieces)
    if _NUMBER.sub('#', one) != _NUMBER.sub('#', other):
        return one if share < 0.5 else other
    ends = iter(_NUMBER.findall(other))
    text = _NUMBER.sub(lambda m: f'{round(float(m.group()) + (float(next(ends)) - float(m.group())) * share, 3):g}', one)
    return re.sub(r'(?<![\d.])0(?:px|em)(?![\w])', '0', text) if name == 'translate' else text


def bezier_of(ease):
    """The four numbers of an ease that is a curve; None for steps and what
    this does not know."""
    named = {'linear': (0, 0, 1, 1), 'ease': (0.25, 0.1, 0.25, 1), 'ease-in': (0.42, 0, 1, 1), 'ease-out': (0, 0, 0.58, 1),
             'ease-in-out': (0.42, 0, 0.58, 1)}
    if ease in named:
        return named[ease]
    found = re.fullmatch(r'cubic-bezier\(([^()]*)\)', ease or '')
    try:
        numbers = tuple(float(one) for one in found.group(1).split(',')) if found else ()
    except ValueError:
        return None
    return numbers if len(numbers) == 4 and 0 <= numbers[0] <= 1 and 0 <= numbers[2] <= 1 else None


def css_bezier(numbers):
    return 'cubic-bezier(' + ', '.join(f'{round(one, 2):g}' for one in numbers) + ')'


def flipped(ease):
    """An ease run backwards."""
    if ease in ('ease-in', 'ease-out'):
        return {'ease-in': 'ease-out', 'ease-out': 'ease-in'}[ease]
    curve = bezier_of(ease)
    if curve is None or ease in ('', 'linear', 'ease-in-out'):
        return ease
    return css_bezier((1 - curve[2], 1 - curve[3], 1 - curve[0], 1 - curve[1]))


def ease_share(ease, share):
    curve = bezier_of(ease)
    if curve is not None:
        return keyframes.ease_function(css_bezier(curve))(share)
    if ease in ('step-end', 'steps(1)') or re.fullmatch(r'steps\(1, ?(?:end|jump-end)\)', ease):
        return 0.0
    return keyframes.ease_function(re.sub(r'\s', '', ease) if 'steps' in ease else ease)(share)


# --- ready-made animations ---------------------------------------------

_OUT, _SOFT = 'ease-out', 'cubic-bezier(0.2, 0.8, 0.2, 1)'
_FADE = ('opacity', [(0, '0', _OUT)])


def _wipe(top, right, bottom, left):
    return [('clip-path', [(0, f'inset({top} {right} {bottom} {left})', _SOFT), (100, PLAIN['clip-path'], '')])]


# Each as it comes in; it goes out the same way back. A translate is in steps
# of 120 px, or of 0.6 em for lines, words and letters.
PRESETS = {
    'fade': {'tracks': [_FADE]},
    'slide_left': {'tracks': [('translate', [(0, (-1, 0), _SOFT)]), _FADE]},
    'slide_right': {'tracks': [('translate', [(0, (1, 0), _SOFT)]), _FADE]},
    'slide_top': {'tracks': [('translate', [(0, (0, -1), _SOFT)]), _FADE]},
    'slide_bottom': {'tracks': [('translate', [(0, (0, 1), _SOFT)]), _FADE]},
    'grow': {'tracks': [('scale', [(0, '0', _SOFT)])]},
    'pop': {'tracks': [('scale', [(0, '0', _OUT), (70, '1.15', 'ease-in-out')])]},
    'wipe_left': {'tracks': _wipe('-40px', '100%', '-40px', '-40px')},
    'wipe_right': {'tracks': _wipe('-40px', '-40px', '-40px', '100%')},
    'wipe_top': {'tracks': _wipe('-40px', '-40px', '100%', '-40px')},
    'wipe_bottom': {'tracks': _wipe('100%', '-40px', '-40px', '-40px')},
    'typewriter': {'tracks': [('opacity', [(0, '0', 'steps(1, end)')])], 'each': CHAR, 'length': 1, 'step': 40},
}
