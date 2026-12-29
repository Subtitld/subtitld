"""A theme file (modules.themes) as text with the place of everything in it,
for the title editor (interface/title_editor.py, TITLE_EDITOR_PLAN.md).

The file is its own source, so it is never written out from a tree: a change
replaces only the text it concerns, and what nobody touched keeps its bytes.
The CSS is read as a browser reads it (checked against Chromium).

- `Doc(text)`: its elements, CSS rules and manifest, each with its place.
- `set_manifest(text, key, value)`: one value of the manifest changed.
- `fold(text)` and `unfold(text, kept)`: the long `data:` URLs taken out for
  a code editor to hold, and put back.
- `located(text, problems)` and `warnings(text)`: the checker's problems, and
  mistakes it lets pass, each with its line.

Places are offsets into `text`, a str; lines count from 1.
"""

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from subtitld.modules import theme_sanitize

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


@dataclass
class Element:
    tag: str
    attrs: dict
    start: int                  # of its start tag
    tag_end: int                # just after its start tag
    end: int = -1               # just after its end tag
    parent: 'Element' = None
    children: list = field(default_factory=list)


@dataclass
class Declaration:
    name: str
    start: int
    value_start: int
    value_end: int              # the value trimmed, without !important's following space or `;`
    text: str                   # the value


@dataclass
class Rule:
    prelude: str                # a selector, or an at-rule with its name
    start: int
    body_start: int             # just after `{` (or -1: a statement, `@import …;`)
    body_end: int               # at `}`
    declarations: list = field(default_factory=list)
    rules: list = field(default_factory=list)


# --- CSS ---------------------------------------------------------------

# What a token that hides `{};:` starts with, or one of those: everything
# between two of these is passed over at once.
_STOP = re.compile(r"""[/"'\\()\[\]{};:]|[uU][rR][lL]\(""")
_STRING = {'"': re.compile(r'[^"\\\n]*(?:\\.[^"\\\n]*)*', re.S), "'": re.compile(r"[^'\\\n]*(?:\\.[^'\\\n]*)*", re.S)}
_URL = re.compile(r'[^)\\]*(?:\\.[^)\\]*)*', re.S)


def _skip(css, i):
    """The end of the token at `i` when it is one that hides `{};:` (a
    comment, a string, a url, an escape); else i."""
    c = css[i]
    if c == '/' and css.startswith('/*', i):
        end = css.find('*/', i + 2)
        return len(css) if end < 0 else end + 2
    if c in '"\'':
        j = _STRING[c].match(css, i + 1).end()
        return j if css[j:j + 1] == '\n' else min(j + 1, len(css))     # a bad string ends at the line's end
    if c == '\\':
        return min(i + 2, len(css))
    if c in 'uU' and css[i:i + 4].lower() == 'url(' and (i == 0 or not re.match(r'[\w-]', css[i - 1])):
        j = i + 4
        while j < len(css) and css[j].isspace():
            j += 1
        if j < len(css) and css[j] in '"\'':
            return i + 4                    # a quoted url: the string hides itself
        return min(_URL.match(css, j).end() + 1, len(css))
    return i


def strip_comments(text):
    out, i = [], 0
    while i < len(text):
        j = _skip(text, i)
        if j == i:
            out.append(text[i])
            i += 1
        else:
            out.append(' ' if text.startswith('/*', i) else text[i:j])
            i = j
    return ''.join(out).strip()


