"""A title of a video made again as a design (SCREEN_TEXT_TITLES_PLAN.md):
its look measured in the video's own frames, written as a title theme, drawn
by Subtitld and put right against the frame.

The work is done by helper processes (`--title-look-worker`), a few at once,
so the window it is asked from stays free: `Copier` gives them titles, found
by modules.screen_titles, and gets a look of each back. `design()` writes a
look as a theme, `shared()` finds or makes the theme of one for the open
project: titles that look the same share it, with words of their own.

Of a title are measured, over the frames it stands still in: its letters
apart from the picture (what is of one colour and looks like the words it
says), their colour or gradient, an outline around them, and, from a frame
with it and one without, their shadow and a box behind them. The font is the
closest this computer has (modules.font_match).

A box is only believed when it shows: it has to end, on every side that is
not the edge of the picture, where the picture goes on as it was. The trial
took dark and even pictures for boxes, whenever the shot changed with the
title.

A look, lengths in pixels of a picture 1080 tall, as designs count them:

    {'lines': [{'text', 'family', 'weight', 'italic', 'size', 'spacing',
                'x', 'y', 'color', 'color2' or None, 'ink': [x0, y0, x1, y1]}],
     'align': 'left' | 'center' | 'right', 'anchor': x,
     'outline': [width, color] or None,
     'shadow': [dx, dy, blur, color, opacity] or None,
     'box': {'x', 'y', 'w', 'h', 'color', 'opacity'} or None,
     'bar': {'x', 'y', 'w', 'h', 'color'} or None,
     'place': a placement of title_themes, 'match': 0..1}

The biggest line is the first: the title's own text, the others its slots.
"""

import html
import json
import logging
import os
import sys
import tempfile
import time

import cv2
import numpy as np
from PySide6.QtCore import QEventLoop, QObject, QProcess, QTimer, Signal
from PySide6.QtGui import QImage

log = logging.getLogger(__name__)

WORKER_FLAG = '--title-look-worker'
H = 1080
LINES = ('#ff0000', '#00ff00', '#0000ff')
UNPROVEN = 0.85                  # the most a copy counts when no picture without the title shows whether it has a box
LONGEST = 150.0                 # seconds a title may take before its helper is given up


# --- a look as a design ------------------------------------------------------

def rgb(color):
    return tuple(int(color[at:at + 2], 16) for at in (1, 3, 5))


def hexa(color):
    return '#%02x%02x%02x' % tuple(int(max(0, min(255, round(float(value))))) for value in color)


def _rgba(color, opacity):
    return f'rgba({",".join(map(str, rgb(color)))},{opacity:.3g})'


def design(look, theme_id='local.copied', name='', letters_only=False):
    """`look` as a title theme that places itself. Its colours are settings.
    `letters_only`: its letters alone, to be measured, each line in a color
    of LINES: lines close together are still told apart."""
    rules, body, fields, roots, slots = [], [], [], [], []
    width = look.get('width', 1920)

    def setting(key, label, color):
        fields.append({'key': key, 'type': 'color', 'label': label, 'default': '#ff' + color[1:]})
        roots.append(f'--{key.replace("_", "-")}: {color};')
        return f'var(--{key.replace("_", "-")})'

    box, bar = look.get('box'), look.get('bar')
    if box and not letters_only:
        fill = setting('box_color', 'Box color', box['color'])
        rules.append(f"#box {{ left: {box['x']:.1f}px; top: {box['y']:.1f}px; width: {box['w']:.1f}px; height: {box['h']:.1f}px; "
                     f"background: {fill}; opacity: {box['opacity']:.2f}; }}")
        body.append('<div id="box" data-name="Box"></div>')
    if bar and not letters_only:
        fill = setting('bar_color', 'Bar color', bar['color'])
        rules.append(f"#bar {{ left: {bar['x']:.1f}px; top: {bar['y']:.1f}px; width: {bar['w']:.1f}px; height: {bar['h']:.1f}px; "
                     f"background: {fill}; }}")
        body.append('<div id="bar" data-name="Bar"></div>')
    outline = look.get('outline')
    line_color = setting('outline_color', 'Outline color', outline[1]) if outline and not letters_only else None
    for number, line in enumerate(look['lines'], 1):
        key = 'main' if number == 1 else f'text{number}'
        slots.append({'key': key, 'type': 'text', 'label': f'Text {number}', **({} if number == 1 else {'default': line['text']})})
        # A line keeps its edge, or its middle, when its words change: a
        # translation is seldom as long.
        if look['align'] == 'left':
            place = f"left: {line['x']:.2f}px;"
        else:
            left = line['x'] - (width if look['align'] == 'right' else width / 2)
            place = f"left: {left:.2f}px; width: {width}px; text-align: {look['align']};"
        rule = (f"{place} top: {line['y']:.2f}px; font-family: \"{line['family']}\"; font-weight: {line['weight']}; "
                f"font-style: {'italic' if line['italic'] else 'normal'}; font-size: {line['size']:.2f}px; "
                f"letter-spacing: {line['spacing']:.2f}px;")
        if letters_only:
            rule += f' color: {LINES[(number - 1) % 3]};'
        else:
            color = setting(f'color_{number}', f'Text {number} color', line['color'])
            if line.get('color2'):
                second = setting(f'color_{number}_end', f'Text {number} color, bottom', line['color2'])
                rule += (f' background: linear-gradient({color}, {second}); -webkit-background-clip: text; background-clip: text; '
                         f'color: {color}; -webkit-text-fill-color: transparent;')
            else:
                rule += f' color: {color};'
            if line_color:
                rule += (f' -webkit-text-stroke-width: {outline[0] * 2:.1f}px; -webkit-text-stroke-color: {line_color}; '
                         'paint-order: stroke fill;')
            if look.get('shadow'):
                dx, dy, blur, tone, opacity = look['shadow']
                rule += f' text-shadow: {dx:.1f}px {dy:.1f}px {blur:.1f}px {_rgba(tone, opacity)};'
        rules.append(f'#text{number} {{ {rule} }}')
        body.append(f'<p id="text{number}" data-name="Text {number}" data-slot="{key}">{html.escape(line["text"])}</p>')
    name = name or look['lines'][0]['text'][:60] or 'Copied title'
    manifest = {'format': 1, 'id': theme_id, 'kind': 'title', 'name': name, 'version': '1', 'author': '', 'licence': 'CC0-1.0',
                'description': 'A title copied from the picture of a video.', 'slots': slots, 'fields': fields,
                'ignores_position': True, 'fallback': {'placement': look.get('place', 'center')}}
    # '</' would end the script the manifest is in.
    held = json.dumps(manifest, indent=1, ensure_ascii=False).replace('</', '<\\/')
    lines = '\n'.join(f'  {rule}' for rule in rules)
    return (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>{html.escape(name)}</title>\n'
            f'<script type="application/json" id="subtitld-theme">\n{held}\n</script>\n<style>\n'
            f'  :root {{ {" ".join(roots)} }}\n  body {{ margin: 0; }}\n  #stage {{ position: absolute; inset: 0; }}\n'
            f'  #stage > * {{ position: absolute; margin: 0; white-space: pre; line-height: 1; }}\n{lines}\n</style>\n</head>\n<body>\n'
            f'<div id="stage" data-name="Stage">\n' + '\n'.join(body) + '\n</div>\n</body>\n</html>\n')


