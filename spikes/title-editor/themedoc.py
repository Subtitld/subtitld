"""Throwaway prototype (TITLE_EDITOR_PLAN.md, milestone 1): a theme file read
as text with the place of everything in it, and changed by replacing only
those places. Never written out from a tree.

    doc = Doc(text)
    doc.elements            the markup's elements, with their tag's place
    doc.rules               the CSS rules, nested, with their declarations
    doc.set_declaration(rule, 'top', '10px')
    doc.set_key('card-translate-in', 0, 'translate', '-90px 0')
    doc.undo()

Offsets are into `text`, a str. Standard library only.
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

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


def split_top(text, separator=','):
    """`text` cut at each `separator` outside parentheses and strings."""
    out, depth, start, i = [], 0, 0, 0
    while i < len(text):
        j = _skip(text, i)
        if j > i:
            i = j
            continue
        if text[i] == '(':
            depth += 1
        elif text[i] == ')':
            depth -= 1
        elif text[i] == separator and not depth:
            out.append(text[start:i].strip())
            start = i + 1
        i += 1
    out.append(text[start:].strip())
    return [piece for piece in out if piece]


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
        self.history = []           # (start, what was there, what is there now)
        self._read()

    def _read(self):
        reader = _Reader(self.text)
        self.elements = reader.elements
        self.rules = []
        for start, end in reader.styles:
            self.rules += parse_css(self.text, 0, start, end)[1]

    # reading
    def element(self, id_):
        return next((e for e in self.elements if e.attrs.get('id') == id_), None)

    def rule(self, selector):
        return next((r for r in self.rules if r.prelude == selector), None)

    def keyframes(self):
        return {r.prelude.split(None, 1)[1].strip('"\''): r for r in self.rules
                if re.match(r'@(-webkit-)?keyframes\s', r.prelude)}

    def value(self, rule, name):
        found = [d for d in rule.declarations if d.name == name]
        strong = [d for d in found if re.search(r'!\s*important$', d.text, re.IGNORECASE)]
        return (strong or found)[-1] if found else None

    # changing
    def replace(self, start, end, new):
        self.history.append((start, self.text[start:end], new))
        self.text = self.text[:start] + new + self.text[end:]
        self._read()

    def undo(self):
        start, old, new = self.history.pop()
        self.text = self.text[:start] + old + self.text[start + len(new):]
        self._read()

    def set_declaration(self, rule, name, value):
        found = self.value(rule, name)
        if found is not None:
            return self.replace(found.value_start, found.value_end, value)
        if rule.declarations:               # after the last one, written as it is
            last = rule.declarations[-1]
            before = self.text[self.text.rfind('\n', 0, last.start) + 1:last.start]
            own_line = not before.strip()
            tail = self.text[last.value_end:rule.body_end]
            semi = tail.find(';') if not tail.split(';')[0].strip() and ';' in tail else -1
            at = last.value_end + semi + 1 if semi >= 0 else last.value_end
            lead = ('' if semi >= 0 else ';') + ('\n' + before if own_line else ' ')
            return self.replace(at, at, f'{lead}{name}: {value};')
        return self.replace(rule.body_start, rule.body_start, f' {name}: {value}; ')

    def key(self, track, percent):
        names = {0: ('from', '0%'), 100: ('to', '100%')}.get(percent, (f'{percent:g}%',))
        return next((r for r in self.keyframes()[track].rules if r.prelude in names), None)

    def set_key(self, track, percent, name, value):
        key = self.key(track, percent)
        if key is not None:
            return self.set_declaration(key, name, value)
        rule = self.keyframes()[track]
        after = [r for r in rule.rules if _percent(r.prelude) < percent]
        if after:
            last = after[-1]
            before = self.text[self.text.rfind('\n', 0, last.start) + 1:last.start]
            lead = '\n' + before if not before.strip() else ' '
            return self.replace(last.body_end + 1, last.body_end + 1, f'{lead}{percent:g}% {{ {name}: {value}; }}')
        return self.replace(rule.body_start, rule.body_start, f' {percent:g}% {{ {name}: {value}; }}')

    def move_key(self, track, old, new):
        key = self.key(track, old)
        return self.replace(key.start, key.start + len(key.prelude), f'{new:g}%')

    def set_attribute(self, element, name, value):
        """`value` in double quotes, the rest of the tag as it was."""
        tag = self.text[element.start:element.tag_end]
        value = value.replace('&', '&amp;').replace('"', '&quot;')
        found = re.search(rf'''(\s{re.escape(name)}\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)''', tag, re.IGNORECASE)
        if found:
            return self.replace(element.start + found.start(2), element.start + found.end(2), f'"{value}"')
        at = element.start + 1 + len(element.tag)
        return self.replace(at, at, f' {name}="{value}"')


def _percent(prelude):
    word = prelude.split(',')[0].strip()
    return {'from': 0.0, 'to': 100.0}.get(word) if word in ('from', 'to') else float(word.rstrip('%'))


# --- the structure -----------------------------------------------------

PARTS = ('in', 'out', 'loop', 'drift')
_ID = re.compile(r'(?:\.theme-out )?#([\w-]+)(?: (\.line|\.word|\.char|li))?$')


def tracks(doc):
    """({(element id, inner, part): [(track, property names)]}, [why something
    is not in the structure])."""
    found, why = {}, []
    frames = doc.keyframes()
    named = set()
    for rule in doc.rules:
        for declaration in rule.declarations:
            if declaration.name not in ('animation', 'animation-name'):
                continue
            match = _ID.match(rule.prelude)
            if not match or doc.element(match.group(1)) is None:
                why.append(f'animated by {rule.prelude!r}, not by an id')
                continue
            for one in split_top(declaration.text):
                name = next((word for word in split_top(one, ' ') if word in frames), None)
                if name is None:
                    if one not in ('none',):
                        why.append(f'no @keyframes for {one!r}')
                    continue
                named.add(name)
                part = name.rsplit('-', 1)[-1]
                if part not in PARTS:
                    why.append(f'track {name!r} names no part')
                props = {d.name for key in frames[name].rules for d in key.declarations} - {'animation-timing-function'}
                if any(',' in key.prelude for key in frames[name].rules):
                    why.append(f'track {name!r} has keys listed together')
                if 'transform' in props:
                    why.append(f'track {name!r} animates transform')
                found.setdefault((match.group(1), match.group(2), part), []).append((name, sorted(props)))
        if rule.prelude.startswith(('@media', '@supports', '@container', '@layer')):
            why.append(rule.prelude.split()[0])
    why += [f'@keyframes {name} is used by nothing it can place' for name in frames if name not in named]
    return found, why
