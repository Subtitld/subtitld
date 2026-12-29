"""A theme file (modules.themes) as layers a canvas can show and change, for
the title editor (interface/title_editor.py, TITLE_EDITOR_PLAN.md).

`Design(text)` reads the file through theme_doc and changes it the same way:
every change is a small replacement in the text, so what it does not concern
keeps its bytes. An element goes by its number, `n`: its place among the
file's elements (theme_doc.Doc.elements), which only adding, removing and
moving elements change.

A property is changed where it is set, when the rule that sets it is that
element's alone (`winner`). Otherwise the element gets an id and a rule of
its own, and what shares the other rule stays as it is. A selector this does
not understand is never written to.

What the page knows and the file does not (sizes, places, what every property
comes to) is in `boxes`, from subtitle_styles/host.js: {n: {'base': {property:
value} with no animation, 'at': its box at the moment drawn, 'home': its box
with no animation}}. A box: c, its centre on the stage; w, h, its size before
it is turned; m, how it is turned and sized, all it is in included (a, b, c,
d); p, the same for what it is in alone.

`move`, `resize`, `turn` and `align` give changes, [(n, property, value)], and
write nothing: the preview tries them while the mouse is down, and `apply`
writes them when it is let go.
"""

import json
import math
import re
from dataclasses import dataclass, field

from subtitld.modules import theme_doc

MARK = 'data-subtitld-n'                # an element's number, in the copy the preview draws only
INLINE = {'span', 'b', 'i', 'u', 's', 'strong', 'em', 'small', 'sub', 'sup', 'mark', 'q', 'cite', 'abbr', 'time', 'bdi',
          'bdo', 'ruby', 'rt', 'rp', 'br', 'wbr'}
OUTSIDE = {'html', 'head', 'body', 'meta', 'title', 'style', 'script', 'link'}
TEXT, IMAGE, SHAPE, GROUP, LIST, DRAWING = 'text', 'image', 'shape', 'group', 'list', 'drawing'
# What else sets a property.
SHORTHANDS = {
    'background-color': ('background',), 'left': ('inset', 'inset-inline'), 'right': ('inset', 'inset-inline'),
    'top': ('inset', 'inset-block'), 'bottom': ('inset', 'inset-block'),
    'padding-left': ('padding',), 'padding-right': ('padding',), 'padding-top': ('padding',), 'padding-bottom': ('padding',),
    'margin-left': ('margin',), 'margin-right': ('margin',), 'margin-top': ('margin',), 'margin-bottom': ('margin',),
    'border-width': ('border',), 'border-style': ('border',), 'border-color': ('border',),
    'font-family': ('font',), 'font-size': ('font',), 'font-weight': ('font',), 'line-height': ('font',),
    'font-style': ('font',), 'overflow': (), 'gap': (), 'background-image': ('background',), 'mask-image': ('mask',),
    'mask-size': ('mask',), 'offset-path': ('offset',), 'offset-rotate': ('offset',),
    '-webkit-text-stroke-width': ('-webkit-text-stroke',), '-webkit-text-stroke-color': ('-webkit-text-stroke',)}
# What "let people change this" can make a setting of: the field's type, and its limits.
BINDABLE = {
    'color': ('color', {}), 'background-color': ('color', {}), 'border-color': ('color', {}), 'font-family': ('font', {}),
    'font-size': ('int', {'min': 4, 'max': 400, 'unit': 'px'}), 'border-radius': ('int', {'min': 0, 'max': 540, 'unit': 'px'}),
    'border-width': ('int', {'min': 0, 'max': 100, 'unit': 'px'}), 'gap': ('int', {'min': 0, 'max': 400, 'unit': 'px'}),
    'opacity': ('number', {'min': 0, 'max': 1, 'step': 0.05}), 'fill': ('color', {}), 'stroke': ('color', {}),
    'stroke-width': ('int', {'min': 0, 'max': 200, 'unit': 'px'}), '-webkit-text-stroke-color': ('color', {})}
_KEY = re.compile(r'[^a-z0-9]+')


@dataclass
class Layer:
    n: int
    kind: str
    name: str                           # its data-name, or ''
    tag: str
    slot: str = ''                      # its data-slot
    key: str = ''                       # what it goes by across changes of the file
    parent: int = -1                    # the layer it is in, -1: none
    children: list = field(default_factory=list)


# --- selectors ---------------------------------------------------------

_PART = re.compile(r"""(?P<tag>^(?:[a-zA-Z][\w-]*|\*))|\#(?P<id>[\w-]+)|\.(?P<cls>[\w-]+)
    |\[\s*(?P<attr>[\w:-]+)\s*(?:(?P<op>[~|^$*]?=)\s*(?:"(?P<v1>[^"]*)"|'(?P<v2>[^']*)'|(?P<v3>[^\]\s]+))\s*)?\]
    |(?P<element>::[\w-]+(?:\([^)]*\))?|:(?:before|after|first-line|first-letter)\b)
    |:(?P<pseudo>[\w-]+)(?:\((?P<arg>[^()]*)\))?""", re.X)


def split_top(text, mark=','):
    """`text` at each `mark` outside brackets and strings."""
    out, depth, start, quote = [], 0, 0, ''
    for i, c in enumerate(text):
        if quote:
            quote = '' if c == quote and text[i - 1] != '\\' else quote
        elif c in '"\'':
            quote = c
        elif c in '([':
            depth += 1
        elif c in ')]':
            depth -= 1
        elif c == mark and not depth:
            out.append(text[start:i].strip())
            start = i + 1
    return [piece for piece in out + [text[start:].strip()] if piece]


def _compound(text):
    """A compound selector's parts; None when it is not understood."""
    parts, i = [], 0
    while i < len(text):
        match = _PART.match(text, i)
        if not match or match.end() == i:
            return None
        parts.append(match)
        i = match.end()
    return parts or None


def _complex(selector):
    """[(combinator before it, its parts)] of one selector; None when it is
    not understood."""
    pieces = re.findall(r'\s*[>+~]\s*|\s+|(?:\[[^\]]*\]|\([^)]*\)|[^\s>+~\[(])+', selector.strip())
    out, before = [], ''
    for piece in pieces:
        if not piece.strip() or piece.strip() in '>+~':
            before = piece.strip() or ' '
            if not out:
                return None
            continue
        parts = _compound(piece)
        if parts is None:
            return None
        out.append((before, parts))
        before = ''
    return out if out and not before else None


def specificity(selector):
    """(ids, classes, elements) of one selector."""
    ids = classes = tags = 0
    for _before, parts in _complex(selector) or []:
        for part in parts:
            kind = part.lastgroup
            if part.group('id'):
                ids += 1
            elif part.group('tag'):
                tags += part.group('tag') != '*'
            elif part.group('element'):
                tags += 1
            elif part.group('pseudo') == 'not':
                inner = specificity(part.group('arg') or '')
                ids, classes, tags = ids + inner[0], classes + inner[1], tags + inner[2]
            elif kind:
                classes += 1
    return ids, classes, tags


class _Node:
    """An element as selectors see it in the page: the file's own, or one
    host.js draws it in."""

    def __init__(self, tag, attrs, parent, element=None):
        self.tag, self.attrs, self.parent, self.element = tag, attrs, parent, element
        self.classes = set((attrs.get('class') or '').split())


# --- numbers and colours -----------------------------------------------

_PX = re.compile(r'-?(?:\d+\.?\d*|\.\d+)(?:px)?')
_VAR = re.compile(r'var\(\s*--([\w-]+)\s*\)')


def number(value):
    """A CSS number written short."""
    return f'{round(value, 1):g}' if abs(value) >= 0.05 else '0'