def slots_of(look):
    """What a title of this look says in its other texts."""
    return {f'text{number}': line['text'] for number, line in enumerate(look['lines'][1:], 2)}


def _near(a, b, much):
    return a == b if a is None or b is None else abs(a - b) <= much


def _color_near(a, b):
    return a == b if a is None or b is None else max(abs(x - y) for x, y in zip(rgb(a), rgb(b))) <= 14


def same_look(a, b):
    """Whether two looks can be one design with other words."""
    if len(a['lines']) != len(b['lines']) or a['align'] != b['align'] or a.get('box') or b.get('box') or a.get('bar') or b.get('bar'):
        # A box is as wide as its own words.
        return False
    for one, two in zip(a['lines'], b['lines']):
        if (one['family'], one['weight'], one['italic']) != (two['family'], two['weight'], two['italic']) \
                or not _near(one['size'] / two['size'], 1, 0.04) or not _near(one['x'], two['x'], 4) or not _near(one['y'], two['y'], 4) \
                or not _near(one['spacing'], two['spacing'], 1.5) or not _color_near(one['color'], two['color']) \
                or not _color_near(one['color2'], two['color2']):
            return False
    if bool(a['outline']) != bool(b['outline']) or bool(a['shadow']) != bool(b['shadow']):
        return False
    return not a['outline'] or (_near(a['outline'][0], b['outline'][0], 1) and _color_near(a['outline'][1], b['outline'][1]))


def shared(look, designs):
    """(theme id, slots) for a title of this look: one of `designs` ({theme
    id: look}, those made so far) that looks the same, or a new one, which
    the open project carries from now on."""
    from subtitld.modules import themes
    theme_id = next((known for known, other in designs.items() if same_look(look, other)), None)
    if theme_id is None:
        theme_id = themes.add_local(design(look)).id
        designs[theme_id] = look
    return theme_id, slots_of(look)


# --- measuring ---------------------------------------------------------------

def lab(picture):
    picture = np.asarray(picture, np.float32)
    return cv2.cvtColor(picture.reshape(-1, 1, 3) / 255, cv2.COLOR_RGB2LAB).reshape(picture.shape)


def apart(a, b):
    """How far apart two colours look."""
    return float(np.linalg.norm(lab(np.float32([a]))[0] - lab(np.float32([b]))[0]))


def ink(alpha, at=0.35):
    """[x0, y0, x1, y1] of what is more than `at` there, or None."""
    ys, xs = np.nonzero(alpha > at)
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None


def _grown(mask, by):
    return cv2.dilate(mask.astype(np.uint8), np.ones((by, by), np.uint8)) > 0


def _core(mask, least=40):
    """The middle of the letters, away from their edges."""
    core = cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    return core if core.sum() >= least else mask


class Film:
    """Frames of a video, RGB, 1080 tall, by number."""

    def __init__(self, path):
        self.video = cv2.VideoCapture(str(path))
        self.count = int(self.video.get(cv2.CAP_PROP_FRAME_COUNT))
        self.width = max(2, int(round(H * self.video.get(cv2.CAP_PROP_FRAME_WIDTH) / max(1, self.video.get(cv2.CAP_PROP_FRAME_HEIGHT)))))
        self.kept, self.at = {}, -1

    def _number(self, number):
        return max(0, min(max(0, self.count - 1), int(number)))

    def read(self, numbers):
        """Read these ahead, in order: going back in a file is slow."""
        for number in sorted({self._number(number) for number in numbers} - set(self.kept)):
            if not 0 <= number - self.at <= 40:
                self.video.set(cv2.CAP_PROP_POS_FRAMES, number)
                self.at = number
            while self.at < number:
                self.video.grab()
                self.at += 1
            read, frame = self.video.read()
            self.at += 1
            if not read:
                self.at = -1000
                continue
            if frame.shape[0] != H or frame.shape[1] != self.width:
                frame = cv2.resize(frame, (self.width, H), interpolation=cv2.INTER_CUBIC if frame.shape[0] < H else cv2.INTER_AREA)
            self.kept[number] = frame[..., ::-1].copy()

    def frame(self, number):
        self.read([number])
        number = self._number(number)
        if number not in self.kept:
            if not self.kept:
                raise OSError('The video could not be read')
            number = min(self.kept, key=lambda one: abs(one - number))
        return self.kept[number]


def like_words(mask, text, faces):
    """(how much a mask looks like the words, whatever their font, its ink)."""
    from subtitld.modules import font_match
    box = ink(mask, 0.5)
    if box is None or box[3] - box[1] < 8 or box[2] - box[0] < 8:
        return 0.0, None
    cut = mask[box[1]:box[3], box[0]:box[2]].astype(np.float32)
    high = 36
    wide = round(cut.shape[1] * high / cut.shape[0])
    if not 0.2 * len(text) < wide / high < 2.4 * len(text) or wide > 2500:
        return 0.0, None
    seen = cv2.copyMakeBorder(cv2.resize(cut, (wide, high), interpolation=cv2.INTER_AREA) * 255, 6, 6, 6, 6, cv2.BORDER_CONSTANT)
    seen, best = cv2.GaussianBlur(seen, (0, 0), 1.6), 0.0
    for face in faces:
        made, less = font_match.write(face, text, high, wide, True) or font_match.write(face, text, high, wide, False), 0.0
        if made:
            drawn = made[0]
        else:
            # Letters narrower, or wider, than any of these: these, squeezed.
            known = font_match.shape(face, text)
            own = high * (known[4] - known[2]) / max(1, known[5] - known[3]) if known else 0
            made = font_match.write(face, text, high, own, False) if own and 0.4 < wide / own < 1.7 else None
            if not made:
                continue
            drawn, less = cv2.resize(made[0], (wide + 12, made[0].shape[0]), interpolation=cv2.INTER_AREA), 0.04
        best = max(best, font_match.alike(seen, cv2.GaussianBlur(drawn, (0, 0), 1.6)) - less)
    return best, box


def tidy(mask, inner, tall):
    """Only what stands in the line's box: blobs mostly outside it, or specks, are the picture's."""
    x0, y0, x1, y1 = inner
    count, numbers, stats, middles = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    keep = np.zeros(count, bool)
    for one in range(1, count):
        _x, _y, w, h, area = stats[one]
        keep[one] = area >= max(4, 0.0012 * tall * tall) and x0 - 0.3 * tall <= middles[one][0] <= x1 + 0.3 * tall \
            and y0 - 0.1 * tall <= middles[one][1] <= y1 + 0.1 * tall and h < 1.6 * tall and w < 8 * tall
    return keep[numbers]