def parse_css(css, base=0, first=0, last=None, inside=False):
    """(declarations, rules) of css[first:last], places counted from `base`.
    `inside`: a rule's body, where declarations stand beside nested rules."""
    last = len(css) if last is None else last
    declarations, rules = [], []
    i = start = first
    depth = 0                   # ( and [
    colon = -1
    while i <= last:
        found = _STOP.search(css, i, last)
        i = found.start() if found else last
        j = _skip(css, i) if i < last else i
        if j > i:
            if css.startswith('/*', i) and not css[start:i].strip():
                start = j               # a comment before anything is not part of it
            i = j
            continue
        c = css[i] if i < last else ';'
        if c in '([':
            depth += 1
        elif c in ')]':
            depth = max(0, depth - 1)
        elif c == ':' and colon < 0 and not depth:
            colon = i
        elif c == '{' and not depth and not _custom(css, start, colon):
            close = _close(css, i, last)
            at = start + _lead(css, start, i)
            rule = Rule(strip_comments(css[at:i]), base + at, base + i + 1, base + close)
            rule.declarations, rule.rules = parse_css(css, base, i + 1, close, inside=True)
            rules.append(rule)
            i = close + 1
            start, colon = i, -1
            continue
        elif c == '{':                  # a custom property's value may hold braces
            i = _close(css, i, last) + 1
            continue
        elif c == ';' and (not depth or i >= last) and (inside or i >= last or css[start:i].lstrip()[:1] == '@'):
            piece = css[start:i]
            if strip_comments(piece):
                at = start + _lead(css, start, i)
                if inside and colon > 0:
                    v0, v1 = colon + 1, i
                    while v0 < v1 and css[v0].isspace():
                        v0 += 1
                    while v1 > v0 and css[v1 - 1].isspace():
                        v1 -= 1
                    declarations.append(Declaration(strip_comments(css[at:colon]), base + at, base + v0, base + v1,
                                                    css[v0:v1]))
                elif not inside and css[at] == '@':     # anything else without a block is no rule
                    rules.append(Rule(strip_comments(piece), base + at, -1, base + i))
            start, colon = i + 1, -1
            if i >= last:
                break
        i += 1
    return declarations, rules


def _custom(css, start, colon):
    return colon > 0 and css[start:colon].lstrip().startswith('--')


def _lead(css, start, end):
    n = start
    while n < end and css[n].isspace():
        n += 1
    return n - start


def _close(css, i, last):
    """Where the `{` at `i` is closed."""
    depth = 0
    while i < last:
        found = _STOP.search(css, i, last)
        if not found:
            return last
        i = found.start()
        j = _skip(css, i)
        if j > i:
            i = j
            continue
        if css[i] == '{':
            depth += 1
        elif css[i] == '}':
            depth -= 1
            if not depth:
                return i
        i += 1
    return last


# --- HTML --------------------------------------------------------------

