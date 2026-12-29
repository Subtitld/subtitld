"""The closest font of this computer to letters seen in a picture, the words
they say known (SCREEN_TEXT_TITLES_PLAN.md).

`faces()` is every font face that could have written them; `match()` draws
the words in each and compares them with the letters: all of them small
first, then the best again larger, a little smaller and bigger too. It tells
the closest font there is here, not the name of the one in the picture.

Letters are drawn from their outlines, set one by one at the font's own
steps, so a spacing between them can be found too. Scripts whose letters
join or change by their neighbours (Arabic, the Indic ones) are drawn as a
whole, at the font's own spacing.

Fonts are asked of Qt (a QGuiApplication is needed). Called from the helper
process of modules.title_from_look, which keeps what is read of the fonts.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPainterPath, QRawFont, QTransform)

EM = 1000                       # pixels the outlines are read at
SMALL, LARGE = 22, 56           # pixels tall the letters are compared at
FINAL = 24                      # looked at part by part in the end
KEPT = 60                       # faces compared again, larger
WEIGHTS = (100, 200, 300, 400, 500, 600, 700, 800, 900)
SPACING = (-0.06, 0.32)         # least and most between letters, of the font's size
SLANTED = 0.04                  # how much better an italic has to fit: a font not installed is as like one as the other
ROOM = 6                        # pixels kept around the letters
WIDEST = 1500
# Widths and sizes a design can only ask for by the family's name.
_OTHER_WIDTHS = re.compile(r'condensed|narrow|compressed|expanded|extended|wide|caption|display|subhead|poster', re.I)


@dataclass(frozen=True)
class Face:
    family: str
    style: str                  # Qt's name of it in its family
    weight: int                 # CSS's: 400, 700
    italic: bool


@lru_cache(1)
def faces():
    """Every face a design can ask for by family, weight and slant."""
    found, seen = [], set()
    for family in QFontDatabase.families():
        if QFontDatabase.isPrivateFamily(family) or not QFontDatabase.isSmoothlyScalable(family) or family.startswith(('.', '@')) \
                or '[' in family:       # Qt's way to tell two of one name apart, which no design can ask for
            continue
        styles = QFontDatabase.styles(family)
        plain = [style for style in styles if not _OTHER_WIDTHS.search(style)]
        for style in plain or styles:
            weight = min(WEIGHTS, key=lambda one: abs(one - QFontDatabase.weight(family, style)))
            one = Face(family, style, weight, QFontDatabase.italic(family, style))
            if (one.family, one.weight, one.italic) not in seen:
                seen.add((one.family, one.weight, one.italic))
                found.append(one)
    return found


@lru_cache(4096)
def _font(face):
    font = QFontDatabase.font(face.family, face.style, 12)
    font.setPixelSize(EM)
    font.setHintingPreference(QFont.PreferNoHinting)
    font.setStyleStrategy(QFont.NoFontMerging)
    return font, QRawFont.fromFont(font), QFontMetricsF(font)


def joins(text):
    """Whether the letters of `text` cannot be set one by one."""
    return any(unicodedata.bidirectional(letter) in ('R', 'AL', 'AN') or unicodedata.combining(letter)
               or 0x0900 <= ord(letter) <= 0x0DFF or 0x0E00 <= ord(letter) <= 0x0EFF for letter in text)


@lru_cache(8192)
def _outline(face, letter):
    _font_, raw, _metrics = _font(face)
    numbers = raw.glyphIndexesForString(letter)
    return raw.pathForGlyph(numbers[0]) if numbers else QPainterPath()


@lru_cache(16384)
def shape(face, text):
    """(paths, [where each starts], left, top, right, bottom of the ink) of
    `text` at EM pixels on a baseline at 0, or None when the face lacks a letter."""
    font, raw, metrics = _font(face)
    if not raw.isValid() or any(not raw.supportsCharacter(ord(letter)) for letter in text if not letter.isspace()):
        return None
    if joins(text):
        path = QPainterPath()
        path.addText(QPointF(0, 0), font, text)
        paths, places = [path], [0.0]
    else:
        paths = [_outline(face, letter) for letter in text]
        places = [metrics.horizontalAdvance(text[:number + 1]) - metrics.horizontalAdvance(letter)
                  for number, letter in enumerate(text)]
    boxes = [(path.boundingRect(), at) for path, at in zip(paths, places) if not path.isEmpty()]
    if not boxes:
        return None
    return (paths, places, min(box.left() + at for box, at in boxes), min(box.top() for box, _at in boxes),
            max(box.right() + at for box, at in boxes), max(box.bottom() for box, _at in boxes))


def baseline(face, size):
    """How far under the top of a line as tall as the font's size its baseline is."""
    metrics = _font(face)[2]
    tall = metrics.ascent() + metrics.descent()
    return size * ((EM - tall) / 2 + metrics.ascent()) / EM