def _groups(stack, text, faces, inner):
    """The colour groups of a line's crop that may be its letters, best
    first: [(how like the words, mask)]. A thick outline looks like the
    words too: where one lies all around another that does, the inner one
    is the letters."""
    middle = np.median(stack, 0).astype(np.float32)
    moves = stack.astype(np.float32).std(0).mean(-1)
    high, wide = moves.shape
    colors = lab(middle)
    points = np.concatenate([colors, np.minimum(moves, 30)[..., None] * 0.8], -1).reshape(-1, 4).astype(np.float32)
    x0, y0, x1, y1 = inner
    tall, found = y1 - y0, []
    for groups in (3, 5, 7):
        cv2.setRNGSeed(1)
        numbers = cv2.kmeans(points, groups, None, (3, 25, 0.5), 2, cv2.KMEANS_PP_CENTERS)[1].reshape(high, wide)
        for one in range(groups):
            mask = numbers == one
            # What fills the edges of the crop is the picture or a box.
            edge = np.concatenate([mask[0], mask[-1], mask[:, 0], mask[:, -1]]).mean()
            if edge > 0.5 or not 0.02 < mask[y0:y1, x0:x1].mean() < 0.75:
                continue
            mask = tidy(mask, inner, tall)
            like, box = like_words(mask, text, faces)
            # A box around the words, with them cut out of it, is wider than they are.
            if like > 0 and box[0] > x0 - 0.3 * tall and box[2] < x1 + 0.3 * tall:
                found.append((like, mask))
    found.sort(key=lambda one: -one[0])
    if found:
        like, best = found[0]
        for other_like, other in found[1:]:
            if other_like < max(0.45, like - 0.16) or other.sum() < 30 or (other & best).sum() > 0.2 * other.sum():
                continue
            around = _grown(other, 5) & ~other
            if best[around].mean() > 0.6:               # the best lies all around this one
                found.insert(0, (other_like, other))
                break
    return found, middle, colors


def _rimmed(middle, mask, text, faces, inner, like):
    """The whole letters when `mask` is only their rim, where they mix with
    the picture (thin letters, or letters of two colours, are easily taken
    for it), or None when it is the letters."""
    tall = inner[3] - inner[1]
    near = _grown(mask, max(5, int(0.24 * tall)) | 1)
    behind = cv2.inpaint(middle.clip(0, 255).astype(np.uint8), near.astype(np.uint8), 3, cv2.INPAINT_TELEA).astype(np.float32)
    off = np.linalg.norm(middle - behind, axis=-1)
    most = float(np.percentile(off[near], 90))
    if most < 40 or most < 1.25 * float(np.median(off[_core(mask)])):
        return None
    whole = tidy(near & (off > 0.5 * most), inner, tall)
    # The rim lies around what it is the rim of.
    if whole.sum() < max(30, 0.8 * mask.sum()) or like_words(whole, text, faces)[0] < like - 0.08:
        return None
    return whole


def letters(stack, text, faces, inner):
    """The words apart from the picture in `stack` (frames of the line's
    crop; `inner` the line's box in it): (matte 0..1, mask, top colour,
    bottom colour, how like the words), or None."""
    found, middle, colors = _groups(stack, text, faces, inner)
    if not found:
        return None
    like, mask = found[0]
    high, wide = mask.shape
    tall = inner[3] - inner[1]
    rows = np.arange(high, dtype=np.float32)[:, None].repeat(wide, 1)
    box, fill = ink(mask, 0.5), None
    # The colour along the height, a line fitted, and the letters found
    # again by it, a few times over.
    for _turn in range(4):
        core = _core(mask)
        down = (rows[core] - box[1]) / max(1, box[3] - box[1])
        flat = np.median(colors[core], 0)
        fit = np.polyfit(down, colors[core], 1) if len(down) > 80 else np.stack([flat * 0, flat])
        if float(np.linalg.norm(fit[0])) > 14:
            tone = fit[0] * ((rows[..., None] - box[1]) / max(1, box[3] - box[1])).clip(-0.1, 1.1) + fit[1]
        else:
            tone = np.broadcast_to(flat, colors.shape)
        off = np.linalg.norm(colors - tone, axis=-1)
        spread = float(np.median(off[core])) + 1
        again = tidy(off < max(11, 3.2 * spread), inner, tall)
        like_again, box_again = like_words(again, text, faces)
        if fill is None:
            fill = tone
        if like_again < like - 0.01 or box_again is None:
            break
        mask, like, box, fill = again, max(like, like_again), box_again, tone
    # How much of each pixel is letter: between the fill's colour and what is right beside the letters.
    front = cv2.cvtColor(np.ascontiguousarray(fill, np.float32), cv2.COLOR_LAB2RGB) * 255
    near = _grown(mask, 5)
    behind = cv2.inpaint(middle.clip(0, 255).astype(np.uint8), near.astype(np.uint8), 3, cv2.INPAINT_TELEA).astype(np.float32)
    whole = _rimmed(middle, mask, text, faces, inner, like)
    if whole is not None:
        mask, near, box = whole, _grown(whole, 5), ink(whole, 0.5)
        behind = cv2.inpaint(middle.clip(0, 255).astype(np.uint8), near.astype(np.uint8), 3, cv2.INPAINT_TELEA).astype(np.float32)
        core = _core(mask)
        down = (rows[..., None] - box[1]) / max(1, box[3] - box[1])
        fit = np.polyfit(down[core][:, 0], middle[core], 1)
        front = (down * fit[0] + fit[1]).clip(0, 255).astype(np.float32)
    way = front - behind
    length = (way * way).sum(-1)
    matte = np.where(length > 400, ((middle - behind) * way).sum(-1) / np.maximum(length, 1), mask).clip(0, 1)
    matte[~near] = 0
    matte[matte < 0.12] = 0
    core = _core(mask)
    down = (rows[core] - box[1]) / max(1, box[3] - box[1])
    top = bottom = np.median(middle[core], 0)
    if tall < 44:
        # Small letters have no middle the picture has not bled into: the
        # colour is what they reach where they are most themselves.
        reach = ((middle - behind) * way).sum(-1) / np.maximum(np.sqrt(length), 1)
        most = mask & (reach >= np.percentile(reach[mask], 82))
        if most.sum() >= 12:
            top = bottom = np.median(middle[most], 0)
    elif len(down) > 80:
        fit = np.polyfit(down, middle[core], 1)
        one, two = fit[1].clip(0, 255), (fit[0] + fit[1]).clip(0, 255)
        if apart(one, two) > 14:
            top, bottom = one, two
    return matte, mask, top, bottom, like, np.median(behind[mask], 0)


def ringed(middle, mask):
    """[width, colour] of an even band around the letters, or None."""
    far = cv2.distanceTransform((~mask).astype(np.uint8), cv2.DIST_L2, 5)
    colors, rings = lab(middle), []
    for r in range(1, 16):
        at = (far > r - 0.5) & (far <= r + 0.5)
        if at.sum() < 30:
            break
        middle_of = np.median(colors[at], 0)
        rings.append((middle_of, float(np.median(np.linalg.norm(colors[at] - middle_of, axis=-1)))))
    if len(rings) < 8:
        return None
    own = np.median(colors[mask], 0)
    first = min(range(1, 4), key=lambda n: rings[n][1] - 0.15 * np.linalg.norm(rings[n][0] - own))
    core = rings[first][0]
    if rings[first][1] > 11 or np.linalg.norm(core - own) < 18:
        return None
    wide = first + 1
    for r in range(first + 1, len(rings)):
        if np.linalg.norm(rings[r][0] - core) > 13 or rings[r][1] > max(9, 2.2 * rings[first][1] + 3):
            break
        wide = r + 1
    if not 2 <= wide < 11:
        return None
    # The same going on beyond it is the picture, or a box.
    beyond = rings[min(len(rings) - 1, wide + 2)]
    if beyond[1] < 6 and np.linalg.norm(beyond[0] - core) < 13:
        return None
    band = (far > max(1.2, 0.35 * wide)) & (far <= max(2, 0.8 * wide))
    return [float(wide) - 0.3, hexa(np.median(middle[band], 0))]


