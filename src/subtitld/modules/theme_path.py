"""An SVG path as points one can hold, for the title editor's pen: the shapes
it draws, masks (theme_effects) and the ways layers move along.

`parse` reads what a `d` attribute or a CSS path() has, whatever commands it is
written with; `text` writes it with M, L, C and Z. A path of several pieces,
which the pen does not draw, is not read (None): it stays as it is written.

A `Node` is a point of the path and the two handles that bend the line before
and after it, None where the line goes straight to it.
"""

import math
import re
from dataclasses import dataclass, replace

_TOKEN = re.compile(r'([MmLlHhVvCcSsQqTtAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|([\s,]+)|(.)', re.S)
_TAKES = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'C': 6, 'S': 4, 'Q': 4, 'T': 2, 'A': 7, 'Z': 0}
_ROUND = 0.5522847498              # of the radius: a quarter of a circle as one curve


@dataclass(frozen=True)
class Node:
    at: tuple
    before: tuple = None            # the handle of the line that comes to it
    after: tuple = None             # and of the one that goes on

    @property
    def smooth(self):
        """Whether the line goes through it without a corner."""
        if self.before is None or self.after is None:
            return False
        a, b = _minus(self.at, self.before), _minus(self.after, self.at)
        long = math.hypot(*a) * math.hypot(*b)
        return long > 0 and (a[0] * b[0] + a[1] * b[1]) / long > 0.999


@dataclass(frozen=True)
class Path:
    nodes: tuple = ()
    closed: bool = False


def _minus(a, b):
    return a[0] - b[0], a[1] - b[1]


def _between(a, b, share):
    return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share


# --- text ----------------------------------------------------------------

def parse(d):
    """The Path a `d` has; None for none, for several pieces and for what is
    not a path."""
    commands = []
    for letter, value, _space, other in _TOKEN.findall(d or ''):
        if other or value and not commands:
            return None
        if letter:
            commands.append((letter, []))
        elif value:
            commands[-1][1].append(float(value))
    if not commands or commands[0][0] not in 'Mm':
        return None
    nodes, closed, now, last = [], False, (0.0, 0.0), None

    def curve(a, b, to):
        nodes[-1] = replace(nodes[-1], after=a)
        nodes.append(Node(to, before=b))
    for place, (letter, numbers) in enumerate(commands):
        kind, takes = letter.upper(), _TAKES[letter.upper()]
        if closed or place and kind == 'M':
            return None
        if kind == 'Z':
            if numbers:
                return None
            closed = True
            continue
        if not numbers or len(numbers) % takes:
            return None
        for i in range(0, len(numbers), takes):
            part, (x, y) = numbers[i:i + takes], now if letter.islower() else (0.0, 0.0)
            if kind == 'H':
                to = (part[0] + x, now[1])
            elif kind == 'V':
                to = (now[0], part[0] + y)
            else:
                to = (part[-2] + x, part[-1] + y)
            if kind == 'M' and not i:
                nodes.append(Node(to))
            elif kind in 'MLHV':
                nodes.append(Node(to))
            elif kind in 'CS':
                first = (part[0] + x, part[1] + y) if kind == 'C' else _mirror(now, last, 'CS')
                second = (part[-4] + x, part[-3] + y)
                curve(first, second, to)
                last = ('C', second)
            elif kind in 'QT':
                bend = (part[0] + x, part[1] + y) if kind == 'Q' else _mirror(now, last, 'QT')
                curve(_between(now, bend, 2 / 3), _between(to, bend, 2 / 3), to)
                last = ('Q', bend)
            else:
                for a, b, end in _arc(now, part, to):
                    if a is None:
                        nodes.append(Node(end))
                    else:
                        curve(a, b, end)
            if kind not in 'CSQT':
                last = None
            now = to
    if closed and len(nodes) > 1 and math.dist(nodes[0].at, nodes[-1].at) < 0.01:
        # It came back to its start by itself: one point, not two.
        nodes[0] = replace(nodes[0], before=nodes[-1].before)
        nodes.pop()
    return Path(tuple(nodes), closed)


def _mirror(now, last, of):
    if last is None or last[0] not in of:
        return now
    return 2 * now[0] - last[1][0], 2 * now[1] - last[1][1]