def write(face, text, high, wide, spaced, more=1.0):
    """`text` in `face`, its ink `wide` pixels wide: at the font's own
    spacing (its size found from the width, known better than the height),
    or `spaced`, its ink `high` tall (times `more`) and the spacing what is
    left. (picture, font size, spacing in em), or None when it cannot be."""
    known = shape(face, text)
    if known is None:
        return None
    paths, places, left, top, right, bottom = known
    if bottom - top < 0.08 * EM or right <= left:
        return None
    if spaced:
        if len(paths) < 2:
            return None
        size = EM * high / (bottom - top) * more
        spacing = (wide - (right - left) * size / EM) / (len(paths) - 1)
        if not SPACING[0] * size <= spacing <= SPACING[1] * size:
            return None
    else:
        size, spacing = EM * wide / (right - left), 0.0
        if abs(size * (bottom - top) / EM / high - 1) > 0.07:
            return None
    if not 6 < size < 400:
        return None
    share = size / EM
    width, height = int(wide) + 2 * ROOM, int(high * 1.08) + 2 * ROOM
    image = QImage(width, height, QImage.Format_Grayscale8)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(Qt.white)
    for number, (path, at) in enumerate(zip(paths, places)):
        if not path.isEmpty():
            painter.setTransform(QTransform(share, 0, 0, share, ROOM + (at - left) * share + number * spacing, ROOM - top * share))
            painter.drawPath(path)
    painter.end()
    row = image.bytesPerLine()
    picture = np.frombuffer(image.constBits(), np.uint8, row * height).reshape(height, row)[:, :width]
    return picture.astype(np.float32), size, spacing / size


def alike(seen, drawn):
    """How alike two pictures of letters are, 0 to 1, a few pixels of play allowed."""
    pad = 3
    h = max(seen.shape[0], drawn.shape[0]) + 2 * pad
    w = max(seen.shape[1], drawn.shape[1]) + 2 * pad
    big = np.zeros((h, w), np.float32)
    big[pad:pad + seen.shape[0], pad:pad + seen.shape[1]] = seen
    small = np.zeros((h - 2 * pad, w - 2 * pad), np.float32)
    small[:drawn.shape[0], :drawn.shape[1]] = drawn
    return float(cv2.minMaxLoc(cv2.matchTemplate(big, small, cv2.TM_CCORR_NORMED))[1])


def _seen(matte, tall):
    """The letters `tall` pixels tall: (picture, high, wide, how soft to draw against it)."""
    h, w = matte.shape
    high, wide = tall, max(2, round(w * tall / h))
    if wide > WIDEST:
        high = max(16, int(high * WIDEST / wide))
        wide = round(w * high / h)
    picture = cv2.resize(matte.astype(np.float32), (wide, high), interpolation=cv2.INTER_AREA if h > high else cv2.INTER_CUBIC)
    picture = cv2.copyMakeBorder(picture.clip(0, 1) * 255, ROOM, ROOM, ROOM, ROOM, cv2.BORDER_CONSTANT)
    return cv2.GaussianBlur(picture, (0, 0), 0.5), high, wide, 0.7 * max(1.0, high / h)