def shadowed(pairs, mask):
    """[dx, dy, blur, colour, opacity] that best says how the picture
    darkened around the letters, or None. `pairs`: (with, without)."""
    def light(picture):
        return cv2.GaussianBlur(picture.astype(np.float32) @ np.float32([0.3, 0.59, 0.11]), (0, 0), 0.8) + 8
    maps = np.stack([(1 - light(there) / light(gone)).clip(-0.6, 1) for there, gone in pairs])
    lit = np.stack([light(gone) for _there, gone in pairs]).min(0) > 30
    use = ~_grown(mask, 3) & lit & _grown(mask, 27)
    if use.sum() < 200:
        return None
    far = use & ~_grown(mask, 21)
    seen = np.stack([one - (np.median(one[far]) if far.sum() > 50 else 0) for one in maps]).mean(0)[use]
    most = 0.16
    none = float(np.mean(np.minimum(seen * seen, most)))
    best, held = (none, None), mask.astype(np.float32)
    for blur in (0, 4, 8, 12, 18):
        soft = cv2.GaussianBlur(held, (0, 0), max(0.8, blur / 2))
        for dx in range(-2, 8):
            for dy in range(-1, 9):
                cast = np.roll(soft, (dy, dx), (0, 1))[use]
                power = float((cast * cast).sum())
                if power < 20:
                    continue
                opacity = float((cast * seen).sum() / power)
                if opacity < 0.2:
                    continue
                error = float(np.mean(np.minimum((seen - min(opacity, 1) * cast) ** 2, most)))
                if error < best[0]:
                    best = (error, [dx, dy, blur, '#000000', round(min(1.0, opacity), 2)])
    return best[1] if best[1] and best[0] < 0.82 * none else None


def boxed(there, gone, area, mask, tall):
    """(box, bar) behind the words, or (None, None): grown from around them
    side by side, as long as the picture `there` is so many parts of one
    colour over what it was with the title `gone`."""
    there, gone = there.astype(np.float32), gone.astype(np.float32)
    high, wide = mask.shape
    pad = max(3, int(0.10 * tall))
    x0, y0, x1, y1 = [int(round(value)) for value in area]
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(wide, x1 + pad), min(high, y1 + pad)
    free = ~mask

    def fit(a, b):
        spread = b - b.mean(0)
        share = min(1.0, max(0.0, float((spread * (a - a.mean(0))).sum() / max((spread * spread).sum(), 1))))
        return share, a.mean(0) - share * b.mean(0)
    ring = np.zeros((high, wide), bool)
    ring[y0:y1, x0:x1] = True
    ring &= free
    a, b = there[ring], gone[ring]
    if len(a) < 100:
        return None, None
    share, color = fit(a, b)
    for _turn in range(3):
        off = np.abs(a - (share * b + color)).max(-1)
        good = off <= max(10, np.median(off) * 2.5)
        if good.sum() < 60:
            return None, None
        share, color = fit(a[good], b[good])
    off = float(np.median(np.abs(a - (share * b + color)).max(-1)))
    changed = float(np.median(np.abs(a - b).max(-1)))
    if off > 13 or share > 0.8 or changed < 7 or off > 0.55 * changed:
        return None, None

    as_box = np.abs(there - (share * gone + color)).max(-1)
    as_was = np.abs(there - gone).max(-1)

    def holds(ya, yb, xa, xb):
        clear = free[ya:yb, xa:xb]
        if clear.sum() < 4:
            return True
        one, two = as_box[ya:yb, xa:xb][clear], as_was[ya:yb, xa:xb][clear]
        return np.mean(one < max(16, 2.6 * off)) > 0.7 and (np.median(one) < np.median(two) or np.median(two) < 7)
    box, limit = [x0, y0, x1, y1], int(3.2 * tall)
    for side, step in ((0, -1), (2, 1), (1, -1), (3, 1)):
        across = side in (0, 2)
        # What moved behind a band interrupts it: it goes on on the other side.
        patience = max(6, int(0.10 * wide / 2)) if across else 4
        at = good = box[side]
        missed, held = 0, 0
        while 0 <= at + 2 * step <= (wide if across else high) and abs(at - box[side]) < (wide if across else limit):
            ends = sorted((at, at + 2 * step))
            at += 2 * step
            if holds(*((box[1], box[3], *ends) if across else (*ends, box[0], box[2]))):
                held += 1
                # Past a gap, it has to go on for a while to be the band.
                if missed == 0 or held >= 8:
                    good, missed = at, 0
            else:
                held = 0
                missed += 1
                if missed > patience:
                    break
        box[side] = good
    if box[0] < 14:
        box[0] = 0
    if box[2] > wide - 14:
        box[2] = wide
    # It has to end: right outside each side the picture is as it was.
    ended = 0
    for side, step in ((0, -1), (2, 1), (1, -1), (3, 1)):
        across = side in (0, 2)
        ends = sorted((box[side] + 4 * step, box[side] + 12 * step))
        if ends[0] < 0 or ends[1] > (wide if across else high):
            continue                                    # the edge of the picture
        out = np.s_[box[1]:box[3], ends[0]:ends[1]] if across else np.s_[ends[0]:ends[1], box[0]:box[2]]
        was, now = np.median(as_was[out]), np.median(as_box[out])
        if was > max(12.0, 0.4 * changed) and not (across and _barred(there[out], gone[out], color)):
            return None, None
        ended += now > 1.5 * was + 4
    if ended < 1 or box[3] - box[1] > 0.6 * high or box[2] - box[0] < 1.2 * tall:
        return None, None
    opacity = 1 - share
    tone = (color / max(opacity, 0.05)).clip(0, 255)
    opacity = 1.0 if opacity > 0.96 else opacity
    bar = _bar(there, gone, box, tone)
    return {'x': box[0], 'y': box[1], 'w': box[2] - box[0], 'h': box[3] - box[1], 'color': hexa(tone),
            'opacity': round(float(opacity), 2)}, bar