def px(value):
    return number(value) + ('px' if number(value) != '0' else '')


def as_px(text):
    """The pixels of "12px" or "0"; None for anything else."""
    text = (text or '').strip()
    return float(text.removesuffix('px')) if _PX.fullmatch(text) and (text.endswith('px') or float(text) == 0) else None


def _more(text, by):
    """A length with `by` pixels more."""
    plain = as_px(text)
    if plain is not None:
        return px(plain + by)
    found = re.fullmatch(r'calc\((.*) ([+-]) ([\d.]+)px\)', text)
    if found:
        text, by = found.group(1), by + float(found.group(3)) * (1 if found.group(2) == '+' else -1)
        text = text if re.fullmatch(r'[\w.%()-]+', text) else f'({text})'
    elif text.startswith('calc('):
        text = text[4:]
    return text if number(by) == '0' else f'calc({text} {"+" if by > 0 else "-"} {number(abs(by))}px)'


def moved_by(translate, dx, dy):
    """A `translate` value moved by (dx, dy) more."""
    parts = split_top(translate if translate and translate != 'none' else '0 0', ' ')
    parts += ['0'] * (2 - len(parts))
    return ' '.join([_more(parts[0], dx), _more(parts[1], dy)] + parts[2:])


def hex_color(css):
    """"#aarrggbb" of a colour as the page gives it (rgb(), rgba()), or as
    written in hex; None for any other."""
    css = (css or '').strip()
    found = re.fullmatch(r'rgba?\(([^)]*)\)', css)
    if found:
        parts = [p for p in re.split(r'[\s,/]+', found.group(1)) if p]
        try:
            red, green, blue = (max(0, min(255, round(float(p)))) for p in parts[:3])
            alpha = float(parts[3].rstrip('%')) / (100 if parts[3].endswith('%') else 1) if len(parts) > 3 else 1.0
        except ValueError:
            return None
        return f'#{round(max(0.0, min(1.0, alpha)) * 255):02x}{red:02x}{green:02x}{blue:02x}'
    if re.fullmatch(r'#[0-9a-fA-F]{6}', css):
        return '#ff' + css[1:].lower()
    if re.fullmatch(r'#[0-9a-fA-F]{8}', css):
        return ('#' + css[7:9] + css[1:7]).lower()
    return None


def css_color(value):
    """"#aarrggbb" as CSS has it."""
    alpha = int(value[1:3], 16)
    return '#' + value[3:] if alpha == 255 else \
        f'rgba({int(value[3:5], 16)}, {int(value[5:7], 16)}, {int(value[7:9], 16)}, {round(alpha / 255, 3):g})'


def css_string(text):
    return '"' + re.sub(r'["\\]', lambda m: '\\' + m.group(), text) + '"'


def _times(m, v):
    return m[0] * v[0] + m[2] * v[1], m[1] * v[0] + m[3] * v[1]


def _back(m, v):
    """The vector `m` makes `v` of."""
    det = m[0] * m[3] - m[1] * m[2]
    if abs(det) < 1e-9:
        return v
    return (m[3] * v[0] - m[2] * v[1]) / det, (-m[1] * v[0] + m[0] * v[1]) / det


def corners(box):
    """The four corners of a box, on the stage, from its top left round."""
    x, y = box['c']
    return [(x + dx, y + dy) for dx, dy in (_times(box['m'], (sx * box['w'] / 2, sy * box['h'] / 2))
                                          for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)))]


def bounds(box):
    """(left, top, right, bottom) of a box as it is turned."""
    points = corners(box)
    return (min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points))


def _pointed(text, ids):
    """Markup or CSS with what points at ids (url(#…), href="#…") pointing at
    their new names."""
    def new(match):
        return match.group(1) + ids.get(match.group(2), match.group(2)) + match.group(3)
    text = re.sub(r'(url\(\s*["\']?#)([\w-]+)(["\']?\s*\))', new, text)
    return re.sub(r'(\bhref\s*=\s*["\']#)([\w-]+)(["\'])', new, text)


# --- the design --------------------------------------------------------

def marked(text):
    """`text` with every element of its body numbered, for the page to say
    which is where."""
    out, last = [], 0
    for n, element in enumerate(theme_doc.Doc(text).elements):
        if element.tag in OUTSIDE:
            continue
        at = element.start + 1 + len(element.tag)
        out += [text[last:at], f' {MARK}="{n}"']
        last = at
    return ''.join(out) + text[last:]