def _arc(start, part, end):
    """[(handle, handle, end)] of an elliptical arc (SVG 1.1, F.6.5)."""
    rx, ry, turned, large, sweep = abs(part[0]), abs(part[1]), math.radians(part[2]), part[3] != 0, part[4] != 0
    if not rx or not ry or start == end:
        return [(None, None, end)]
    cos, sin = math.cos(turned), math.sin(turned)
    dx, dy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    x, y = cos * dx + sin * dy, -sin * dx + cos * dy
    over = (x / rx) ** 2 + (y / ry) ** 2
    if over > 1:
        rx, ry = rx * math.sqrt(over), ry * math.sqrt(over)
    under = (rx * y) ** 2 + (ry * x) ** 2
    by = math.sqrt(max(0.0, ((rx * ry) ** 2 - under) / under)) * (1 if large != sweep else -1)
    cx, cy = by * rx * y / ry, -by * ry * x / rx
    middle = cos * cx - sin * cy + (start[0] + end[0]) / 2, sin * cx + cos * cy + (start[1] + end[1]) / 2
    first = math.atan2((y - cy) / ry, (x - cx) / rx)
    whole = math.atan2((-y - cy) / ry, (-x - cx) / rx) - first
    if sweep and whole < 0:
        whole += 2 * math.pi
    elif not sweep and whole > 0:
        whole -= 2 * math.pi
    pieces = max(1, math.ceil(abs(whole) / (math.pi / 2) - 1e-6))
    step = whole / pieces
    bend = 4 / 3 * math.tan(step / 4)

    def spot(px, py):
        return middle[0] + cos * rx * px - sin * ry * py, middle[1] + sin * rx * px + cos * ry * py
    out = []
    for i in range(pieces):
        a, b = first + i * step, first + (i + 1) * step
        out.append((spot(math.cos(a) - bend * math.sin(a), math.sin(a) + bend * math.cos(a)),
                    spot(math.cos(b) + bend * math.sin(b), math.sin(b) - bend * math.cos(b)),
                    end if i == pieces - 1 else spot(math.cos(b), math.sin(b))))
    return out


def _say(point):
    return ' '.join(f'{round(value, 1) + 0:g}' if abs(value) < 100000 else f'{value:.0f}' for value in point)


def lines(path):
    """[(a node, the one the line goes on to)], the closing one last."""
    nodes = path.nodes
    return list(zip(nodes, nodes[1:])) + ([(nodes[-1], nodes[0])] if path.closed and len(nodes) > 1 else [])


def text(path):
    if not path.nodes:
        return ''
    out = [f'M {_say(path.nodes[0].at)}']
    pairs = lines(path)
    for place, (one, other) in enumerate(pairs):
        if one.after is None and other.before is None:
            if not (path.closed and place == len(pairs) - 1):       # Z draws it
                out.append(f'L {_say(other.at)}')
        else:
            out.append(f'C {_say(one.after or one.at)} {_say(other.before or other.at)} {_say(other.at)}')
    return ' '.join(out + (['Z'] if path.closed else []))


def css(path):
    return f'path("{text(path)}")'


def of_css(value):
    """The Path of a CSS path("…"); None for any other value."""
    found = re.fullmatch(r'''path\(\s*(?:(?:nonzero|evenodd)\s*,\s*)?(["'])(.*?)\1\s*\)''', (value or '').strip(), re.S)
    return parse(found.group(2)) if found else None


# --- where it goes -------------------------------------------------------

def changed(path, does):
    """The path with every point and handle put where `does` says."""
    return replace(path, nodes=tuple(Node(*(does(p) if p is not None else None for p in (n.at, n.before, n.after)))
                                     for n in path.nodes))


def moved(path, x, y):
    return changed(path, lambda p: (p[0] + x, p[1] + y))


def scaled(path, x, y):
    return changed(path, lambda p: (p[0] * x, p[1] * y))


def _point(line, share):
    one, other = line
    if one.after is None and other.before is None:
        return _between(one.at, other.at, share)
    a, b, c, d = one.at, one.after or one.at, other.before or other.at, other.at
    rest = 1 - share
    return tuple(rest ** 3 * a[k] + 3 * rest * rest * share * b[k] + 3 * rest * share * share * c[k] + share ** 3 * d[k]
                 for k in (0, 1))


def bounds(path):
    """(left, top, right, bottom) of what it draws, its line's width aside."""
    if not path.nodes:
        return 0.0, 0.0, 0.0, 0.0
    points = [node.at for node in path.nodes]
    for line in lines(path):
        one, other = line
        if one.after is None and other.before is None:
            continue
        a, b, c, d = one.at, one.after or one.at, other.before or other.at, other.at
        for k in (0, 1):
            # Where the curve turns back in x or y.
            p, q, r = -a[k] + 3 * b[k] - 3 * c[k] + d[k], 2 * (a[k] - 2 * b[k] + c[k]), b[k] - a[k]
            if abs(p) < 1e-9:
                found = [-r / q] if abs(q) > 1e-9 else []
            else:
                under = q * q - 4 * p * r
                found = [(-q + sign * math.sqrt(under)) / (2 * p) for sign in (1, -1)] if under >= 0 else []
            points += [_point(line, share) for share in found if 0 < share < 1]
    across, down = [p[0] for p in points], [p[1] for p in points]
    return min(across), min(down), max(across), max(down)


def nearest(path, point):
    """(how far, which line, the share of it) of the place of the path
    nearest to a point; None for a path with no line."""
    best = None
    for place, line in enumerate(lines(path)):
        found = min((math.dist(_point(line, i / 40), point), i / 40) for i in range(41))
        low, high = max(0.0, found[1] - 1 / 40), min(1.0, found[1] + 1 / 40)
        for _again in range(20):
            a, b = low + (high - low) / 3, high - (high - low) / 3
            if math.dist(_point(line, a), point) < math.dist(_point(line, b), point):
                high = b
            else:
                low = a
        share = (low + high) / 2
        far = math.dist(_point(line, share), point)
        if best is None or far < best[0]:
            best = (far, place, share)
    return best