def flat_box(middle, moves, area, mask, tall):
    """(box, bar) seen without a frame the title is gone from: an even area
    of one colour around the words that ends in straight edges on every
    side but the picture's own. `moves`: how much each pixel changes while
    the title is there."""
    high, wide = mask.shape
    pad = max(4, int(0.12 * tall))
    x0, y0, x1, y1 = [int(round(value)) for value in area]
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(wide, x1 + pad), min(high, y1 + pad)
    free = ~mask
    clear = free[y0:y1, x0:x1]
    if clear.sum() < 100:
        return None, None
    color = np.median(middle[y0:y1, x0:x1][clear], 0)
    off = np.abs(middle - color).max(-1)
    spread = float(np.median(off[y0:y1, x0:x1][clear]))
    if spread > 9 or float(np.median(moves[y0:y1, x0:x1][clear])) > 9:
        return None, None
    even = off < max(14, 3 * spread)

    def holds(rows, columns):
        there = free[rows, columns]
        return there.sum() < 4 or even[rows, columns][there].mean() > 0.8
    box, limit = [x0, y0, x1, y1], int(1.7 * tall)
    for side, step in ((1, -1), (3, 1), (0, -1), (2, 1)):
        across, start = side in (0, 2), box[side]
        while 0 <= box[side] + step <= (wide if across else high) and (across or abs(box[side] - start) <= limit):
            ends = slice(*sorted((box[side], box[side] + step)))
            if not (holds(slice(box[1], box[3]), ends) if across else holds(ends, slice(box[0], box[2]))):
                break
            box[side] += step
        if not across and abs(box[side] - start) > limit:
            return None, None                           # no end near the words: the picture itself
    if box[0] < 14:
        box[0] = 0
    if box[2] > wide - 14:
        box[2] = wide
    sides = 0
    for side, step in ((0, -1), (2, 1), (1, -1), (3, 1)):
        across = side in (0, 2)
        inner, outer = box[side] - 5 * step, box[side] + 4 * step
        if not 2 <= outer < (wide if across else high) - 2:
            continue
        along = np.s_[box[1] + 3:box[3] - 3] if across else np.s_[box[0] + 3:box[2] - 3]
        one = middle[along, inner] if across else middle[inner, along]
        two = middle[along, outer] if across else middle[outer, along]
        restless = (moves[along, outer] if across else moves[outer, along]) > 12
        if len(one) < 6 or np.mean((np.abs(one - two).max(-1) > 9) | restless) < 0.75:
            return None, None
        sides += 1
    if sides < 2:
        return None, None
    left = box[0]
    bar = None
    if left > 20:
        strip = middle[box[1] + 4:box[3] - 4, left - 9:left - 4]
        tone = np.median(strip, (0, 1))
        if len(strip) > 4 and np.abs(strip - tone).max(-1).mean() < 12 and moves[box[1] + 4:box[3] - 4, left - 9:left - 4].mean() < 8:
            edge = left - 5
            while edge > 0 and np.median(np.abs(middle[box[1] + 4:box[3] - 4, edge - 1] - tone).max(-1)) < 24:
                edge -= 1
            if left - edge < 40:
                bar = {'x': edge, 'y': box[1], 'w': left - edge, 'h': box[3] - box[1], 'color': hexa(tone)}
    return {'x': box[0], 'y': box[1], 'w': box[2] - box[0], 'h': box[3] - box[1], 'color': hexa(color), 'opacity': 1.0}, bar


def _barred(there, gone, color):
    """Whether a strip beside a box is a bar of another colour."""
    tone = np.median(there, (0, 1))
    return np.abs(there - tone).max(-1).mean() < 14 and np.abs(there - gone).max(-1).mean() > 18 and apart(tone, color.clip(0, 255)) > 12


def _bar(there, gone, box, tone):
    """The accent bar at the left of a box, or None."""
    left, (top, bottom) = box[0], (box[1] + 4, box[3] - 4)
    if left <= 20 or bottom - top < 8:
        return None
    strip = there[top:bottom, left - 9:left - 4]
    if not _barred(strip, gone[top:bottom, left - 9:left - 4], tone):
        return None
    color, edge = np.median(strip, (0, 1)), left - 5
    while edge > 0 and np.median(np.abs(there[top:bottom, edge - 1] - color).max(-1)) < 26:
        edge -= 1
    return {'x': edge, 'y': box[1], 'w': left - edge, 'h': box[3] - box[1], 'color': hexa(color)} if left - edge < 60 else None


def _pairs(film, start, end, first, last, hard, area, tall, middle):
    """[(with the title, without it)] at its two ends, the ends where the
    shot stays the same around it only."""
    core, pairs = _core(hard, 60), []
    wide = hard.shape[1]
    x0, y0 = max(0, int(area[0] - 3 * tall)), max(0, int(area[1] - 3 * tall))
    x1, y1 = min(wide, int(area[2] + 3 * tall)), min(H, int(area[3] + 3 * tall))
    around = np.ones((H, wide), bool)
    around[y0:y1, x0:x1] = False
    if around.mean() < 0.15:
        around[:] = ~_grown(hard, 41)
    around[::2] = False
    around[:, ::3] = False
    for sign, edge, out in ((1, start, first), (-1, end - 1, last - 1)):
        if (out - 3 < 0) if sign > 0 else (out + 3 >= film.count):
            continue
        gone = film.frame(out - 3 * sign)
        if np.mean(np.abs(gone[core].astype(np.float32) - middle[core]).max(-1) > 24) < 0.8:
            continue                                    # still there, moved or half faded
        there = None
        for step in (1, 2, 5, 9, 13, 16):
            there = film.frame(edge + step * sign)
            if np.median(np.abs(there[core].astype(np.float32) - middle[core]).max(-1)) < 9:
                break
        change = np.abs(there[around].astype(np.float32) - gone[around]).max(-1)
        if np.mean(change < 24) > 0.6:
            pairs.append((float(np.median(change)) + 0.4 * step, there, gone))
    return [pair[1:] for pair in sorted(pairs, key=lambda pair: pair[0])]


def _washed(seen):
    """Small letters lose their colour to what is behind them, in a
    compressed picture most of all: those that could be the biggest line's
    colour, washed out, are."""
    big = max(seen, key=lambda line: line['tall'])
    if big['tall'] < 44 or big['color2']:
        return
    full = np.float32(rgb(big['color']))
    for line in seen:
        if line['tall'] >= 44 or line is big or line['color2']:
            continue
        way = full - line['behind']
        own = np.float32(rgb(line['color']))
        share = float((own - line['behind']) @ way / max(1.0, float(way @ way)))
        rest = float(np.linalg.norm(own - line['behind'] - share * way))
        if 0.5 < share < 1.05 and rest < 0.3 * float(np.linalg.norm(way)):
            line['color'] = big['color']