def _score(face, text, seen, high, wide, soft, sizes):
    best = (0.0, 0.0, 0.0)
    for spaced, more in [(False, 1.0)] + [(True, more) for more in sizes]:
        if spaced and best[0] and len(sizes) == 1:
            break                                       # small, its own spacing fits: enough to be looked at again
        made = write(face, text, high, wide, spaced, more)
        if made is None:
            continue
        # At the font's own spacing first: a spacing has to be worth it.
        like = alike(seen, cv2.GaussianBlur(made[0], (0, 0), soft)) - (0.004 if spaced else 0)
        if like > best[0]:
            best = (like, made[1] / high, made[2])
    return best


def _by_parts(seen, drawn):
    """How alike two pictures of a line are when its parts are looked at one
    by one, each with a little play: a font a little wider or narrower drifts
    off along a long line, though every letter is its own."""
    high, wide = seen.shape
    drawn = cv2.copyMakeBorder(drawn, 0, max(0, high - drawn.shape[0]), 0, max(0, wide - drawn.shape[1]), cv2.BORDER_CONSTANT)[:high, :wide]
    count = max(1, round(wide / (1.6 * high)))
    play, total, weight = max(3, high // 9), 0.0, 0.0
    around = cv2.copyMakeBorder(drawn, 2, 2, play, play, cv2.BORDER_CONSTANT)
    for part in range(count):
        a, b = wide * part // count, wide * (part + 1) // count
        piece = seen[:, a:b]
        ink = float(piece.sum())
        if ink < 1:
            continue
        there = around[:, a:b + 2 * play]
        total += ink * float(cv2.minMaxLoc(cv2.matchTemplate(there, piece, cv2.TM_CCORR_NORMED))[1])
        weight += ink
    return total / weight if weight else 0.0


def match(text, matte, among=None, kept=KEPT):
    """[(likeness 0..1, Face, font size / height of the ink, spacing in em)],
    the best first, for the letters `matte` (0..1, cut to its ink) that say `text`."""
    text = ' '.join(text.split())
    chosen = list(faces() if among is None else among)
    for tall, sizes in ((SMALL, (1.0,)), (LARGE, (0.96, 0.98, 1.0, 1.02, 1.04))):
        seen, high, wide, soft = _seen(matte, tall)
        scored = []
        for face in chosen:
            like, size, spacing = _score(face, text, seen, high, wide, soft, sizes)
            if like > 0:
                scored.append((like - (SLANTED if face.italic else 0), face, size, spacing))
        scored.sort(key=lambda one: -one[0])
        chosen = [one[1] for one in scored[:kept]]
    # The best of them once more, part by part.
    again = []
    for like, face, size, spacing in scored[:FINAL]:
        made = write(face, text, high, wide, spacing != 0, size * high * (shape(face, text)[5] - shape(face, text)[3]) / EM / high)
        if made is None:
            again.append((like, face, size, spacing))
            continue
        parts = _by_parts(seen, cv2.GaussianBlur(made[0], (0, 0), soft)) - (SLANTED if face.italic else 0)
        again.append(((like + parts) / 2, face, size, spacing))
    return sorted(again, key=lambda one: -one[0]) + [(min(one[0], again[-1][0]), *one[1:]) for one in scored[FINAL:]]


def plain_faces():
    """A few plain faces of different kinds, to tell letters from what is not."""
    wanted = (('Liberation Sans', 700), ('Liberation Sans', 400), ('Liberation Serif', 700), ('Liberation Sans Narrow', 700),
              ('Arial', 700), ('Arial', 400), ('Times New Roman', 700), ('Montserrat', 600), ('DejaVu Sans', 700),
              ('Noto Sans', 400), ('Helvetica', 700), ('Georgia', 400))
    known = {(face.family, face.weight): face for face in faces() if not face.italic}
    found = [known[one] for one in wanted if one in known][:5]
    return found or [face for face in faces() if not face.italic and face.weight in (400, 700)][:5]