# --- its points ----------------------------------------------------------

def with_point(path, place, share):
    """(the path with a point more on line `place`, which draws the same,
    the point's place)."""
    nodes = list(path.nodes)
    one, other = lines(path)[place]
    after = (place + 1) % len(nodes)
    if one.after is None and other.before is None:
        nodes.insert(place + 1, Node(_between(one.at, other.at, share)))
        return replace(path, nodes=tuple(nodes)), place + 1
    a, b, c, d = one.at, one.after or one.at, other.before or other.at, other.at
    ab, bc, cd = _between(a, b, share), _between(b, c, share), _between(c, d, share)
    first, second = _between(ab, bc, share), _between(bc, cd, share)
    nodes[place] = replace(nodes[place], after=ab)
    nodes[after] = replace(nodes[after], before=cd)
    nodes.insert(place + 1, Node(_between(first, second, share), first, second))
    return replace(path, nodes=tuple(nodes)), place + 1


def without_point(path, index):
    """The path without one of its points; with two left, as it is."""
    if len(path.nodes) <= 2:
        return path
    return replace(path, nodes=path.nodes[:index] + path.nodes[index + 1:])


def with_node(path, index, node):
    return replace(path, nodes=(*path.nodes[:index], node, *path.nodes[index + 1:]))


def point_moved(path, index, to):
    """A point put somewhere else, its handles with it."""
    node = path.nodes[index]
    x, y = _minus(to, node.at)
    return with_node(path, index, Node(*((p[0] + x, p[1] + y) if p is not None else None
                                         for p in (node.at, node.before, node.after))))


def handle_moved(path, index, side, to, alone=False):
    """A handle ('before' or 'after') put somewhere else; the one across goes
    on in line with it when the point is smooth, unless `alone`."""
    node = path.nodes[index]
    across = 'after' if side == 'before' else 'before'
    other = getattr(node, across)
    changes = {side: to}
    if other is not None and node.smooth and not alone:
        long, reach = math.dist(node.at, to), math.dist(node.at, other)
        if long > 1e-6:
            changes[across] = tuple(node.at[k] - (to[k] - node.at[k]) / long * reach for k in (0, 1))
    return with_node(path, index, replace(node, **changes))


def turned(path, index):
    """A corner made smooth, a smooth point (or one with a handle) a corner."""
    node, count = path.nodes[index], len(path.nodes)
    if node.before is not None or node.after is not None:
        return with_node(path, index, Node(node.at))
    has = [path.closed or index > 0, path.closed or index < count - 1]
    before, after = path.nodes[index - 1].at, path.nodes[(index + 1) % count].at
    if not has[0]:
        before = node.at
    if not has[1]:
        after = node.at
    way = _minus(after, before)
    long = math.hypot(*way) or 1.0
    way = way[0] / long, way[1] / long
    back, on = math.dist(node.at, before) / 3, math.dist(node.at, after) / 3
    return with_node(path, index, Node(node.at,
                                       (node.at[0] - way[0] * back, node.at[1] - way[1] * back) if has[0] else None,
                                       (node.at[0] + way[0] * on, node.at[1] + way[1] * on) if has[1] else None))


# --- ready-made ----------------------------------------------------------

def ellipse(width, height, inset=0.0):
    x, y = width / 2, height / 2
    rx, ry = max(0.1, x - inset), max(0.1, y - inset)
    kx, ky = rx * _ROUND, ry * _ROUND
    return Path((Node((x, y - ry), (x - kx, y - ry), (x + kx, y - ry)), Node((x + rx, y), (x + rx, y - ky), (x + rx, y + ky)),
                 Node((x, y + ry), (x + kx, y + ry), (x - kx, y + ry)), Node((x - rx, y), (x - rx, y + ky), (x - rx, y - ky))), True)


def polygon(points):
    return Path(tuple(Node(tuple(point)) for point in points), True)


def star(width, height, points=5, inner=0.45, inset=0.0):
    """A star that fills a box; `inner` 1: a polygon."""
    found = []
    for i in range(points * (2 if inner < 1 else 1)):
        angle = math.pi * i / points * (1 if inner < 1 else 2)
        far = inner if inner < 1 and i % 2 else 1.0
        found.append((math.sin(angle) * far, -math.cos(angle) * far))
    left, right = min(p[0] for p in found), max(p[0] for p in found)
    top, bottom = min(p[1] for p in found), max(p[1] for p in found)
    return polygon([(inset + (p[0] - left) / (right - left) * (width - 2 * inset),
                     inset + (p[1] - top) / (bottom - top) * (height - 2 * inset)) for p in found])


def start_angle(path):
    """The degrees, clockwise from the right, a path sets off at."""
    if len(path.nodes) < 2:
        return 0.0
    first, second = path.nodes[:2]
    for to in (first.after, second.before, second.at):
        if to is not None and math.dist(first.at, to) > 1e-3:
            return math.degrees(math.atan2(to[1] - first.at[1], to[0] - first.at[0]))
    return 0.0