class _Reader(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.lines = [0] + [m.end() for m in re.finditer('\n', text)]
        self.root = Element('#root', {}, 0, 0, len(text))
        self.open = [self.root]
        self.elements = []
        self.styles = []
        self.feed(text)
        self.close()
        for element in self.open[1:]:
            element.end = len(text)

    def at(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        start = self.at()
        element = Element(tag, dict(attrs), start, start + len(self.get_starttag_text()), parent=self.open[-1])
        self.open[-1].children.append(element)
        self.elements.append(element)
        if tag in VOID:
            element.end = element.tag_end
        else:
            self.open.append(element)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.open[-1] is self.elements[-1]:
            self.open.pop().end = self.elements[-1].tag_end

    def handle_endtag(self, tag):
        for n in range(len(self.open) - 1, 0, -1):
            if self.open[n].tag == tag:
                at = self.at()
                for element in self.open[n:]:
                    element.end = at
                if tag == 'style':
                    self.styles.append((self.open[n].tag_end, at))
                del self.open[n:]
                return


# --- the document ------------------------------------------------------

class Doc:
    def __init__(self, text):
        self.text = text
        reader = _Reader(text)
        self.elements = reader.elements
        self.styles = reader.styles         # (start, end) of each <style>'s CSS
        self.rules = []
        for start, end in self.styles:
            self.rules += parse_css(text, 0, start, end)[1]

    def line(self, at):
        return self.text.count('\n', 0, at) + 1

    def manifest(self):
        """(start, end) of the manifest's JSON, or None."""
        found = next((e for e in self.elements if e.tag == 'script' and e.attrs.get('id') == theme_sanitize.MANIFEST_ID),
                     None)
        return (found.tag_end, found.end) if found else None

    def keyframes(self):
        return {r.prelude.split(None, 1)[1].strip('"\''): r for r in self.rules
                if re.match(r'@(-webkit-)?keyframes\s', r.prelude)}


# --- the manifest ------------------------------------------------------

def _members(text, start):
    """[(key, value's start, value's end)] of the JSON object at `start`;
    ValueError when it is not one."""
    decoder = json.JSONDecoder()
    space = re.compile(r'\s*')
    i = space.match(text, start).end()
    if text[i:i + 1] != '{':
        raise ValueError('not an object')
    found = []
    i = space.match(text, i + 1).end()
    while text[i:i + 1] == '"':
        key, i = decoder.raw_decode(text, i)
        i = space.match(text, i).end()
        if text[i:i + 1] != ':':
            raise ValueError('no value')
        at = space.match(text, i + 1).end()
        _value, i = decoder.raw_decode(text, at)
        found.append((key, at, i))
        i = space.match(text, i).end()
        if text[i:i + 1] == ',':
            i = space.match(text, i + 1).end()
    return found


def set_manifest(text, key, value):
    """`text` with the manifest's `key` made `value`, nothing else touched;
    ValueError when the manifest cannot be read."""
    place = Doc(text).manifest()
    if place is None:
        raise ValueError('no manifest')
    # Never "</script>" in a name: the manifest would end there.
    new = json.dumps(value, ensure_ascii=False).replace('<', '\\u003c')
    members = _members(text, place[0])
    for name, start, end in members:
        if name == key:
            return text[:start] + new + text[end:]
    at = text.index('{', place[0]) + 1
    return f'{text[:at]}\n  {json.dumps(key)}: {new}{"," if members else ""}{text[at:]}'


_LABEL = re.compile(r'("label"\s*:\s*)"(?:[^"\\]|\\.)*"')


def relabelled(text, said):
    """`text` with the labels of its settings, their choices and its slots as
    `said(key, label)` has them, nothing else touched. A choice's key is
    "setting.choice"."""
    place = Doc(text).manifest()
    if place is None:
        return text
    manifest = json.loads(text[place[0]:place[1]])
    labels = []

    def read(one, key):
        # In the order the file has them: a choice's come before or after its setting's own.
        for name, value in one.items():
            if name == 'label' and isinstance(value, str):
                labels.append(said(key, value))
            elif name == 'options' and isinstance(value, list):
                for option in value:
                    if isinstance(option, dict):
                        read(option, f'{key}.{option.get("value")}')
    for name, value in manifest.items():
        if name in ('slots', 'fields') and isinstance(value, list):
            for one in value:
                if isinstance(one, dict):
                    read(one, one.get('key'))
    found = list(_LABEL.finditer(text, *place))
    if len(found) != len(labels):           # something else has one: not guessed at
        return text
    for match, label in zip(reversed(found), reversed(labels)):
        new = json.dumps(label, ensure_ascii=False).replace('<', '\\u003c')
        text = text[:match.start()] + match.group(1) + new + text[match.end():]
    return text


# --- for a code editor -------------------------------------------------

FOLD_FROM = 200                 # characters: a shorter data: URL stays as it is
_DATA = re.compile(r"""data:([\w.+-]+/[\w.+-]+)[^\s"'()<>\\]{%d,}""" % FOLD_FROM)
_FOLDED = re.compile(r'data:[\w.+-]+/[\w.+-]+;\[(\d+): [\d.]+ KB\]')


def fold(text, kept=None):
    """(`text` with its long data: URLs as `data:image/png;[1: 84 KB]`, what
    each number stands for). `kept`: what those already in it stand for."""
    kept = dict(kept or {})
    numbers = {url: number for number, url in kept.items()}

    def short(match):
        url = match.group()
        if url not in numbers:
            numbers[url] = len(kept) + 1
            kept[numbers[url]] = url
        size = len(url) / 1024
        return f'data:{match.group(1)};[{numbers[url]}: {size:.1f} KB]' if size < 10 else \
            f'data:{match.group(1)};[{numbers[url]}: {size:.0f} KB]'
    if not kept and _FOLDED.search(text):       # it has such words of its own: left as it is
        return text, {}
    return _DATA.sub(short, text), kept


def unfold(text, kept):
    return _FOLDED.sub(lambda match: kept.get(int(match.group(1)), match.group()), text)


# --- problems, with their lines ----------------------------------------

_AT_LINE = re.compile(r'line (\d+)(?: (<style>))?(?:: )?')
_QUOTED = re.compile(r'"([^"]+)"')


def _css_line(doc, message, number):
    """The line of `message`, of the <style> that ends on line `number`: the
    first the stylesheet read as far as it has that problem."""
    span = next(((s, e) for s, e in doc.styles if doc.line(e) == number), None)
    if span is None:
        return number
    css = doc.text[span[0]:span[1]]
    if message == 'markup inside a stylesheet':
        found = theme_sanitize._MARKUP.search(css)
        return doc.line(span[0] + found.start()) if found else number
    ends = [m.end() for m in re.finditer('\n', css)] + [len(css)]
    first, last = 0, len(ends) - 1
    while first < last:
        middle = (first + last) // 2
        if message in [p[1:].removeprefix(':').strip() for p in theme_sanitize.check_css(css[:ends[middle]], 'x')]:
            last = middle
        else:
            first = middle + 1
    return doc.line(span[0]) + first


def located(text, problems):
    """[(line, message)] of the checker's `problems` (modules.themes.ThemeError)
    of `text`."""
    doc = Doc(text)
    place = doc.manifest()
    found = []
    for problem in problems:
        match = _AT_LINE.match(problem)
        if match:
            number, message = int(match.group(1)), problem[match.end():].strip()
            found.append((_css_line(doc, message, number) if match.group(2) else number, message or problem))
            continue
        if place is None:
            found.append((1, problem))
            continue
        json_error = re.search(r': line \d+ column \d+ \(char (\d+)\)$', problem)
        if json_error:
            found.append((doc.line(min(place[0] + int(json_error.group(1)), place[1])), problem[:json_error.start()]))
            continue
        found.append((_manifest_line(doc, place, problem), problem))
    return found


def _manifest_line(doc, place, problem):
    """Where the manifest, or the markup, has what a problem of it names."""
    markup = re.match(r'data-slot="([^"]*)"', problem)
    if markup:
        element = next((e for e in doc.elements if e.attrs.get('data-slot') == markup.group(1)), None)
        if element is not None:
            return doc.line(element.start)
    names = _QUOTED.findall(problem)
    first = re.match(r'(?:no )?([a-z_]+)', problem)
    unknown = re.match(r'(?:.*: )?unknown keys? \'?([\w-]+)', problem)
    for pattern in [rf'"key"\s*:\s*"{re.escape(name)}"' for name in names[:1]] + \
            ([rf'"{re.escape(unknown.group(1))}"\s*:'] if unknown else []) + \
            ([rf'"{first.group(1)}"\s*:'] if first else []):
        found = re.compile(pattern).search(doc.text, *place)
        if found:
            return doc.line(found.start())
    return doc.line(place[0])


_FUNCTION = re.compile(r'[\w-]*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)')
_ANIMATION_WORDS = {
    'none', 'inherit', 'initial', 'unset', 'revert', 'revert-layer', 'linear', 'ease', 'ease-in', 'ease-out', 'ease-in-out',
    'step-start', 'step-end', 'infinite', 'normal', 'reverse', 'alternate', 'alternate-reverse', 'forwards', 'backwards',
    'both', 'running', 'paused', 'auto', 'replace', 'add', 'accumulate', 'important'}


def _animations(value):
    """The @keyframes an `animation` or `animation-name` value names."""
    return [word for word in re.findall(r'(?<![\w.#%-])-?[A-Za-z_][\w-]*', _FUNCTION.sub(' ', strip_comments(value)))
            if word.lower() not in _ANIMATION_WORDS]


def warnings(text):
    """[(line, code, name)] of what a browser passes over in silence and an
    author would want to know: 'brace_extra' (a `}` that closes nothing, and
    takes the rule after it with it), 'brace_open' (a block never closed) and
    'keyframes' (an animation named that has no @keyframes)."""
    doc = Doc(text)
    found = []
    for start, end in doc.styles:
        opened, i = [], start
        while True:
            token = _STOP.search(text, i, end)
            if not token:
                break
            i = token.start()
            after = _skip(text, i)
            if after > i:
                i = after
                continue
            if text[i] == '{':
                opened.append(i)
            elif text[i] == '}':
                if opened:
                    opened.pop()
                else:
                    found.append((doc.line(i), 'brace_extra', ''))
            i += 1
        found += [(doc.line(at), 'brace_open', '') for at in opened]
    frames = set(doc.keyframes())

    def names(rules):
        for rule in rules:
            for declaration in rule.declarations:
                if declaration.name in ('animation', 'animation-name'):
                    found.extend((doc.line(declaration.start), 'keyframes', name)
                                 for name in _animations(declaration.text) if name not in frames)
            names(rule.rules)
    names(doc.rules)
    return sorted(found)