def _wanted(start, end, before, after):
    """The frames a title is measured in: some with all of it there, and those around its ends."""
    first, last = (start + 14, end - 14) if end - start > 44 else (start + (end - start) // 3, end - (end - start) // 3)
    middle = sorted({int(number) for number in np.linspace(first, last, 9)})
    ends = [before - 3, after + 2] + [edge for step in (1, 2, 5, 9, 13, 16) for edge in (start + step, end - 1 - step)]
    return middle, ends


def measure(film, lines, start, end, first=None, last=None):
    """What is seen of a title: `lines` [{'text', 'box'}], boxes in pixels
    of a picture 1080 tall, all there from frame `start` up to `end`, and the
    first of them from `first`, the last up to `last`. None when none
    of its letters could be told from the picture."""
    from subtitld.modules import font_match
    faces = font_match.plain_faces()
    first, last = start if first is None else first, end if last is None else last
    middle_ones, ends = _wanted(start, end, first, last)
    film.read(middle_ones + ends)
    frames = [film.frame(number) for number in middle_ones]
    middle = np.median(np.stack(frames), 0).astype(np.float32)
    wide = film.width
    hard, seen = np.zeros((H, wide), bool), []
    for line in lines:
        x0, y0, x1, y1 = line['box']
        tall = y1 - y0
        pad = int(0.4 * tall) + 4
        crop = [max(0, int(x0) - pad), max(0, int(y0 - 0.25 * tall) - 2), min(wide, int(x1) + pad), min(H, int(y1 + 0.25 * tall) + 2)]
        stack = np.stack([frame[crop[1]:crop[3], crop[0]:crop[2]] for frame in frames])
        inner = [max(0, int(x0) - crop[0]), max(0, int(y0) - crop[1]), int(x1) - crop[0], int(y1) - crop[1]]
        text = ' '.join(line['text'].split())
        got = letters(stack, text, faces, inner)
        if got is None:
            continue
        matte, mask, top, bottom, like, behind = got
        box = ink(matte, 0.4)
        if box is None:
            continue
        cut = middle[crop[1]:crop[3], crop[0]:crop[2]]
        seen.append({'text': text, 'ink': [box[0] + crop[0], box[1] + crop[1], box[2] + crop[0], box[3] + crop[1]],
                     'color': hexa(top), 'color2': hexa(bottom) if apart(top, bottom) > 14 else None, 'like': like, 'tall': tall, 'behind': behind,
                     'ring': ringed(cut, mask), 'matte': matte[box[1]:box[3], box[0]:box[2]]})
        hard[crop[1]:crop[3], crop[0]:crop[2]] |= mask
    if not seen:
        return None
    _washed(seen)
    area = [min(line['box'][0] for line in lines), min(line['box'][1] for line in lines),
            max(line['box'][2] for line in lines), max(line['box'][3] for line in lines)]
    tall = float(np.median([line['tall'] for line in seen]))
    pairs = _pairs(film, start, end, first, last, hard, area, tall, middle)
    outline, box, bar, shadow = max(seen, key=lambda line: line['tall'])['ring'], None, None, None
    around = _grown(hard, 9 if not outline else 2 * int(outline[0]) + 7)
    for there, gone in pairs:
        box, bar = boxed(there, gone, area, around, tall)
        if box:
            break
    if not box:
        moves = np.stack([frame.mean(-1) for frame in frames]).std(0)
        box, bar = flat_box(middle, moves, area, around, tall)
        outline = None if box else outline
    if not box and not outline and pairs:
        x0, y0 = max(0, int(area[0]) - 30), max(0, int(area[1]) - 30)
        x1, y1 = min(wide, int(area[2]) + 30), min(H, int(area[3]) + 30)
        shadow = shadowed([(there[y0:y1, x0:x1], gone[y0:y1, x0:x1]) for there, gone in pairs], hard[y0:y1, x0:x1])
    return {'lines': seen, 'outline': outline, 'box': box, 'bar': bar, 'shadow': shadow, 'width': wide, 'middle': middle,
            'without': [pair[1] for pair in pairs[:1]]}


# --- the design, and putting it right ------------------------------------------

def choose(tables):
    """A face for each line: the best, one family for all when it is nearly as good."""
    best = [table[0] for table in tables]
    if len(tables) > 1:
        shared_ones = []
        for family in {one[1].family for table in tables for one in table[:12]}:
            own = [next((one for one in table if one[1].family == family), None) for table in tables]
            if all(own):
                shared_ones.append((sum(one[0] for one in own), own))
        if shared_ones:
            total, own = max(shared_ones, key=lambda one: one[0])
            if total > sum(one[0] for one in best) - 0.025 * len(tables):
                return own
    return best


def look_of(seen, barred=()):
    """The look of what was measured, its fonts found; None when no font can
    write its words. `barred`: faces ((family, weight, italic)) not to be used."""
    from subtitld.modules import font_match
    for line in seen['lines']:
        if 'table' not in line:
            line['table'] = font_match.match(line['text'], line['matte'])
    tables = [[one for one in line['table'] if (one[1].family, one[1].weight, one[1].italic) not in barred] for line in seen['lines']]
    pairs = [(line, table) for line, table in zip(seen['lines'], tables) if table]
    if not pairs:
        return None
    # The biggest first: the title's own text.
    pairs.sort(key=lambda pair: -(pair[0]['ink'][3] - pair[0]['ink'][1]))
    width, lines = seen['width'], []
    align, anchor = _aligned([line['ink'] for line, _table in pairs], width)
    for (line, _table), (like, face, size, spacing) in zip(pairs, choose([table for _line, table in pairs])):
        x0, y0, x1, y1 = line['ink']
        size *= y1 - y0
        top = font_match.shape(face, line['text'])[3] * size / font_match.EM
        lines.append({'text': line['text'], 'family': face.family, 'weight': face.weight, 'italic': face.italic, 'size': size,
                      'spacing': spacing * size if abs(spacing) > 0.008 else 0.0,
                      'x': {'left': x0, 'center': (x0 + x1) / 2, 'right': x1}[align],
                      'y': y0 - top - font_match.baseline(face, size), 'color': line['color'], 'color2': line['color2'],
                      'ink': line['ink'], 'like': like})
    inks = [line['ink'] for line in lines]
    return {'lines': lines, 'align': align, 'anchor': anchor, 'outline': seen['outline'], 'shadow': seen['shadow'], 'box': seen['box'],
            'bar': seen['bar'], 'width': width, 'match': 0.0,
            'place': _placed([min(i[0] for i in inks), min(i[1] for i in inks), max(i[2] for i in inks), max(i[3] for i in inks)], width)}


def _aligned(inks, width):
    """('left', 'center' or 'right', where) the lines stand by."""
    ways = {'left': [i[0] for i in inks], 'center': [(i[0] + i[2]) / 2 for i in inks], 'right': [i[2] for i in inks]}
    spread = {way: max(values) - min(values) for way, values in ways.items()}
    middle = abs(np.mean(ways['center']) - width / 2) < 0.015 * width
    if len(inks) > 1 and min(spread.values()) < 0.6 * max(spread.values()):
        way = min(spread, key=spread.get)
    else:
        way = 'center' if middle else 'right' if min(ways['left']) > 0.55 * width and max(ways['right']) > 0.86 * width else 'left'
    if middle and spread['center'] < 0.01 * width:
        way = 'center'
    return way, float(np.mean(ways[way]))


def _placed(area, width):
    """The nearest of the themes' placements, for what cannot draw the design."""
    middle, down = (area[0] + area[2]) / 2 / width, (area[1] + area[3]) / 2 / H
    if middle < 0.4 and not 0.36 < down < 0.64:
        return 'upper_third' if down < 0.5 else 'lower_third'
    return 'top' if down < 0.33 else 'bottom' if down > 0.7 else 'center'


def _line_of(drawn, number):
    """The letters of one line of a look drawn for its letters only."""
    return drawn[..., number % 3] * drawn[..., 3]


def put_right(look, drawn):
    """Each line moved, sized and spaced by how its letters as `drawn` (for
    its letters only) differ from those seen."""
    for number, line in enumerate(look['lines']):
        want = line['ink']
        pad = int(1.2 * (want[3] - want[1])) + 6
        low, left = max(0, want[1] - pad), max(0, want[0] - pad)
        got = ink(_line_of(drawn, number)[low:want[3] + pad, left:want[2] + pad], 0.4)
        if got is None:
            continue
        got = [got[0] + left, got[1] + low, got[2] + left, got[3] + low]
        wide = want[2] - want[0]
        if line['spacing'] and len(line['text']) > 1:
            line['spacing'] += (wide - (got[2] - got[0])) / (len(line['text']) - 1)
        else:
            line['size'] *= min(1.08, max(0.92, wide / max(1, got[2] - got[0])))
        line['x'] += {'left': want[0] - got[0], 'right': want[2] - got[2],
                      'center': (want[0] + want[2] - got[0] - got[2]) / 2}[look['align']]
        line['y'] += (want[1] + want[3] - got[1] - got[3]) / 2


def others_drawn(seen, look, drawn):
    """The faces of `look` that came out as other letters: what draws the
    themes does not find every font by the name this computer lists it by,
    and takes another without a word."""
    from subtitld.modules import font_match
    mattes, wrong = {id(line['ink']): line['matte'] for line in seen['lines']}, set()
    for number, line in enumerate(look['lines']):
        alpha = _line_of(drawn, number)
        box = ink(alpha, 0.4)
        matte = mattes[id(line['ink'])]
        like = 0.0
        if box is not None:
            wide = max(8, round(56 * matte.shape[1] / matte.shape[0]))
            one, two = (cv2.GaussianBlur(cv2.resize(np.ascontiguousarray(picture, np.float32), (wide, 56), interpolation=cv2.INTER_AREA), (0, 0), 0.8)
                        for picture in (matte, alpha[box[1]:box[3], box[0]:box[2]]))
            like = font_match.alike(one, two)
        if like < line['like'] - 0.07:
            wrong.add((line['family'], line['weight'], line['italic']))
    return wrong


def matched(seen, look, drawn_letters, drawn):
    """How alike the copy and the original are, 0..1: how much of each
    other's letters they cover, less how far apart they look."""
    width, middle = look['width'], seen['middle']
    letters_seen = np.zeros((H, width), np.float32)
    for line in seen['lines']:
        x0, y0, x1, y1 = line['ink']
        letters_seen[y0:y1, x0:x1] = np.maximum(letters_seen[y0:y1, x0:x1], line['matte'])
    one, two = letters_seen > 0.5, drawn_letters > 0.5
    cover = ((one & _grown(two, 5)).sum() / max(1, one.sum()) + (two & _grown(one, 5)).sum() / max(1, two.sum())) / 2
    both = one & two
    if both.sum() < 20:
        return 0.0
    # Where both have letters: their colours. The rest is the picture's.
    own = drawn[..., :3] * 255
    off = float(np.median(np.linalg.norm(lab(own[both]) - lab(middle[both]), axis=-1)))
    found = cover * (1 - min(40.0, max(0.0, off - 4)) / 60)
    if seen['without']:
        # Around the letters too, where a box or a shadow would be missed
        # or made up: the copy laid over the picture without the title.
        near = _grown(one, 41) & ~_grown(one | two, 5)
        alpha = drawn[..., 3:4]
        made = seen['without'][0] * (1 - alpha) + own * alpha
        if near.sum() > 100:
            around = float(np.median(np.linalg.norm(lab(made[near]) - lab(middle[near]), axis=-1)))
            # Less what the picture itself moves on between the two frames.
            far = _grown(one | (drawn[..., 3] > 0.05), 91) & ~_grown(one | (drawn[..., 3] > 0.05), 61)
            if far.sum() > 100:
                around -= float(np.median(np.linalg.norm(lab(seen['without'][0][far]) - lab(middle[far]), axis=-1)))
            found *= 1 - min(40.0, max(0.0, around - 8)) / 80
    else:
        found = min(found, UNPROVEN)
    return float(found)


# --- the helper ----------------------------------------------------------------

class _Stage:
    """Draws looks with Subtitld's own renderer, one kept for all of them:
    starting one takes longer than drawing."""

    def __init__(self, width):
        from subtitld.interface import subtitle_renderer
        self.renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
        self.renderer.size = (width, H)
        self.renderer.fps = None
        self.width, self.count = width, 0

    def draw(self, look, letters_only=False):
        """`look` drawn: 1080 x width x 4, 0..1, not premultiplied."""
        from subtitld.modules import themes
        from subtitld.modules.segment import Segment
        self.count += 1
        theme_id = f'copied.t{os.getpid()}x{self.count}'
        themes.carry({theme_id + '.html': design(look, theme_id, letters_only=letters_only).encode('utf-8')})
        if themes.carried_problems:
            raise ValueError(str(themes.carried_problems))
        cue = Segment({'kind': 'title', 'start': 0.0, 'end': 2.0, 'text': look['lines'][0]['text'], 'title_theme': theme_id,
                       'title_slots': slots_of(look)})
        key = self.renderer._job(cue, 1.0, *self.renderer._style())[0]
        deadline = time.monotonic() + 40
        while key not in self.renderer.cache:
            if time.monotonic() > deadline:
                raise RuntimeError('The renderer did not draw the title in time')
            self.renderer.layers([cue], 1.0)
            loop = QEventLoop()
            QTimer.singleShot(5, loop.quit)
            loop.exec()
        rect, image = self.renderer.cache.pop(key)
        stage = np.zeros((H, self.width, 4), np.float32)
        if image is None:
            return stage
        self.renderer.bytes -= image.sizeInBytes()
        image = image.convertToFormat(QImage.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits(), np.uint8, image.bytesPerLine() * image.height())
        pixels = pixels.reshape(image.height(), -1)[:, :image.width() * 4].reshape(image.height(), image.width(), 4) / np.float32(255)
        x, y = int(round(rect.x() * self.width)), int(round(rect.y() * H))
        x0, y0 = max(0, x), max(0, y)
        pixels = pixels[y0 - y:, x0 - x:][:max(0, H - y0), :max(0, self.width - x0)]
        stage[y0:y0 + pixels.shape[0], x0:x0 + pixels.shape[1]] = pixels
        return stage

    def close(self):
        self.renderer.close()


def copy(film, lines, start, end, stage, first=None, last=None):
    """(look, its picture as pixels) of a title in `film`, or None."""
    seen = measure(film, lines, start, end, first, last)
    if not seen:
        return None
    barred, look = set(), None
    for turn in range(4):
        look = look_of(seen, barred)
        if look is None:
            return None
        letters_drawn = stage.draw(look, True)
        wrong = others_drawn(seen, look, letters_drawn)
        if not wrong or turn == 3:
            break
        log.info('drawn as other letters: %s', wrong)
        barred |= wrong
    for turn in range(2):
        put_right(look, letters_drawn if turn == 0 else stage.draw(look, True))
    drawn_letters = stage.draw(look, True)[..., 3]
    drawn = stage.draw(look)
    look['match'] = round(matched(seen, look, drawn_letters, drawn), 3)
    return look, drawn, seen


def _jsoned(value):
    if isinstance(value, dict):
        return {key: _jsoned(one) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsoned(one) for one in value]
    return value.item() if hasattr(value, 'item') else value


def main():
    """The helper: a job a line comes in, a look a line goes out.

        {"id": 3, "path": "…", "size": [1280, 720], "start": 140, "end": 269,
         "first": 132, "last": 270,
         "lines": [{"text": "…", "box": [x0, y0, x1, y1]}]}
        {"id": 3, "look": {…} or null, "picture": "/…/3.png"}

    The picture is the copy over the frame without the original, when it is
    known, else over its frame's own colours around it."""
    from subtitld.modules import console
    console.configure()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['QT_QPA_OFFSCREEN_NO_GLX'] = '1'
    os.environ.pop('QT_QPA_PLATFORMTHEME', None)
    # What the pages of a design keep is this process's, not the open project's.
    work = sys.argv[sys.argv.index(WORKER_FLAG) + 1]
    out, sys.stdout = sys.stdout, sys.stderr        # nothing else may write among the answers
    cv2.setNumThreads(1)
    from pathlib import Path
    from PySide6.QtWidgets import QApplication
    from subtitld.modules import config, session
    from subtitld.modules.segment import Subtitle
    app = QApplication([sys.argv[0]])               # noqa: F841 (kept while it draws)
    session.PATH_SUBTITLD_USER_CACHE = Path(work) / 'cache'
    session.CONFIG = config.Config(Path(work) / 'look.config')
    session.SUBTITLE = Subtitle(segments=[])
    session.VIDEO = {'framerate': 25.0, 'width': 1920, 'height': H}
    film = stage = None
    for row in sys.stdin:
        job = json.loads(row)
        answer = {'id': job['id'], 'look': None}
        try:
            if film is None or film[0] != job['path']:
                film = (job['path'], Film(job['path']))
                if stage is not None:
                    stage.close()
                stage = _Stage(film[1].width)
            film[1].kept.clear()
            share = H / float(job['size'][1])
            lines = [dict(line, box=[value * share for value in line['box']]) for line in job['lines']]
            made = copy(film[1], lines, job['start'], job['end'], stage, job['first'], job['last'])
            if made is not None:
                look, drawn, seen = made
                answer['look'] = _jsoned(look)
                answer['picture'] = os.path.join(work, f"{job['id']}.png")
                back = _without(film[1], seen, job)
                alpha = drawn[..., 3:4]
                over = (back * (1 - alpha) + drawn[..., :3] * 255 * alpha).clip(0, 255).astype(np.uint8)
                cv2.imencode('.png', over[..., ::-1], [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tofile(answer['picture'])
        except Exception as error:
            log.warning('a title could not be copied: %s', error, exc_info=True)
            answer = {'id': job['id'], 'look': None}
        out.write(json.dumps(answer) + '\n')
        out.flush()
    if stage is not None:
        stage.close()
    return 0


def _without(film, seen, job):
    """The frame as it is without the title: one from before or after it, when the shot is the same, or its letters painted over."""
    hard = np.zeros((H, seen['width']), bool)
    for line in seen['lines']:
        x0, y0, x1, y1 = line['ink']
        hard[y0:y1, x0:x1] |= line['matte'] > 0.12
    inks = [line['ink'] for line in seen['lines']]
    area = [min(i[0] for i in inks), min(i[1] for i in inks), max(i[2] for i in inks), max(i[3] for i in inks)]
    pairs = _pairs(film, job['start'], job['end'], job['first'], job['last'], hard, area, float(np.median([line['tall'] for line in seen['lines']])), seen['middle'])
    if pairs:
        # Of the very same moment of the picture only: one that has moved
        # on, or was still fading in, would not be told from a poor copy.
        away = ~_grown(hard, 61)
        away[::2] = False
        if seen['box']:
            box = seen['box']
            away[max(0, int(box['y']) - 8):int(box['y'] + box['h']) + 8, max(0, int(box['x']) - 70):int(box['x'] + box['w']) + 8] = False
        gone = pairs[0][1].astype(np.float32)
        if away.sum() < 1000 or np.percentile(np.abs(gone[away] - seen['middle'][away]).max(-1), 85) < 24:
            return gone
    by = 9 + (2 * int(seen['outline'][0]) if seen['outline'] else 0)
    return cv2.inpaint(seen['middle'].clip(0, 255).astype(np.uint8), _grown(hard, by).astype(np.uint8), 5, cv2.INPAINT_TELEA).astype(np.float32)


# --- from the window --------------------------------------------------------------

def available():
    """Whether titles can be copied here: they are drawn to be compared."""
    from subtitld.interface import subtitle_renderer
    return subtitle_renderer.available()


class _Helper(QObject):
    """One helper process, with one title at a time."""

    answered = Signal(object, object, object)       # itself, the title's number (None: forgotten), its look or None

    def __init__(self, folder, parent):
        super().__init__(parent)
        self.folder, self.job, self.buffer, self.process = folder, None, b'', None
        self.late = QTimer(self)
        self.late.setSingleShot(True)
        self.late.setInterval(int(LONGEST * 1000))
        self.late.timeout.connect(lambda: self.process is not None and self.process.kill())

    def _start(self):
        from subtitld.interface import subtitle_renderer
        os.makedirs(self.folder, exist_ok=True)
        arguments = [WORKER_FLAG, self.folder]
        self.process = QProcess(self)
        self.process.setProcessEnvironment(subtitle_renderer.worker_environment())
        self.process.setProcessChannelMode(QProcess.ForwardedErrorChannel)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._gone)
        self.process.errorOccurred.connect(lambda error: error == QProcess.FailedToStart and self._gone())
        self.process.start(sys.executable, arguments if getattr(sys, 'frozen', False) else ['-m', 'subtitld'] + arguments)

    def give(self, job):
        self.job = job
        if self.process is None:
            self._start()
        self.process.write(json.dumps(job).encode('utf-8') + b'\n')
        self.late.start()

    def _read(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        while b'\n' in self.buffer:
            row, self.buffer = self.buffer.split(b'\n', 1)
            try:
                answer = json.loads(row)
            except ValueError:
                continue
            look = answer.get('look')
            if look:
                look['text'] = look['lines'][0]['text']
                look['family'] = look['lines'][0]['family']
                look['picture'] = QImage(answer.get('picture', ''))
                try:
                    os.remove(answer.get('picture', ''))
                except OSError:
                    pass
            self._done(look)

    def _gone(self, *_how):
        process, self.process, self.buffer = self.process, None, b''
        if process is not None:
            process.deleteLater()
        self._done(None)

    def _done(self, look):
        self.late.stop()
        job, self.job = self.job, None
        if job is not None:
            self.answered.emit(self, job['id'], look)

    def stop(self):
        self.late.stop()
        self.job = None
        process, self.process = self.process, None
        if process is not None:
            process.blockSignals(True)
            process.closeWriteChannel()
            process.kill()
            process.waitForFinished(3000)
            process.deleteLater()


class Copier(QObject):
    """Titles copied in the background: `ask` for each, `made` tells its
    look (look['picture'] the copy in its frame), or None when it could not be."""

    made = Signal(int, object)

    def __init__(self, path, size, rate, parent=None):
        super().__init__(parent)
        from subtitld.modules import session
        self.path, self.size, self.rate = str(path), [int(value) for value in size], float(rate)
        os.makedirs(session.PATH_TEMP, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix='subtitld_title_looks_', dir=session.PATH_TEMP, ignore_cleanup_errors=True)
        self.queue, self.helpers, self.free = [], [], []
        self.most = max(1, min(4, (os.cpu_count() or 2) // 4))

    def ask(self, number, found):
        """Copy the title `found` (screen_titles.Found), known as `number`."""
        lines = [{'text': line.text, 'box': [float(value) for value in line.box]} for line in found.lines]
        # The time all its lines are there: one may come a little later.
        start, end = max(line.start for line in found.lines), min(line.end for line in found.lines)
        if end - start < 6:
            start, end = found.start, found.end
        self.queue.append({'id': number, 'path': self.path, 'size': self.size, 'start': int(start), 'end': int(end), 'lines': lines,
                           'first': int(found.start), 'last': int(found.end)})
        self._next()

    def forget(self, number):
        """This one is no longer wanted; one being made is made, and not told."""
        self.queue = [job for job in self.queue if job['id'] != number]
        for helper in self.helpers:
            if helper.job and helper.job['id'] == number:
                helper.job = {**helper.job, 'id': None}

    def _next(self):
        while self.queue:
            if not self.free:
                if len(self.helpers) >= self.most:
                    return
                helper = _Helper(os.path.join(self.folder.name, str(len(self.helpers))), self)
                helper.answered.connect(self._answered)
                self.helpers.append(helper)
                self.free.append(helper)
            self.free.pop().give(self.queue.pop(0))

    def _answered(self, helper, number, look):
        self.free.append(helper)
        if number is not None:
            self.made.emit(number, look)
        self._next()

    def stop(self):
        self.queue.clear()
        for helper in self.helpers:
            helper.stop()
        self.helpers.clear()
        self.free.clear()
        self.folder.cleanup()