class Design:
    def __init__(self, text, attributes=None):
        """`attributes`: what the page's root element has of the settings
        (data-box: "1"), which rules may depend on."""
        self.attributes = attributes or {}
        self._read(text)

    def _read(self, text):
        self.text = text
        self.doc = theme_doc.Doc(text)
        self.elements = self.doc.elements
        self._nodes = {}
        self._selectors = {}
        self._matched = {}

    def _replace(self, start, end, new):
        self._read(self.text[:start] + new + self.text[end:])

    def number_of(self, element):
        return next((n for n, other in enumerate(self.elements) if other is element), -1)

    # --- reading ---------------------------------------------------------
    def manifest(self):
        place = self.doc.manifest()
        try:
            found = json.loads(self.text[place[0]:place[1]]) if place else {}
        except ValueError:
            found = {}
        return found if isinstance(found, dict) else {}

    def _kind(self, element):
        slot = element.attrs.get('data-slot')
        if slot is not None:
            kind = next((s.get('type', 'text') for s in self.manifest().get('slots') or []
                         if isinstance(s, dict) and s.get('key') == slot), 'text')
            return {'image': IMAGE, 'list': LIST}.get(kind, TEXT)
        if element.tag == 'svg':
            return DRAWING
        if element.tag == 'img':
            return IMAGE
        own, last = [], element.tag_end
        for child in element.children:
            own.append(self.text[last:child.start])
            last = self._after(child)
        own.append(re.sub(r'</[^>]*>?\s*$', '', self.text[last:element.end]) if element.end > last else '')
        words = re.sub(r'<!--.*?-->', '', ''.join(own), flags=re.S).strip()
        if words and all(self._plain(child) for child in element.children) or 'data-item' in element.attrs:
            return TEXT
        return GROUP if element.children else SHAPE

    def _plain(self, element):
        return element.tag in INLINE and 'data-slot' not in element.attrs and all(self._plain(c) for c in element.children)

    def _after(self, element):
        """Just after an element's end tag (theme_doc has its `end` at it)."""
        if element.end == element.tag_end and element.tag in theme_doc.VOID:
            return element.end
        found = re.compile(rf'</{re.escape(element.tag)}\s*>', re.I).match(self.text, element.end)
        return found.end() if found else element.end

    def layers(self):
        """[Layer] of the body, in the file's order."""
        found = []
        body = next((e for e in self.elements if e.tag == 'body'), None)
        numbers = {id(e): n for n, e in enumerate(self.elements)}

        def walk(elements, parent):
            for element in elements:
                if element.tag in OUTSIDE or element.tag in ('br', 'wbr'):
                    if element.tag in ('html', 'body'):
                        walk(element.children, parent)
                    continue
                n = numbers[id(element)]
                layer = Layer(n, self._kind(element), element.attrs.get('data-name') or '', element.tag,
                              element.attrs.get('data-slot') or '', element.attrs.get('id') or f'{element.tag}:{n}',
                              parent.n if parent else -1)
                found.append(layer)
                if parent:
                    parent.children.append(n)
                if layer.kind == GROUP:
                    walk(element.children, layer)
                elif layer.kind == LIST:
                    walk(element.children[:1], layer)       # the pattern: the rest is a sample
        walk(body.children if body else self.elements, None)
        return found

    def layer(self, n):
        return next((layer for layer in self.layers() if layer.n == n), None)

    # --- the cascade -----------------------------------------------------
    def _node(self, element):
        node = self._nodes.get(id(element))
        if node is None:
            parent = element.parent
            if parent is None or parent.tag in ('body', 'html', '#root'):
                html = next((e for e in self.elements if e.tag == 'html'), None)
                root = _Node('html', {**(html.attrs if html else {}), **self.attributes}, None)
                above = _Node('body', {}, root)
                for attrs in ({'id': 'subtitld-stage'}, {'id': 'safe'}, {'class': 'cue subtitld-frame'}):
                    above = _Node('div', attrs, above)
            else:
                above = self._node(parent)
            node = self._nodes[id(element)] = _Node(element.tag, element.attrs, above, element)
        return node

    def _is(self, node, parts):
        """Whether `node` is what a compound's parts say; None: not known."""
        known = True
        for part in parts:
            if part.group('element'):
                return False                # what is drawn in it, not the element
            if part.group('tag'):
                ok = part.group('tag') in ('*', node.tag)
            elif part.group('id'):
                ok = node.attrs.get('id') == part.group('id')
            elif part.group('cls'):
                ok = part.group('cls') in node.classes
            elif part.group('attr'):
                name, op = part.group('attr'), part.group('op')
                has = node.attrs.get(name)
                want = next((v for v in (part.group('v1'), part.group('v2'), part.group('v3')) if v is not None), '')
                if name not in node.attrs:
                    ok = False              # data-empty among them: what it is with nothing in it
                elif op is None:
                    ok = True
                elif op == '=':
                    ok = (has or '') == want
                else:
                    ok = None
            else:
                pseudo = part.group('pseudo')
                if pseudo == 'root':
                    ok = node.tag == 'html'
                elif pseudo == 'not':
                    inner = [_compound(one) for one in split_top(part.group('arg') or '')]
                    each = [self._is(node, one) if one else None for one in inner]
                    ok = False if True in each else None if None in each or not each else True
                elif pseudo in ('first-child', 'last-child') and node.element is not None and node.element.parent:
                    ok = node.element.parent.children[0 if pseudo == 'first-child' else -1] is node.element
                else:
                    ok = None
            if ok is False:
                return False
            known = known and ok
        return True if known else None

    def _matches(self, node, chain):
        combinator, parts = chain[-1]
        here = self._is(node, parts)
        if here is False or len(chain) == 1:
            return here
        if combinator in ('+', '~'):
            return None
        above, best = node.parent, False
        while above is not None:
            found = self._matches(above, chain[:-1])
            if found:
                return here
            best = None if found is None else best
            if combinator == '>':
                break
            above = above.parent
        return best

    def matched(self, selector):
        """The elements one selector is of, by number; None when that is not
        known for certain."""
        if selector not in self._matched:
            chain = _complex(selector)
            found = None
            if chain is not None:
                each = [(n, self._matches(self._node(e), chain)) for n, e in enumerate(self.elements)
                        if e.tag not in OUTSIDE]
                found = None if any(ok is None for _n, ok in each) else {n for n, ok in each if ok}
            self._matched[selector] = found
        return self._matched[selector]

    def _rules(self, n):
        """[(rule, whether it is of `n` alone, its specificity, its place)]
        of the rules that `n` is drawn by, as far as they are understood."""
        found = []
        for place, rule in enumerate(self.doc.rules):
            if rule.prelude.startswith('@'):
                continue
            selectors = split_top(rule.prelude)
            each = [(one, self.matched(one)) for one in selectors]
            mine = [one for one, numbers in each if numbers and n in numbers]
            if mine:
                alone = all(numbers is not None and numbers <= {n} for _one, numbers in each) \
                    and not any('data-empty' in one for one in selectors)
                found.append((rule, alone, max(specificity(one) for one in mine), place))
        return found

    def _inline(self, n):
        """The declarations of an element's style attribute."""
        span = self._attribute(n, 'style')
        if span is None or '&' in self.text[span[0]:span[1]]:
            return []
        return theme_doc.parse_css(self.text, 0, span[0] + 1, span[1] - 1, inside=True)[0]

    def winner(self, n, name):
        """(declaration, its rule or None for the style attribute, whether it
        is `n`'s alone) of what sets property `name` of `n`; None: nothing
        that is understood."""
        names = (name, *SHORTHANDS.get(name, ()))
        best = None
        for rule, alone, weight, place in self._rules(n):
            for at, declaration in enumerate(rule.declarations):
                if declaration.name in names:
                    order = ('!important' in declaration.text.replace(' ', ''), False, weight, place, at)
                    if best is None or order > best[0]:
                        best = (order, declaration, rule, alone)
        for at, declaration in enumerate(self._inline(n)):
            if declaration.name in names:
                order = ('!important' in declaration.text.replace(' ', ''), True, (0, 0, 0), 0, at)
                if best is None or order > best[0]:
                    best = (order, declaration, None, True)
        return best[1:] if best else None

    def declared(self, n, name):
        """What the file has for a property, '' when nothing."""
        found = self.winner(n, name)
        return re.sub(r'\s*!\s*important$', '', found[0].text) if found else ''

    def setting(self, n, name):
        """The key of the setting a property takes its value from, or ''."""
        match = _VAR.fullmatch(self.declared(n, name))
        if not match:
            return ''
        key = match.group(1).replace('-', '_')
        return key if any(isinstance(f, dict) and f.get('key') == key for f in self.manifest().get('fields') or []) else ''

    # --- attributes ------------------------------------------------------
    def _attribute(self, n, name):
        """(start, end) of an attribute's value in the text, its quotes in it."""
        element = self.elements[n]
        tag = self.text[element.start:element.tag_end]
        found = re.search(rf'''\s{re.escape(name)}\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)''', tag, re.I)
        return (element.start + found.start(1), element.start + found.end(1)) if found else None

    def set_attribute(self, n, name, value):
        """An attribute's value; None takes the attribute out."""
        element, span = self.elements[n], self._attribute(n, name)
        if value is None:
            tag = self.text[element.start:element.tag_end]
            found = re.search(rf'''\s+{re.escape(name)}(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?(?=[\s/>])''', tag, re.I)
            if found:
                self._replace(element.start + found.start(), element.start + found.end(), '')
            return
        value = '"' + value.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;') + '"'
        if span:
            self._replace(*span, value)
        else:
            at = element.start + 1 + len(element.tag)
            self._replace(at, at, f' {name}={value}')

    def ids(self):
        return {e.attrs['id'] for e in self.elements if e.attrs.get('id')}

    def free_id(self, wanted):
        """An id none has yet, from a name."""
        base = _KEY.sub('-', wanted.lower()).strip('-') or 'layer'
        base = base if base[0].isalpha() else 'layer-' + base
        taken, found, more = self.ids() | {'subtitld-stage', 'safe'}, base, 2
        while found in taken or re.search(rf'#{re.escape(found)}\b', self.text):
            found, more = f'{base}-{more}', more + 1
        return found

    def ensure_id(self, n):
        element = self.elements[n]
        if not element.attrs.get('id'):
            name = element.attrs.get('data-name') or element.attrs.get('data-slot') or \
                (element.attrs.get('class') or '').split(' ')[0] or element.tag
            self.set_attribute(n, 'id', self.free_id(name))
        return self.elements[n].attrs['id']

    # --- properties ------------------------------------------------------
    def set(self, n, name, value):
        """Property `name` of `n`, nothing of any other element's; None takes
        out what the element itself has for it. `d`, a path's points as CSS
        has them, is its attribute."""
        if name == 'd':
            self.set_attribute(n, 'd', value[value.index('"') + 1:value.rindex('"')])
            return
        found = self.winner(n, name)
        if value is None:
            while found is not None and found[2] and found[0].name == name:
                self._drop(found[0])
                found = self.winner(n, name)
            return
        if found is not None and found[2]:
            declaration, rule = found[0], found[1]
            if declaration.name == name or (declaration.name, name) == ('background', 'background-color'):
                important = re.search(r'\s*!\s*important$', declaration.text)
                self._replace(declaration.value_start, declaration.value_end, value + (important.group() if important else ''))
                return
            if rule is not None:
                self._add(rule, name, value)
                return
        # A rule of its own that nothing it is drawn by outweighs.
        rules = self._rules(n)
        heaviest = max((weight for _r, _a, weight, _p in rules), default=(0, 0, 0))
        own = [rule for rule, alone, weight, _place in rules if alone and not re.search(r'(?::root|html)\[', rule.prelude)
               and (weight >= (1, 0, 0) or weight >= heaviest and rule is rules[-1][0])]
        if own:
            self._add(own[-1], name, value)
            return
        self.add_rule(f'#{self.ensure_id(n)}', [(name, value)])

    def _add(self, rule, name, value):
        """A declaration more at the end of a rule, written as its others are."""
        if not rule.declarations:
            self._replace(rule.body_start, rule.body_end, f' {name}: {value}; ')
            return
        last = rule.declarations[-1]
        before = self.text[self.text.rfind('\n', 0, last.start) + 1:last.start]
        rest = self.text[last.value_end:rule.body_end]
        ended = re.match(r'\s*;', rest)
        at = last.value_end + (ended.end() if ended else 0)
        self._replace(at, at, ('' if ended else ';') + ('\n' + before if not before.strip() else ' ') + f'{name}: {value};')

    def _drop(self, declaration):
        start, end = declaration.start, declaration.value_end
        ended = re.compile(r'\s*;').match(self.text, end)
        end = ended.end() if ended else end
        line = self.text.rfind('\n', 0, start)
        after = re.compile(r'[ \t]*(?=\r?\n)').match(self.text, end)
        if line >= 0 and not self.text[line + 1:start].strip() and after:
            start, end = line, after.end()
            if self.text[start - 1:start] == '\r':
                start -= 1
        elif self.text[end:end + 1] == ' ':
            end += 1
        self._replace(start, end, '')

    def add_rule(self, selector, declarations):
        """A rule more, after the last one that is not an at-rule."""
        body = f'{selector} {{ ' + ' '.join(f'{name}: {value};' for name, value in declarations) + ' }'
        if len(body) > 100:
            body = f'{selector} {{\n' + ''.join(f'    {name}: {value};\n' for name, value in declarations) + '  }'
        rules = [r for r in self.doc.rules if r.body_start > 0 and not r.prelude.startswith('@')]
        if rules:
            at = max(r.body_end for r in rules) + 1
            self._replace(at, at, f'\n  {body}')
        elif self.doc.styles:
            at = self.doc.styles[0][0]
            self._replace(at, at, f'\n  {body}\n')
        else:
            head = re.search(r'</head\s*>', self.text, re.I)
            at = head.start() if head else self.doc.manifest()[1]
            self._replace(at, at, f'<style>\n  {body}\n</style>\n')

    def apply(self, changes):
        for n, name, value in changes:
            self.set(n, name, value)

    # --- gestures, as changes ----------------------------------------------
    def _shift(self, n, base, x, y):
        """Changes that move `n` by (x, y) in what it is in."""
        changes = []
        if base.get('display') == 'inline':
            changes.append((n, 'display', 'inline-block'))
        rest = [x, y]
        if base.get('position') in ('absolute', 'fixed'):
            for axis, (near, far) in enumerate((('left', 'right'), ('top', 'bottom'))):
                set_ = [self.winner(n, side) for side in (near, far)]
                has = [w is not None and self.declared(n, side) != 'auto' for w, side in zip(set_, (near, far))]
                if has[0] == has[1]:
                    continue                    # held by both sides, or by neither
                side, sign, found = (near, 1, set_[0]) if has[0] else (far, -1, set_[1])
                plain = as_px(self.declared(n, side))
                if plain is None or found[0].name != side:
                    continue                    # a value that follows something: left to follow it
                if number(rest[axis]) != '0':
                    changes.append((n, side, px(plain + sign * rest[axis])))
                rest[axis] = 0
        if number(rest[0]) != '0' or number(rest[1]) != '0':
            changes.append((n, 'translate', moved_by(base.get('translate'), *rest)))
        return changes

    def move(self, n, boxes, dx, dy):
        """`n` moved by (dx, dy) on the stage."""
        box = boxes[n]
        return self._shift(n, box['base'], *_back(box['home']['p'], (dx, dy)))

    def resize(self, n, boxes, handle, dx, dy, ratio=False, across_only=False):
        """`n` with its side or corner `handle` (-1, 0 or 1 across and down)
        moved by (dx, dy) on the stage, the side across it staying put."""
        box = boxes[n]
        base, home = box['base'], box['home']
        x, y = _back(home['m'], (dx, dy))
        wider, taller = handle[0] * x, handle[1] * y
        if ratio and home['w'] and home['h']:
            by = max((wider / home['w'], taller / home['h']), key=abs)
            wider, taller = by * home['w'], by * home['h']
        wider, taller = max(wider, 1 - home['w']), max(taller, 1 - home['h'])
        changes = []
        sized = handle[0] or ratio, (handle[1] or ratio) and not across_only
        for on, name, more, size in zip(sized, ('width', 'height'), (wider, taller), ('w', 'h')):
            if on:
                known = as_px(base.get(name))
                changes.append((n, name, px(max(1.0, (home[size] if known is None else known) + more))))
        if base.get('max-width') not in (None, 'none') and sized[0]:
            changes.append((n, 'max-width', 'none'))
        parent = next((b for b in boxes.values() if b is not box and b.get('n') == box.get('parent')), None)
        if parent and 'flex' in parent['base'].get('display', '') and base.get('position') not in ('absolute', 'fixed'):
            changes.append((n, 'flex-shrink', '0'))
        if not sized[1]:
            taller = 0
        if not sized[0]:
            wider = 0
        # Where its middle goes by itself, and where it has to.
        grows = self.grows(n, base)
        turned = _back(home['p'], (home['m'][0], home['m'][1])), _back(home['p'], (home['m'][2], home['m'][3]))
        want = _times((*turned[0], *turned[1]), (handle[0] * wider / 2, handle[1] * taller / 2))
        shift = self._shift(n, base, want[0] - grows[0] * wider / 2, want[1] - grows[1] * taller / 2)
        return changes + shift

    def grows(self, n, base):
        """Which way `n` grows across and down when it is made bigger: 1 to
        the right or down, -1 to the left or up, 0 to both sides."""
        found = []
        for near, far in (('left', 'right'), ('top', 'bottom')):
            free = base.get('position') in ('absolute', 'fixed')
            has = [free and self.declared(n, side) not in ('', 'auto') for side in (near, far)]
            found.append(0 if all(has) else -1 if has[1] else 1)
        return found

    def turn(self, n, boxes, degrees):
        """`n` turned by so many degrees more, clockwise."""
        base = boxes[n]['base']
        now = re.fullmatch(r'(-?[\d.]+)deg', base.get('rotate') or '')
        angle = ((float(now.group(1)) if now else 0) + degrees + 180) % 360 - 180
        changes = [(n, 'display', 'inline-block')] if base.get('display') == 'inline' else []
        return changes + [(n, 'rotate', f'{number(angle)}deg')]

    def align(self, numbers, boxes, where, area):
        """Changes that line `numbers` up: `where` is left, center, right,
        top, middle or bottom, of `area` for one, of all of them for more."""
        found = {n: bounds(boxes[n]['home']) for n in numbers}
        if len(found) > 1:
            area = (min(b[0] for b in found.values()), min(b[1] for b in found.values()),
                    max(b[2] for b in found.values()), max(b[3] for b in found.values()))
        changes = []
        for n, (left, top, right, bottom) in found.items():
            dx = {'left': area[0] - left, 'right': area[2] - right, 'center': (area[0] + area[2] - left - right) / 2}.get(where, 0)
            dy = {'top': area[1] - top, 'bottom': area[3] - bottom, 'middle': (area[1] + area[3] - top - bottom) / 2}.get(where, 0)
            changes += self.move(n, boxes, dx, dy)
        return changes

    # --- how it is placed --------------------------------------------------
    def _in_parent(self, n, boxes, stage):
        """(left, top, right, bottom): how far `n`'s sides are from those of
        what it is in (the stage, for one in nothing)."""
        home = boxes[n]['home']
        parent = boxes.get(boxes[n].get('parent', -1))
        if parent is None:
            middle, width, height, edge = (stage[0] / 2, stage[1] / 2), stage[0], stage[1], 0
        else:
            middle, width, height = parent['home']['c'], parent['home']['w'], parent['home']['h']
            edge = as_px(parent['base'].get('border-width')) or 0
        x, y = _back(home['p'], (home['c'][0] - middle[0], home['c'][1] - middle[1]))
        return (width / 2 + x - home['w'] / 2 - edge, height / 2 + y - home['h'] / 2 - edge,
                width / 2 - x - home['w'] / 2 - edge, height / 2 - y - home['h'] / 2 - edge)

    def place_free(self, n, boxes, stage, across=None, down=None):
        """`n` put by itself where it is, held by a side of what it is in, so
        it keeps its distance from it in a picture of another shape: `across`
        left, center or right, `down` top, middle or bottom; by the nearest
        when not said."""
        left, top, right, bottom = self._in_parent(n, boxes, stage)
        home, base = boxes[n]['home'], boxes[n]['base']
        parent = boxes[n].get('parent', -1)
        if parent in boxes and boxes[parent]['base'].get('position') == 'static':
            self.set(parent, 'position', 'relative')
        across = across or ('left' if left <= right else 'right')
        down = down or ('top' if top <= bottom else 'bottom')
        # What it was moved by goes into the place.
        self.set(n, 'translate', None)
        if self.declared(n, 'translate') not in ('', 'none'):
            self.set(n, 'translate', 'none')
        self.set(n, 'position', 'absolute')
        for (near, far), (mine, other), held, middle, size, margins in (
                (('left', 'right'), (left, right), across, 'center', 'width', ('margin-left', 'margin-right')),
                (('top', 'bottom'), (top, bottom), down, 'middle', 'height', ('margin-top', 'margin-bottom'))):
            if held == middle:
                # Both sides at the same distance but for how far off the middle it is.
                off = (mine - other) / 2
                self.set(n, near, px(off))
                self.set(n, far, px(-off))
                for margin in margins:
                    self.set(n, margin, 'auto')
                if as_px(self.declared(n, size)) is None:
                    self.set(n, size, 'fit-content')
                continue
            side, other_side, value = (near, far, mine) if held == near else (far, near, other)
            self.set(n, other_side, None)
            if self.declared(n, other_side) not in ('', 'auto'):
                self.set(n, other_side, 'auto')
            for margin in margins:
                if as_px(base.get(margin)) or self.declared(n, margin) == 'auto':
                    self.set(n, margin, '0')
            if self.declared(n, size) == 'fit-content':
                self.set(n, size, None)
            self.set(n, side, px(value))
        if not home['w']:
            self.set(n, 'width', '100px')

    def held(self, n):
        """(across, down) of one placed by itself, as `place_free` has them."""
        def side(near, far, middle):
            has = [self.declared(n, one) not in ('', 'auto') for one in (near, far)]
            return middle if all(has) else far if has[1] else near
        return side('left', 'right', 'center'), side('top', 'bottom', 'middle')

    def place_in_line(self, n):
        """`n` back among the others of what it is in."""
        for name in ('position', 'left', 'top', 'right', 'bottom', 'z-index', 'translate', 'margin-left', 'margin-right',
                     'margin-top', 'margin-bottom'):
            self.set(n, name, None)
        for name in ('width', 'height'):
            if self.declared(n, name) == 'fit-content':
                self.set(n, name, None)
        if self.declared(n, 'position') in ('absolute', 'fixed'):
            self.set(n, 'position', 'static')

    def cover_picture(self, on, boxes, stage):
        """Whether the title is laid out over the whole picture, each of its
        layers in its own place, or put somewhere as one block."""
        top = [layer.n for layer in self.layers() if layer.parent < 0]
        if on:
            for n in top:
                if n in boxes:
                    self.place_free(n, boxes, stage)
        else:
            for n in top:
                self.place_in_line(n)
        self._read(theme_doc.set_manifest(self.text, 'ignores_position', on))

    def _holder_of(self, element):
        """The number of what an element is in; -1: the body."""
        n = self.number_of(element.parent)
        return -1 if n < 0 or self.elements[n].tag in OUTSIDE else n

    def _in_line(self, ahead, boxes):
        """(x, y) on the stage where one in no group, before element `ahead`
        (None: at the end), would come in line. In a title that is one block
        what is by itself is placed from there, with no left or top: those
        count from what places the title, and that is not always the same.
        None for one laid out over the picture, or with nothing in line."""
        if self.manifest().get('ignores_position') is True:
            return None
        lines = [(self.elements[n].start, bounds(box['home'])) for n, box in (boxes or {}).items()
                 if box.get('parent', -1) < 0 and box['home']['w'] and n < len(self.elements)
                 and box['base'].get('position') not in ('absolute', 'fixed')]
        if not lines:
            return None
        over = [b[3] for start, b in lines if ahead is None or start < ahead.start]
        return min(b[0] for _start, b in lines), max(over) if over else min(b[1] for _start, b in lines)

    def _put(self, n, home, holder, in_line=None):
        """`n`, by itself, where `home` has it: in `holder` (a box; None: in
        no group), or from its place in line (`_in_line`)."""
        x, y = home['c']
        if holder is not None:
            edge = as_px(holder['base'].get('border-width')) or 0
            across, down = _back(holder['home']['m'], (x - holder['home']['c'][0], y - holder['home']['c'][1]))
            x, y = holder['home']['w'] / 2 + across - edge, holder['home']['h'] / 2 + down - edge
        x, y = x - home['w'] / 2, y - home['h'] / 2
        for name, usual in (('right', 'auto'), ('bottom', 'auto'), ('left', 'auto'), ('top', 'auto'), ('translate', 'none'),
                            ('margin-left', '0'), ('margin-right', '0'), ('margin-top', '0'), ('margin-bottom', '0')):
            self.set(n, name, None)
            if self.declared(n, name) not in ('', '0', '0px', usual):
                self.set(n, name, usual)
        if in_line is not None:
            self.set(n, 'translate', f'{px(x - in_line[0])} {px(y - in_line[1])}')
        else:
            self.set(n, 'left', px(x))
            self.set(n, 'top', px(y))

    # --- adding, removing, ordering ----------------------------------------
    def _line_of(self, at):
        """The indentation of the line `at` is on, when nothing is before it."""
        before = self.text[self.text.rfind('\n', 0, at) + 1:at]
        return before if not before.strip() else None

    def _insert(self, parent, before, markup):
        """`markup` in element `parent` (-1: the body), before element
        `before` (-1: at the end). The new element's number."""
        if before >= 0:
            at = self.elements[before].start
            indent = self._line_of(at)
            self._replace(at, at, markup + ('\n' + indent if indent is not None else ' '))
            return next(n for n, e in enumerate(self.elements) if e.start == at)
        holder = self.elements[parent] if parent >= 0 else next(e for e in self.elements if e.tag == 'body')
        at = holder.end
        while at > holder.tag_end and self.text[at - 1].isspace():
            at -= 1
        kids = [e for e in holder.children if e.tag not in OUTSIDE]
        indent = self._line_of(kids[-1].start) if kids else (self._line_of(holder.start) or '') + '  '
        own = self._line_of(holder.start) or ''
        lead = '\n' + (indent if indent is not None else own + '  ')
        tail = '' if '\n' in self.text[at:holder.end] else '\n' + own
        self._replace(at, at, lead + markup + tail)
        return next(n for n, e in enumerate(self.elements) if e.start == at + len(lead))

    def add(self, markup, name, declarations, parent=-1, boxes=None):
        """An element more: `markup` with ID and NAME in it, at the end of
        `parent`; in a group, over its middle. By itself over the title when
        it is in none: what is there stays where it is. Its number."""
        id_ = self.free_id(name)
        safe = name.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')
        size = dict(declarations)
        holder = (boxes or {}).get(parent)
        whole = self.manifest().get('ignores_position') is True
        if parent >= 0 and holder and holder['base'].get('position') == 'static':
            self.set(parent, 'position', 'relative')
        if parent >= 0 and holder or whole:
            width, height = (holder['home']['w'], holder['home']['h']) if parent >= 0 and holder else (1920, 1080)
            across, down = as_px(size.get('width')) or 200, as_px(size.get('height')) or 60
            declarations = [('position', 'absolute'), ('left', px((width - across) / 2)), ('top', px((height - down) / 2))] + \
                declarations
        else:
            declarations = [('position', 'absolute')] + declarations
            around = [bounds(box['home']) for box in (boxes or {}).values() if box.get('parent', -1) < 0 and box['home']['w']]
            in_line = self._in_line(None, boxes)
            if around and in_line:
                across, down = as_px(size.get('width')) or 200, as_px(size.get('height')) or 60
                middle = [(min(b[k] for b in around) + max(b[k + 2] for b in around)) / 2 for k in (0, 1)]
                declarations.append(('translate', f'{px(middle[0] - across / 2 - in_line[0])} '
                                                  f'{px(middle[1] - down / 2 - in_line[1])}'))
        n = self._insert(parent, -1, markup.replace('ID', f'id="{id_}"', 1).replace('NAME', f'data-name="{safe}"', 1))
        self.add_rule(f'#{id_}', declarations)
        return n

    def _whole(self, n):
        """(start, end) of an element with the space before it, when it is on
        lines of its own."""
        element = self.elements[n]
        start, end = element.start, self._after(element)
        line = self.text.rfind('\n', 0, start)
        after = re.compile(r'[ \t]*(?=\r?\n|$)').match(self.text, end)
        if line >= 0 and not self.text[line:start].strip() and after:
            return line, after.end()
        return start, end

    def _of_ids(self, ids):
        """The rules that are only of these ids' elements."""
        found = []
        for rule in self.doc.rules:
            if rule.prelude.startswith('@') or rule.body_start < 0:
                continue
            named = [set(re.findall(r'#([\w-]+)', one)) & ids for one in split_top(rule.prelude)]
            if named and all(named):
                found.append(rule)
        return found

    def _cut(self, spans):
        text = self.text
        for start, end in sorted(spans, reverse=True):
            line = text.rfind('\n', 0, start)
            if line >= 0 and not text[line:start].strip() and re.match(r'[ \t]*(\r?\n|$)', text[end:]):
                start = line
                end += len(re.match(r'[ \t]*', text[end:]).group())
            text = text[:start] + text[end:]
        self._read(text)

    def _tracks_of(self, rules):
        """The @keyframes some rules' animations name."""
        return {name for rule in rules for d in rule.declarations if d.name in ('animation', 'animation-name')
                for name in theme_doc._animations(d.text)}

    def can_remove(self, n):
        """Not what holds the title's own text."""
        element = self.elements[n]
        return not any(e.attrs.get('data-slot') == 'main' and element.start <= e.start < max(element.end, element.tag_end)
                       for e in self.elements) or \
            sum(e.attrs.get('data-slot') == 'main' for e in self.elements) > 1 and element.attrs.get('data-slot') == 'main'

    def remove(self, n):
        """An element and what is in it, its rules, the animations only they
        used, and its slots."""
        element = self.elements[n]
        inside = [e for e in self.elements if element.start <= e.start < max(element.end, element.tag_end)]
        ids = {e.attrs['id'] for e in inside if e.attrs.get('id')}
        slots = {e.attrs['data-slot'] for e in inside if e.attrs.get('data-slot')} - {'main'}
        self._cut([self._whole(n)])
        ids -= self.ids()
        rules = self._of_ids(ids)
        tracks = self._tracks_of(rules)
        self._cut([(r.start, r.body_end + 1) for r in rules])
        left = self._tracks_of([r for r in self.doc.rules])
        self._cut([(rule.start, rule.body_end + 1) for name, rule in self.doc.keyframes().items()
                   if name in tracks and name not in left])
        for key in slots - {e.attrs.get('data-slot') for e in self.elements}:
            self.remove_item('slots', key)

    def move_to(self, n, parent, before, boxes=None):
        """`n` in `parent` (-1: the body), before `before` (-1: at the end).
        Its new number, or `n` as it is when it cannot go there."""
        element = self.elements[n]
        inside = range(element.start, max(element.end, element.tag_end))
        if before == n or parent >= 0 and self.elements[parent].start in inside:
            return n
        if boxes and boxes.get(n, {}).get('base', {}).get('position') == 'absolute' and \
                parent != self._holder_of(element):
            # By itself: in its place still, in what it goes to.
            if parent in boxes and boxes[parent]['base'].get('position') == 'static':
                self.set(parent, 'position', 'relative')
            ahead = self.elements[before] if before >= 0 else None
            self._put(n, boxes[n]['home'], boxes.get(parent), self._in_line(ahead, boxes) if parent < 0 else None)
            element = self.elements[n]
        start, end = self._whole(n)
        markup = self.text[element.start:self._after(element)]
        target, ahead = (self.elements[x].start if x >= 0 else -1 for x in (parent, before))
        self._cut([(start, end)])
        gone = end - start

        def again(at):
            at = at - gone if at > element.start else at
            return next((k for k, e in enumerate(self.elements) if e.start == at), -1)
        new = self._insert(again(target) if parent >= 0 else -1, again(ahead) if before >= 0 else -1, markup)
        if boxes and boxes.get(n, {}).get('base', {}).get('position') == 'absolute':
            self._layer_under(new)
        return new

    def _layer_under(self, n):
        """One placed by itself is drawn over those in line, whatever its
        place among them: when it is before one of them, under them all."""
        element = self.elements[n]
        siblings = element.parent.children
        later = siblings[siblings.index(element) + 1:]
        under = any(self.declared(self.number_of(e), 'position') not in ('absolute', 'fixed') for e in later
                    if e.tag not in OUTSIDE)
        if under:
            self.set(n, 'z-index', '-1')
            holder = self.number_of(self.elements[n].parent)
            if holder >= 0 and self.elements[holder].tag not in OUTSIDE:
                self.set(holder, 'isolation', 'isolate')
        elif self.declared(n, 'z-index') == '-1':
            self.set(n, 'z-index', None)

    def step(self, n, by, boxes=None):
        """`n` one place earlier (-1) or later (1) among those beside it."""
        element = self.elements[n]
        siblings = [e for e in element.parent.children if e.tag not in OUTSIDE]
        at = siblings.index(element) + by
        if not 0 <= at < len(siblings):
            return n
        holder = self.number_of(element.parent)
        holder = -1 if holder < 0 or self.elements[holder].tag in OUTSIDE else holder
        ahead = siblings[at] if by < 0 else siblings[at + 1] if at + 1 < len(siblings) else None
        return self.move_to(n, holder, self.number_of(ahead) if ahead is not None else -1, boxes)

    def duplicate(self, n):
        """A copy of `n` after it, with ids, rules, animations and slots of
        its own. Its number."""
        element = self.elements[n]
        markup = self.text[element.start:self._after(element)]
        inside = [e for e in self.elements if element.start <= e.start < max(element.end, element.tag_end)]
        ids = {}
        for e in inside:
            if e.attrs.get('id'):
                new = self.free_id(e.attrs['id'])
                while new in ids.values():
                    new += '-2'
                ids[e.attrs['id']] = new
        slots, taken = {}, {s.get('key') for s in self.manifest().get('slots') or []}
        for e in inside:
            key = e.attrs.get('data-slot')
            if key and key not in slots:
                slots[key] = self._free_key(key, taken)
                taken.add(slots[key])
        for name, table in (('id', ids), ('data-slot', slots)):
            for old, new in table.items():
                markup = re.sub(rf'''(\s{name}\s*=\s*)(["']?){re.escape(old)}\2(?=[\s/>])''', rf'\g<1>"{new}"', markup)
        markup = _pointed(markup, ids)
        rules = self._of_ids(set(ids))
        tracks = {}
        for track in self._tracks_of(rules):
            owner = next((i for i in sorted(ids, key=len, reverse=True) if track.startswith(i + '-')), None)
            if owner and track in self.doc.keyframes():
                tracks[track] = ids[owner] + track[len(owner):]
        keyframes = [self.text[r.start:r.body_end + 1].replace(name, tracks[name], 1)
                     for name, r in self.doc.keyframes().items() if name in tracks]
        copies = []
        for rule in rules:
            text = re.sub(r'#([\w-]+)', lambda m: '#' + ids.get(m.group(1), m.group(1)), self.text[rule.start:rule.body_start]) \
                + _pointed(self.text[rule.body_start:rule.body_end + 1], ids)
            for old, new in tracks.items():
                text = re.sub(rf'(?<![\w-]){re.escape(old)}(?![\w-])', new, text)
            copies.append(text)
        sources = {s.get('key'): s for s in self.manifest().get('slots') or []}
        siblings = element.parent.children
        after = siblings[siblings.index(element) + 1:]
        holder = self.number_of(element.parent)
        made = self._insert(-1 if holder < 0 or self.elements[holder].tag in OUTSIDE else holder,
                            self.number_of(after[0]) if after else -1, markup)
        start = self.elements[made].start
        if copies or keyframes:
            last = max((r.body_end + 1 for r in self.doc.rules if not r.prelude.startswith('@') and r.body_end > 0),
                       default=self.doc.styles[0][0])
            new = ''.join(f'\n  {text}' for text in copies + keyframes)
            self._replace(last, last, new)
            start += len(new) if last <= start else 0
        for old, new in slots.items():
            source = {k: v for k, v in sources.get(old, {'type': 'text'}).items() if k != 'key'}
            before = len(self.text)
            self.add_item('slots', {'key': new, **source})
            start += len(self.text) - before if self.doc.manifest()[0] < start else 0
        return next(k for k, e in enumerate(self.elements) if e.start == start)

    def group(self, numbers, boxes, name):
        """`numbers`, of the same parent, in a group where the first of them
        is. Its number, or -1 when they are not."""
        elements = [self.elements[n] for n in sorted(numbers)]
        parent = elements[0].parent if elements else None
        if parent is None or any(e.parent is not parent for e in elements):
            return -1
        holder = self.number_of(parent)
        holder = -1 if holder < 0 or self.elements[holder].tag in OUTSIDE else holder
        kept = sorted(numbers)
        free = all(boxes.get(n, {}).get('base', {}).get('position') == 'absolute' for n in kept)
        declarations, moves = [], []
        if free:
            boxed = {n: self._in_parent(n, boxes, (1920, 1080)) for n in kept}
            left, top = min(b[0] for b in boxed.values()), min(b[1] for b in boxed.values())
            right = max(b[0] + boxes[n]['home']['w'] for n, b in boxed.items())
            bottom = max(b[1] + boxes[n]['home']['h'] for n, b in boxed.items())
            start = self._in_line(elements[0], boxes) if holder < 0 else None
            place = [('translate', f'{px(left - start[0])} {px(top - start[1])}')] if start else \
                [('left', px(left)), ('top', px(top))]
            declarations = [('position', 'absolute'), *place, ('width', px(right - left)), ('height', px(bottom - top))]
            moves = [(n, boxed[n][0] - left, boxed[n][1] - top) for n in kept]
        elif holder in boxes and 'flex' in boxes[holder]['base'].get('display', ''):
            base = boxes[holder]['base']
            declarations = [('display', 'flex')] + [(k, base[k]) for k in ('flex-direction', 'align-items', 'gap')
                                                    if base.get(k) not in (None, 'normal', '')]
        for n, x, y in moves:
            for side in ('right', 'bottom', 'translate', 'margin-left', 'margin-right', 'margin-top', 'margin-bottom'):
                self.set(n, side, None)
            self.set(n, 'left', px(x))
            self.set(n, 'top', px(y))
        ids = [self.ensure_id(n) for n in kept]
        id_ = self.free_id(name)
        safe = name.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')
        made = self._insert(holder, kept[0], f'<div id="{id_}" data-name="{safe}"></div>')
        for one in ids:
            child = next(k for k, e in enumerate(self.elements) if e.attrs.get('id') == one)
            made = next(k for k, e in enumerate(self.elements) if e.attrs.get('id') == id_)
            self.move_to(child, made, -1)
        if declarations:
            self.add_rule(f'#{id_}', declarations)
        return next(k for k, e in enumerate(self.elements) if e.attrs.get('id') == id_)

    def ungroup(self, n, boxes):
        """What is in a group out of it, where it is; the group, and how it
        looked, gone. The numbers of what was in it."""
        element = self.elements[n]
        kids = [e for e in element.children if e.tag not in OUTSIDE]
        numbers = [self.number_of(e) for e in kids]
        holder = self._holder_of(element)
        start = self._in_line(element, boxes) if holder < 0 else None
        for k in numbers:
            if boxes.get(k, {}).get('base', {}).get('position') == 'absolute':
                self._put(k, boxes[k]['home'], boxes.get(holder), start)
        ids = [self.ensure_id(k) for k in numbers]
        own = self.ensure_id(n)

        def find(id_):
            return next(k for k, e in enumerate(self.elements) if e.attrs.get('id') == id_)
        for one in ids:
            group = self.elements[find(own)]
            holder = self.number_of(group.parent)
            self.move_to(find(one), -1 if holder < 0 or self.elements[holder].tag in OUTSIDE else holder, find(own))
        self.remove(find(own))
        return [find(one) for one in ids]

    # --- texts -------------------------------------------------------------
    def words(self, n):
        """An element's text, a line a line of it."""
        import html
        element = self.elements[n]
        inner = self.text[element.tag_end:element.end]
        inner = re.sub(r'\s+', ' ', inner)
        inner = re.sub(r'\s*<br\s*/?>\s*', '\n', inner)
        return html.unescape(re.sub(r'<[^>]*>', '', inner)).strip()

    def set_words(self, n, text):
        import html
        element = self.elements[n]
        self._replace(element.tag_end, element.end, '<br>'.join(html.escape(line, quote=False) for line in text.split('\n')))

    # --- the manifest's lists ------------------------------------------------
    def _items(self, name):
        """(the list's start, [(item, start, end)]) of a list of the
        manifest; (None, []) when it has none."""
        place = self.doc.manifest()
        members = theme_doc._members(self.text, place[0])
        start = next((s for key, s, _e in members if key == name), None)
        if start is None or self.text[start] != '[':
            return None, []
        decoder, space, found = json.JSONDecoder(), re.compile(r'\s*'), []
        i = space.match(self.text, start + 1).end()
        while self.text[i] != ']':
            item, end = decoder.raw_decode(self.text, i)
            found.append((item, i, end))
            i = space.match(self.text, end).end()
            if self.text[i] == ',':
                i = space.match(self.text, i + 1).end()
        return start, found

    @staticmethod
    def _json(value):
        return json.dumps(value, ensure_ascii=False).replace('<', '\\u003c')

    def add_item(self, name, item):
        """One more in the manifest's `slots` or `fields`."""
        start, items = self._items(name)
        if start is None:
            self._read(theme_doc.set_manifest(self.text, name, []))
            start, items = self._items(name)
        if items:
            end = items[-1][2]
            indent = self._line_of(items[-1][1])
            self._replace(end, end, ',' + ('\n' + (indent if indent is not None else '    ')) + self._json(item))
        else:
            end = self.text.index(']', start)
            self._replace(start + 1, end, f'\n    {self._json(item)}\n  ')

    def remove_item(self, name, key):
        _start, items = self._items(name)
        at = next((k for k, (item, _s, _e) in enumerate(items) if isinstance(item, dict) and item.get('key') == key), None)
        if at is None:
            return
        if len(items) == 1:
            self._replace(items[0][1], items[0][2], '')
        elif at + 1 < len(items):
            self._replace(items[at][1], items[at + 1][1], '')
        else:
            self._replace(items[at - 1][2], items[at][2], '')

    def set_item(self, name, key, member, value):
        """A value of the slot or field `key`; None takes it out."""
        _start, items = self._items(name)
        found = next(((s, e) for item, s, e in items if isinstance(item, dict) and item.get('key') == key), None)
        if found is None:
            return
        members = theme_doc._members(self.text, found[0])
        at = next((k for k, (known, _s, _e) in enumerate(members) if known == member), None)
        if value is None:
            if at is not None:
                item = dict(json.loads(self.text[found[0]:found[1]]))
                item.pop(member)
                self._replace(*found, self._json(item))
        elif at is not None:
            self._replace(members[at][1], members[at][2], self._json(value))
        else:
            end = members[-1][2]
            self._replace(end, end, f', {self._json(member)}: {self._json(value)}')

    @staticmethod
    def _free_key(wanted, taken):
        base = _KEY.sub('_', wanted.lower()).strip('_') or 'text'
        base = base if base[0].isalpha() else 'text_' + base
        found, more = base, 2
        while found in taken or found == 'main':
            found, more = f'{base}_{more}', more + 1
        return found

    # --- slots ---------------------------------------------------------------
    def make_slot(self, n, label):
        """A text or picture people fill in: a slot of the manifest's."""
        layer = self.layer(n)
        kind = 'image' if layer.kind in (IMAGE, SHAPE) else 'text'
        slots = {s.get('key') for s in self.manifest().get('slots') or []}
        key = self._free_key(label, slots)
        item = {'key': key, 'type': kind, 'label': label}
        if kind == 'text' and self.words(n):
            item['default'] = self.words(n)
        id_ = self.ensure_id(n)
        self.set_attribute(n, 'data-slot', key)
        self.add_rule(f'#{id_}[data-empty]', [('display', 'none')])
        self.add_item('slots', item)
        return key

    def drop_slot(self, n):
        """The text or picture as the file has it again, the same in every title."""
        element = self.elements[n]
        key = element.attrs.get('data-slot')
        slot = next((s for s in self.manifest().get('slots') or [] if s.get('key') == key), {})
        if isinstance(slot.get('default'), str) and slot['default']:
            self.set_words(n, slot['default'])
        self.set_attribute(n, 'data-slot', None)
        id_ = self.elements[n].attrs.get('id')
        self._cut([(r.start, r.body_end + 1) for r in self.doc.rules if id_ and r.prelude == f'#{id_}[data-empty]'])
        if not any(e.attrs.get('data-slot') == key for e in self.elements):
            self.remove_item('slots', key)

    # --- settings --------------------------------------------------------------
    def fields(self):
        return [f for f in self.manifest().get('fields') or [] if isinstance(f, dict) and f.get('key')]

    def _root(self):
        return next((r for r in self.doc.rules if r.prelude == ':root'), None)

    @staticmethod
    def css_of(field_, value):
        """A setting's value as its CSS variable has it."""
        if field_['type'] == 'color':
            return css_color(value)
        if field_['type'] in ('font', 'text'):
            return css_string(value)
        if field_['type'] == 'bool':
            return '1' if value else '0'
        return f'{value:g}{field_.get("unit", "")}' if isinstance(value, (int, float)) else str(value)

    def bind(self, n, name, label, value):
        """Property `name` made a setting people can change, `value` (as the
        field's type has it) until they do. Its key."""
        kind, more = BINDABLE[name]
        key = self._free_key(label, {f['key'] for f in self.fields()})
        item = {'key': key, 'type': kind, 'label': label, 'default': value, **more}
        variable = '--' + key.replace('_', '-')
        self.set(n, name, f'var({variable})')
        root = self._root()
        if root is not None:
            self._add(root, variable, self.css_of(item, value))
        elif self.doc.styles:
            at = self.doc.styles[0][0]
            self._replace(at, at, f'\n  :root {{ {variable}: {self.css_of(item, value)}; }}')
        self.add_item('fields', item)
        return key

    def set_default(self, key, value):
        """What a setting is until people change it."""
        field_ = next((f for f in self.fields() if f['key'] == key), None)
        if field_ is None:
            return
        self.set_item('fields', key, 'default', value)
        root, variable = self._root(), '--' + key.replace('_', '-')
        found = [d for d in root.declarations if d.name == variable] if root else []
        if found:
            self._replace(found[-1].value_start, found[-1].value_end, self.css_of(field_, value))

    def can_remove_field(self, key):
        """Not one the theme's rules, or its other settings, are chosen by."""
        manifest = self.manifest()
        return key != 'placement' and not re.search(rf'data-{re.escape(key.replace("_", "-"))}(?![\w-])', self.text) and \
            not any(isinstance(x, dict) and x.get('visible_if') == key
                    for x in (manifest.get('fields') or []) + (manifest.get('slots') or []))

    def remove_field(self, key):
        """A setting gone: what took its value has the value it had."""
        field_ = next((f for f in self.fields() if f['key'] == key), None)
        if field_ is None or not self.can_remove_field(key):
            return False
        variable, value = '--' + key.replace('_', '-'), self.css_of(field_, field_['default'])
        root = self._root()
        for declaration in reversed(root.declarations if root else []):
            if declaration.name == variable:
                self._drop(declaration)
        # The variable alone, in the CSS and in the style attributes.
        self._read(re.sub(rf'var\(\s*{re.escape(variable)}\s*(?:,[^()]*)?\)', lambda _m: value, self.text))
        self.remove_item('fields', key)
        return True


def angle(box, point):
    """The direction from a box's middle to a point, in degrees."""
    return math.degrees(math.atan2(point[1] - box['c'][1], point[0] - box['c'][0]))
