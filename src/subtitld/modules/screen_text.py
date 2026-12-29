"""Text on screen, read off a video's frames into timed subtitles.

Subtitles, titles, credits and signs burned into the picture: the
"On-screen text" engine of the Transcription panel scans the whole of every
frame for them (no region to pick) and makes a cue of each, placed in one
of the nine places where it was on the picture and, when it moved, keyed
to follow it. OpenCV finds the text (`Detector`), an add-on serving
`ocr.recognize` (Tesseract, PP-OCRv5) reads it, as it reads picture
subtitles (modules.picture_ocr).

`ScanJob` runs it off the main thread:

1. FFmpeg decodes the video, frame after frame (`scan`, in a thread,
   0-70 %). A few frames a second are looked at; one that barely differs
   from the last looked at is taken as it; while a line moves or fades,
   every frame is, so its path is smooth. Each frame looked at is searched
   for lines of text, and each line is followed from frame to frame (`Line`)
   by where it should be by now (its last place plus its speed, so
   scrolling credits and sliding titles stay one line) and by how it looks
   (a small grey thumbnail of it), so a line is read once, not
   once a frame. Its first and last frames are found exactly from the
   frames between those looked at, kept for that, and moved to a shot
   change a frame or two away.
2. The sharpest look at each line, cut out and set upright, is written as
   a grayscale PGM, dark text on light, as picture_subtitles.pgm writes
   pictures; the OCR add-on reads them all in one go (70-95 %), and those
   read with little confidence once more, the other way round (95-100 %).
3. Lines that stand together for the same time (and move together) are
   one cue, read top to bottom (`group`); a cue that only goes on after a
   moment out of sight, saying the same, is joined to the one before it
   (`cues`).

Where a cue sits: the picture is cut 3 by 3, and the cell its text's
middle is in on its first frame is its place (keypad numbers: 7 8 9 top,
4 5 6 middle, 1 2 3 bottom), its margins where the text really was
(`places_only` keeps just the nine places). Text that moves or grows by
more than MOVE_SHARE of the picture over the cue is given a 'tracking'
(modules.tracking) made from the boxes followed, tracker 'screen-text',
the cue's first frame its reference, linked to its x and y offset
(modules.appearance) on top of the first frame's margins (and to the scale
when it grows), so it moves as the text did and can be relinked or baked
like any other track. With `fades`, a line's
contrast with what is around it gives keys on the opacity where it fades
in or out.

With `remove` (the id of a video.patch effect that works on a selection,
modules.video_layer_effects: the removal add-ons), each cue also gets a
video layer over its time with that effect, its region the text's box and
a little around it (REMOVE_PAD), tracked like the cue when the text moves:
the text is taken out of the picture where the cue now says it.

The detector is PP-OCRv3's (DB, `cv2.dnn_TextDetectionModel_DB`, the model
in subtitld/models); where OpenCV cannot run it, `ClassicDetector` finds
lines as rows of stroke-like blobs (MSER) with sharp edges. Without OpenCV
there is no scanning at all (`available`).
"""

import collections
import difflib
import logging
import math
import os
import pathlib
import shutil
import subprocess
import tempfile

import numpy as np

try:
    import cv2
except Exception:  # optional: not packaged on some platforms
    cv2 = None

from PySide6.QtCore import QObject, QThread, Signal, Slot

from subtitld.modules import appearance, markup, position, session, tracking

log = logging.getLogger(__name__)

TRACKER = 'screen-text'
MODEL_PATH = pathlib.Path(__file__).parent.parent / 'models' / 'text_detection_ppocrv3_2023may.onnx'

# A box turned less than this many degrees is level: the detector's boxes
# of level text lean a degree or two now and then.
LEVEL_DEGREES = 3.0
# Frames looked at a second while nothing moves or fades.
SAMPLE_RATE = 4.0
# The longer side frames are searched for text at: lines 12 pixels tall in
# 1080p are found, at about 60 ms a frame on one CPU core.
DETECT_SIDE = 960
# The longer side frames are decoded at, and lines cut out at for reading.
DECODE_SIDE = 1920
# A frame whose every patch of the picture (1/16 of it a side, in a
# thumbnail) differs from the last one looked at by less than this, on
# average in grey levels, is taken as that frame.
STILL_LEVEL = 3.0
# A line that moves this many pixels a frame (of the frame decoded) moves.
MOVING_SPEED = 0.4
# Less than this (pixels) is how much a box found again jitters, not a move.
MOVED_PIXELS = 3.0
# A line showing this much more or less strongly a frame fades (a fade
# over 4 seconds or less at 25 frames a second).
FADING_SHARE = 0.01
FADING_LEAST = 0.03                    # less is a video's noise
# A line not found for this long is gone.
LOST_SECONDS = 0.4
# How alike two looks at a line are (a correlation of their thumbnails, 0
# to 1) for them to be the same line; the same text a moment later is 0.75
# and more, another text 0.35 or less.
SAME_LOOK = 0.55
# How alike a frame's patch must be to a line's (normalised correlation)
# for the line to be in that frame, finding its first and last frames.
PRESENT_LOOK = 0.5
THUMB_SIZE = (64, 16)
# A cue starting or ending this many frames from a shot change starts or
# ends there.
SNAP_FRAMES = 3
# Lines starting and ending within this of each other may be one cue.
TOGETHER_SECONDS = 0.25
# A cue that moves or grows by more than this share of the picture follows
# its text.
MOVE_SHARE = 0.01
GROW_SHARE = 0.1
# Neighbouring cues this close in time that read alike are one.
JOIN_SECONDS = 0.6
JOIN_LIKENESS = 0.8
# With fades, the looks of a line's first and last this many seconds are
# kept, to see it fade; the levels between these shares of full are the
# fade's straight line.
FADE_SECONDS = 4.0
FADE_FIT = (0.08, 0.92)
# A fade is taken to begin at most this many frames before the line was
# found (or end after it was lost).
FADE_REACH = 12
# A line that starts or ends showing less strongly than this (1 as at its
# sharpest) fades.
FAINT_STRENGTH = 0.6
# Lines read as this tall (pixels) at least, at most.
READ_HEIGHT = (48, 120)
RETRY_BELOW = 0.6

DEFAULT_OPTIONS = {'min_duration': 0.3, 'min_confidence': 0.4, 'follow_motion': True, 'fades': False,
                   'places_only': False, 'remove': '',
                   # Titles told from subtitles, for the review to show, and
                   # their look copied (modules.screen_titles).
                   'titles': False, 'copy_look': True}
# Around the text a removal layer takes out, a share of the text's height
# each side: its outline, its shadow, a little of its box.
REMOVE_PAD = 0.35


class Unavailable(Exception):
    """Text cannot be found on screen here; the message says why."""


def available():
    """Whether frames can be searched for text here (OpenCV is there)."""
    return cv2 is not None


# --------------------------------------------------------------------------- #
# Finding text                                                                #
# --------------------------------------------------------------------------- #
class Box(tuple):
    """(cx, cy, w, h, angle, confidence): a line's box, its middle, its
    size along and across the text and its turn in degrees, in pixels of the
    frame decoded."""
    __slots__ = ()

    cx = property(lambda self: self[0])
    cy = property(lambda self: self[1])
    w = property(lambda self: self[2])
    h = property(lambda self: self[3])
    angle = property(lambda self: self[4])
    confidence = property(lambda self: self[5])

    def bounds(self):
        """(x0, y0, x1, y1) of the box, upright, about its middle."""
        turn = math.radians(self.angle)
        c, s = abs(math.cos(turn)), abs(math.sin(turn))
        half_w = (self.w * c + self.h * s) / 2
        half_h = (self.w * s + self.h * c) / 2
        return self.cx - half_w, self.cy - half_h, self.cx + half_w, self.cy + half_h

    def moved(self, dx, dy):
        return Box((self.cx + dx, self.cy + dy) + tuple(self[2:]))


def _box(rect, confidence, scale=(1.0, 1.0)):
    """A Box from OpenCV's rotated rect ((cx, cy), (w, h), angle), found on a
    frame `scale` (across, down) times the size of the one decoded."""
    (cx, cy), (w, h), angle = rect
    if w < h:                                  # OpenCV may give it standing up
        w, h, angle = h, w, angle + 90.0
    angle = ((angle + 90.0) % 180.0) - 90.0    # along the text, -90 to 90
    if abs(angle) < LEVEL_DEGREES:
        angle = 0.0
    sx, sy = scale
    return Box((cx / sx, cy / sy, w / sx, h / sy, float(angle), float(confidence)))


def _detect_size(width, height, side=DETECT_SIDE):
    """(width, height) a frame is searched at: at most `side` on its longer
    side, in multiples of 32, as the model needs."""
    share = min(1.0, side / float(max(width, height)))
    return max(32, int(round(width * share / 32)) * 32), max(32, int(round(height * share / 32)) * 32)


class DBDetector:
    """Lines of text in frames, by PP-OCRv3's detector (DB). Raises
    Unavailable when OpenCV cannot run it."""

    name = 'ppocr-db'

    def __init__(self):
        if cv2 is None or not hasattr(cv2, 'dnn_TextDetectionModel_DB'):
            raise Unavailable('OpenCV has no text detection model here')
        try:
            model = MODEL_PATH.read_bytes()
        except OSError as error:
            raise Unavailable(f'its model is missing ({error})')
        try:
            # The bytes, not the path: a non-ASCII install path never reaches
            # OpenCV's loader (as modules.face_detection reads YuNet).
            net = cv2.dnn.readNetFromONNX(np.frombuffer(model, np.uint8))
            self._model = cv2.dnn_TextDetectionModel_DB(net)
            self._model.setBinaryThreshold(0.3)
            self._model.setPolygonThreshold(0.5)
            self._model.setUnclipRatio(2.0)
            self._model.setMaxCandidates(200)
            self._model.setInputMean((123.675, 116.28, 103.53))
            self._model.setInputScale(1.0 / 255.0 / np.array([0.229, 0.224, 0.225]))
            self._size = None
            # OpenCV before 4.8 loads such models but fails on a first frame.
            self.detect(np.zeros((64, 64, 3), np.uint8))
        except Unavailable:
            raise
        except Exception as error:
            raise Unavailable(f'OpenCV {getattr(cv2, "__version__", "")} cannot run the text model ({error})')

    def detect(self, bgr):
        height, width = bgr.shape[:2]
        size = _detect_size(width, height)
        if size != self._size:
            self._model.setInputSize(size)
            self._size = size
        small = cv2.resize(bgr, size, interpolation=cv2.INTER_AREA)
        rects, confidences = self._model.detectTextRectangles(small)
        # The frame was squeezed to multiples of 32 a little unevenly: back
        # to the frame's own pixels axis by axis.
        scale = size[0] / float(width), size[1] / float(height)
        return join_words([_box(rect, confidence, scale) for rect, confidence in zip(rects, confidences)])


class ClassicDetector:
    """Lines of text without a neural network: the strong, close-set edges
    letters make (a morphological gradient, the outline of a subtitle or
    the edge of its box), joined along rows, kept where they hold two or
    more stroke-like blobs (MSER regions) of a letter's size."""

    name = 'mser'

    def __init__(self):
        if cv2 is None:
            raise Unavailable('OpenCV is not installed on this platform')
        self._mser = cv2.MSER_create(3, 20, 8000, 0.5, 0.1)

    def detect(self, bgr):
        height, width = bgr.shape[:2]
        share = min(1.0, DETECT_SIDE / float(max(width, height)))
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        if share < 1.0:
            gray = cv2.resize(gray, (int(width * share), int(height * share)), interpolation=cv2.INTER_AREA)
        h, w = gray.shape
        gradient = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
        _, edges = cv2.threshold(gradient, 60, 255, cv2.THRESH_BINARY)
        across = max(5, int(round(w * 0.012)))
        joined = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (across, 3)))
        joined = cv2.morphologyEx(joined, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
        contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # OpenCV's MSER finds both dark and light regions in one go.
        _regions, boxes = self._mser.detectRegions(gray)
        blobs = [(x + bw / 2, y + bh / 2, bh) for x, y, bw, bh in boxes
                 if 5 <= bh <= h * 0.2 and bw <= bh * 2.5 and bw * 10 >= bh]
        blobs = np.array(blobs, np.float32).reshape(-1, 3)
        found = []
        for x, y, bw, bh, _ in _rows_of([cv2.boundingRect(contour) for contour in contours]):
            if bh < 8 or bh > h * 0.25 or bw < bh * 1.5:
                continue
            filled = np.count_nonzero(edges[y:y + bh, x:x + bw]) / float(bw * bh)
            if not 0.12 <= filled <= 0.8:
                continue
            inside = blobs[(blobs[:, 0] >= x) & (blobs[:, 0] <= x + bw) & (blobs[:, 1] >= y) & (blobs[:, 1] <= y + bh)
                           & (blobs[:, 2] >= bh * 0.3)]
            if len(inside) < 2:
                continue
            pad = bh * 0.15
            rect = ((x + bw / 2, y + bh / 2), (bw + 2 * pad, bh + 2 * pad), 0.0)
            found.append(_box(rect, min(1.0, 0.5 + filled), (share, share)))
        return join_words(found)


def join_words(boxes):
    """Boxes of words side by side on a row, less than a letter's height
    apart, joined into one box of their line, so a line found one frame as
    a whole and the next as its words is the same line; slivers dropped. A
    turned box is kept as it is."""
    level = [box for box in boxes if box.angle == 0.0]
    turned = [box for box in boxes if box.angle != 0.0]
    rects = [(int(round(box.cx - box.w / 2)), int(round(box.cy - box.h / 2)), int(round(box.w)), int(round(box.h)),
              box.confidence) for box in level]
    out = []
    for x, y, w, h, confidence in _rows_of(rects):
        out.append(Box((x + w / 2.0, y + h / 2.0, float(w), float(h), 0.0, confidence)))
    kept = [box for box in out + turned if box.h >= 6 and box.w >= box.h * 0.9]
    return [box for box in kept if not any(other is not box and other.w * other.h > box.w * box.h
                                           and _inside(box, other) > 0.6 for other in kept)]


def _inside(box, other):
    """How much of `box` lies inside `other` (upright bounds), 0 to 1."""
    ax0, ay0, ax1, ay1 = box.bounds()
    bx0, by0, bx1, by1 = other.bounds()
    w, h = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
    area = (ax1 - ax0) * (ay1 - ay0)
    return w * h / area if w > 0 and h > 0 and area > 0 else 0.0


def _rows_of(rects):
    """Rectangles (x, y, w, h[, confidence]) of words joined into lines:
    side by side on one row, less than a letter's height apart (the
    confidence of a line the least of its words')."""
    rects = sorted((list(rect) + [1.0] * (5 - len(rect)) for rect in rects if rect[3] >= 6),
                   key=lambda rect: rect[0])
    joined = True
    while joined:
        joined = False
        out = []
        for rect in rects:
            for other in out:
                overlap = min(rect[1] + rect[3], other[1] + other[3]) - max(rect[1], other[1])
                gap = max(rect[0] - (other[0] + other[2]), other[0] - (rect[0] + rect[2]))
                if overlap > 0.5 * min(rect[3], other[3]) and gap < 0.9 * max(rect[3], other[3]) \
                        and 0.5 <= rect[3] / float(other[3]) <= 2.0:
                    x0, y0 = min(rect[0], other[0]), min(rect[1], other[1])
                    x1, y1 = max(rect[0] + rect[2], other[0] + other[2]), max(rect[1] + rect[3], other[1] + other[3])
                    other[:] = [x0, y0, x1 - x0, y1 - y0, min(rect[4], other[4])]
                    joined = True
                    break
            else:
                out.append(rect)
        rects = sorted(out, key=lambda rect: rect[0])
    return [tuple(rect) for rect in rects]


# Why the network cannot run here, once a first attempt found out.
_db_unavailable = None


def detector():
    """The best detector that runs here: PP-OCRv3's, else the classic one."""
    global _db_unavailable
    if _db_unavailable is None:
        try:
            return DBDetector()
        except Unavailable as error:
            _db_unavailable = str(error)
            log.warning('Text detection falls back to MSER: %s', _db_unavailable)
    return ClassicDetector()


# --------------------------------------------------------------------------- #
# Looking at a line                                                           #
# --------------------------------------------------------------------------- #
def upright(gray, box, pad=0.0):
    """The part of `gray` the box covers, turned upright, with `pad` times
    its height more around it."""
    w, h = box.w + 2 * pad * box.h, box.h + 2 * pad * box.h
    w, h = max(2, int(round(w))), max(2, int(round(h)))
    if box.angle == 0.0:
        x0, y0 = int(round(box.cx - w / 2)), int(round(box.cy - h / 2))
        x1, y1 = x0 + w, y0 + h
        rows, cols = gray.shape[:2]
        if x0 >= 0 and y0 >= 0 and x1 <= cols and y1 <= rows:
            return gray[y0:y1, x0:x1].copy()
        cut = np.zeros((h, w), gray.dtype)
        cut[:] = int(np.median(gray))
        sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(cols, x1), min(rows, y1)
        if sx1 > sx0 and sy1 > sy0:
            cut[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = gray[sy0:sy1, sx0:sx1]
        return cut
    matrix = cv2.getRotationMatrix2D((box.cx, box.cy), box.angle, 1.0)
    matrix[0, 2] += w / 2 - box.cx
    matrix[1, 2] += h / 2 - box.cy
    return cv2.warpAffine(gray, matrix, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def thumbnail(cut):
    """A line's look: its cut-out shrunk to THUMB_SIZE, in grey levels.

    Grey, not black and white: an outlined line over a gradient flips
    between classes when cut at an Otsu threshold from one frame to the
    next (the same line scored 0.54 against itself), while the grey
    thumbnails of one line stay above 0.75 and those of different texts
    below 0.35."""
    return cv2.resize(cut, THUMB_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)


def likeness(a, b):
    """How alike two looks are: the correlation of their thumbnails, 0 to
    1, the same whichever way round each is light and dark."""
    a, b = a - a.mean(), b - b.mean()
    norm = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    if norm <= 1e-9:
        return 0.0
    return abs(float((a * b).sum()) / norm)


def strength(look, reference):
    """How strongly `look` shows the pattern of `reference` (thumbnails):
    1 as strongly, 0 not at all, the share a fade has reached. What is
    behind the text, uncorrelated with it, adds nothing."""
    look, reference = look.astype(np.float32), reference.astype(np.float32)
    a, b = look - look.mean(), reference - reference.mean()
    norm = float((b * b).sum())
    return abs(float((a * b).sum())) / norm if norm > 1e-9 else 0.0


def stroke_masks(cut):
    """(fill, ring) masks of a line's cut-out: the pixels inside its
    letters, and those just around them (an outline, or what is behind)."""
    _, binary = cv2.threshold(cut, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    letters = binary if _text_is_light(cut) else 255 - binary
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    fill = cv2.erode(letters, kernel) > 0
    ring = (cv2.dilate(letters, kernel, iterations=2) > 0) & ~(letters > 0)
    return fill, ring


def stroke_contrast(cut, masks, reference=None, search=3):
    """How far the letters of `cut` stand out from what is just around
    them (mean of the fill less mean of the ring), with `masks` of the
    `reference` cut it is first aligned to (`search` pixels each way). An
    outlined line fading over anything has this rise in step with its
    opacity, whatever is behind it."""
    fill, ring = masks
    if reference is not None and cut.shape == reference.shape and search:
        inner = reference[search:-search, search:-search]
        if inner.size and float(inner.std()) >= 1.0:
            _, _, _, at = cv2.minMaxLoc(cv2.matchTemplate(cut, inner, cv2.TM_CCOEFF_NORMED))
            dx, dy = at[0] - search, at[1] - search
            cut = np.roll(cut, (-dy, -dx), axis=(0, 1))
    values = cut.astype(np.float32)
    if not fill.any() or not ring.any():
        return 0.0
    return float(values[fill].mean() - values[ring].mean())


def sharpness(cut):
    return float(cv2.Laplacian(cut, cv2.CV_32F).var())


def contrast(cut):
    return float(cut.std())


def _patch(gray, box, grow=0):
    """(patch, x0, y0) of the upright bounds of `box` in `gray`, `grow`
    pixels more each side, kept on the frame; None when nothing is left."""
    x0, y0, x1, y1 = box.bounds()
    rows, cols = gray.shape[:2]
    x0, y0 = max(0, int(x0) - grow), max(0, int(y0) - grow)
    x1, y1 = min(cols, int(math.ceil(x1)) + grow), min(rows, int(math.ceil(y1)) + grow)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return gray[y0:y1, x0:x1], x0, y0


def present(gray, template, box, absent=None, search=6):
    """Whether the line whose patch on a frame it was found in is
    `template` is in `gray` where `box` says (searching `search` pixels
    around): the patch there correlates with it, and better than with
    `absent`, the same place on a frame it was not in, when there is one.
    A faint first look (a fade beginning) is mostly what is behind it, which
    alone would be taken for it."""
    found = _patch(gray, box, search)
    if found is None or template is None:
        return False
    patch = found[0]
    if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
        return False
    if float(template.std()) < 1.0:
        return False
    score = float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max())
    if score < PRESENT_LOOK:
        return False
    if absent is not None and absent.shape == template.shape and float(absent.std()) >= 1.0:
        return score > float(cv2.matchTemplate(patch, absent, cv2.TM_CCOEFF_NORMED).max())
    return True


def _absent(frames, frame, box, template):
    """The patch at `box` of the frame `frame`, one the line was not found
    in, when it is kept and as big as `template`."""
    gray = frames.get(frame)
    if gray is None or template is None:
        return None
    found = _patch(gray, box)
    return found[0] if found is not None and found[0].shape == template.shape else None


class Line:
    """A line of text followed from frame to frame."""

    def __init__(self, number, frame, box, gray, look, before, window=25, fades=False):
        self.number = number
        self.window = window                 # frames its speed is measured over
        self.looks = []                      # [frame, cx, cy, w, h, angle, confidence, contrast]
        # Its look at each look, cut at one size (its first box's, with some
        # room) whatever size of box was found, so how strongly it shows
        # can be told from one look to another.
        self.thumbs = []
        self.steady_size = (box.w * 1.2 + 4, box.h * 1.4 + 4)
        # With fades: (frame, cut) at that size of its looks of its first
        # and of its last FADE_SECONDS, and of its sharpest look.
        self.fades = fades
        self.fade_first = []
        self.fade_last = collections.deque(maxlen=max(4, int(FADE_SECONDS * window * 1.1)))
        self.best_steady = None
        # The same cut of the frame before it showed and of the first after
        # it went: what is behind it.
        self.behind = {'first': None, 'last': None}
        self.first = self.last = frame       # frames found first and last
        self.before = before                 # the frame looked at before it was found
        self.start = frame                   # frames it shows: start up to end, not included
        self.end = frame + 1
        self.velocity = (0.0, 0.0)           # pixels a frame
        self.thumb = None
        self.first_patch = None
        self.last_patch = None
        self.last_offset = (0.0, 0.0)
        self.best = None                     # (score, cut, frame)
        self.missing_since = None
        self.start_found = False
        self.closed = False
        self.see(frame, box, gray, look)
        self.first_patch = self.last_patch

    def see(self, frame, box, gray, look=None):
        """Found at `frame`, as `box`; `look` its (cut, thumbnail) when
        worked out already."""
        cut, thumb = look if look is not None else _look(gray, box)
        self.looks.append([frame, box.cx, box.cy, box.w, box.h, box.angle, box.confidence, contrast(cut)])
        self.thumbs.append(self.steady_thumb(gray, box))
        steady = None
        if self.fades:
            steady = upright(gray, Box((box.cx, box.cy) + self.steady_size + (box.angle, 1.0)))
            if frame - self.first <= FADE_SECONDS * self.window:
                self.fade_first.append((frame, steady))
            self.fade_last.append((frame, steady))
        self.last = frame
        self.end = frame + 1
        self.velocity = self._speed()
        self.thumb = thumb
        found = _patch(gray, box)
        if found is not None:
            # The patch, and where the box's middle is in it.
            self.last_patch = found[0].copy()
            self.last_offset = (box.cx - found[1], box.cy - found[2])
        rows, cols = gray.shape[:2]
        x0, y0, x1, y1 = box.bounds()
        inside = x0 >= 0 and y0 >= 0 and x1 <= cols and y1 <= rows
        score = sharpness(cut) * (1.0 if inside else 0.25) * box.confidence
        if self.best is None or score > self.best[0]:
            self.best = (score, cut, frame, len(self.thumbs) - 1)
            if steady is not None:
                self.best_steady = steady
        self.missing_since = None

    def stay(self, frame):
        """Taken to be where it was at `frame` (a frame like the last one
        looked at)."""
        last = list(self.looks[-1])
        last[0] = frame
        self.looks.append(last)
        self.thumbs.append(self.thumbs[-1])
        self.last = frame
        self.end = frame + 1
        self.missing_since = None

    def box(self):
        return Box(self.looks[-1][1:7])

    def predicted(self, frame):
        steps = frame - self.last
        return self.box().moved(self.velocity[0] * steps, self.velocity[1] * steps)

    def _speed(self):
        """Pixels a frame it moves, over its looks of about the last second:
        none while it moved less than a couple of pixels, which is how much
        a box found again jitters."""
        looks = [look for look in self.looks if look[0] >= self.last - self.window]
        if len(looks) < 2:
            looks = self.looks[-2:]
        if len(looks) < 2 or looks[-1][0] == looks[0][0]:
            return 0.0, 0.0
        dx, dy = looks[-1][1] - looks[0][1], looks[-1][2] - looks[0][2]
        if math.hypot(dx, dy) < MOVED_PIXELS:
            return 0.0, 0.0
        steps = float(looks[-1][0] - looks[0][0])
        return dx / steps, dy / steps

    def moving(self):
        return math.hypot(*self.velocity) >= MOVING_SPEED

    def fading(self):
        """Whether it showed more or less strongly at its last look than at
        the one before."""
        if len(self.thumbs) < 2:
            return False
        steps = max(1, self.looks[-1][0] - self.looks[-2][0])
        change = abs(strength(self.thumbs[-1], self.thumbs[-2]) - 1.0)
        return change > max(FADING_LEAST, FADING_SHARE * steps)

    def steady_thumb(self, gray, box):
        steady = upright(gray, Box((box.cx, box.cy) + self.steady_size + (box.angle, 1.0)))
        return cv2.resize(steady, THUMB_SIZE, interpolation=cv2.INTER_AREA)

    def fade_levels(self, which):
        """(frame, how strongly it shows, 1 as at its sharpest look) of its
        looks of its first ('first') or last ('last') FADE_SECONDS; none
        without fades."""
        if self.best_steady is None:
            return []
        masks = stroke_masks(self.best_steady)
        full = stroke_contrast(self.best_steady, masks)
        if abs(full) < 4.0:
            return []
        cuts = self.fade_first if which == 'first' else list(self.fade_last)
        # What is behind it may stand out from itself there a little too.
        behind = self.behind[which]
        empty = stroke_contrast(behind, masks, self.best_steady) if behind is not None else 0.0
        if abs(full - empty) < 4.0:
            return []
        return [(frame, (stroke_contrast(cut, masks, self.best_steady) - empty) / (full - empty))
                for frame, cut in cuts]

    def keep_behind(self, which, gray, box):
        if self.fades and gray is not None:
            self.behind[which] = upright(gray, Box((box.cx, box.cy) + self.steady_size + (box.angle, 1.0)))


def _look(gray, box):
    cut = upright(gray, box)
    return cut, thumbnail(cut)


# --------------------------------------------------------------------------- #
# Scanning                                                                    #
# --------------------------------------------------------------------------- #
def _still(small, previous):
    """Whether two thumbnails of frames are alike everywhere: no patch of
    them differs by STILL_LEVEL grey levels on average."""
    if previous is None or previous.shape != small.shape:
        return False
    difference = cv2.absdiff(small, previous)
    rows, cols = difference.shape
    block = max(4, min(rows, cols) // 16)
    means = cv2.resize(difference.astype(np.float32), (max(1, cols // block), max(1, rows // block)),
                       interpolation=cv2.INTER_AREA)
    return float(means.max()) < STILL_LEVEL


def decoded_size(width, height, side=DECODE_SIDE):
    share = min(1.0, side / float(max(width, height)))
    w, h = int(round(width * share)), int(round(height * share))
    return max(2, w - w % 2), max(2, h - h % 2)


def frames(path, size, first=0, count=None, rate=25.0, started=None):
    """(number, BGR frame) of the video at `path`, from frame `first`,
    `count` of them (all to the end when None), at `size` (width, height)."""
    width, height = size
    command = [str(session.FFMPEG_EXECUTABLE or 'ffmpeg'), '-v', 'error', '-nostdin']
    if first:
        command += ['-ss', f'{max(0.0, (first - 0.5) / rate):.6f}']
    command += ['-i', str(path), '-map', '0:v:0', '-fps_mode', 'passthrough']
    if count is not None:
        command += ['-frames:v', str(int(count))]
    command += ['-vf', f'scale={width}:{height}:flags=area,format=bgr24', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-']
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               startupinfo=getattr(session, 'STARTUPINFO', None))
    if started is not None:
        started(process)
    frame_bytes = width * height * 3
    number = first
    try:
        while True:
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            yield number, np.frombuffer(data, np.uint8).reshape(height, width, 3)
            number += 1
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.wait()


class Scan:
    """What following the text through the frames found: the lines (each
    closed, its start and end exact) and the frames' size."""

    def __init__(self, lines, size, rate, detector_name, looked_at, frames_read):
        self.lines, self.size, self.rate = lines, size, rate
        self.detector = detector_name
        self.looked_at, self.frames_read = looked_at, frames_read


def scan(path, rate, video_size, first=0, count=None, fades=False, found=None, progress=None,
         stopped=lambda: False, started=None, cuts=()):
    """Follow every line of text through the video at `path` (frames
    `first` on, `count` of them, at `rate` frames a second): a Scan.
    `found` is a detector (the best there is when None)."""
    detect = found or detector()
    size = decoded_size(*video_size)
    step = max(1, int(round(rate / SAMPLE_RATE)))
    lost = max(step + 1, int(round(LOST_SECONDS * rate)))
    buffer = collections.deque(maxlen=2 * step + 4)
    active, done = [], []
    number = 0
    looked_at = 0
    previous_small, previous_frame = None, None
    total = count
    read = 0
    for frame, bgr in frames(path, size, first, count, rate, started):
        if stopped():
            return None
        read += 1
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        buffer.append((frame, gray))
        if progress is not None and total and read % 10 == 0:
            progress(min(1.0, read / float(total)))
        fast = [line for line in active if line.moving() or (fades and line.fading())]
        if (frame - first) % step:
            # Between the frames searched: the lines moving or fading
            # followed by how they look, for a smooth path.
            for line in fast:
                _follow(line, gray, frame)
            continue
        small = cv2.resize(gray, (160, max(2, int(160 * size[1] / size[0]))), interpolation=cv2.INTER_AREA)
        if not fast and _still(small, previous_small):
            for line in active:
                if line.last == previous_frame:
                    line.stay(frame)
            previous_frame = frame
            continue
        looked_at += 1
        previous_small, previous_frame = small, frame
        boxes = detect.detect(bgr)
        looks = [_look(gray, box) for box in boxes]
        matched = _match(active, boxes, looks, frame, gray)
        taken = set()
        for line, index in matched:
            line.see(frame, boxes[index], gray, looks[index])
            taken.add(index)
        for line in list(active):
            if not line.start_found and len(line.looks) >= 2:
                _find_start(line, buffer)
            if line.last == frame:
                continue
            if line.missing_since is None:
                line.missing_since = frame
                line.end = _find_end(line, buffer, frame)
            if frame - line.last > lost:
                _close(line, buffer, active, done)
        for index, box in enumerate(boxes):
            # A part of a line already followed (a word of it found on its
            # own) is no line of its own.
            if index not in taken and not any(line.last == frame and _inside(box, line.box()) > 0.6
                                              for line in active):
                active.append(Line(number, frame, box, gray, looks[index], max(first - 1, frame - step), int(round(rate)),
                                   fades))
                number += 1
    for line in active:
        if line.missing_since is None and line.last < (first + read - 1):
            line.end = _find_end(line, buffer, first + read)
        _close(line, buffer, [], done)
    for line in done:
        _snap(line, cuts, rate)
    done.sort(key=lambda line: (line.start, line.number))
    return Scan(done, size, rate, getattr(detect, 'name', ''), looked_at, read)


def _follow(line, gray, frame):
    """The line found in `gray` near where it should be by now, by how it
    looked last (a template match): seen there, or left as it was when it is
    not there."""
    guess = line.predicted(frame)
    template = line.last_patch
    if template is None or float(template.std()) < 1.0:
        return
    found = _patch(gray, guess, int(max(8, 2 * math.hypot(*line.velocity))))
    if found is None:
        return
    patch, x0, y0 = found
    if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
        return
    _, score, _, at = cv2.minMaxLoc(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED))
    if score < PRESENT_LOOK:
        return
    last = line.box()
    cx, cy = x0 + at[0] + line.last_offset[0], y0 + at[1] + line.last_offset[1]
    line.see(frame, Box((cx, cy) + tuple(last[2:])), gray)


def _match(active, boxes, looks, frame, gray=None):
    """[(line, box index)]: each line given the box found where it should be
    by now that looks most like it, best pairs first. How alike is told from
    the box found cut out, or from the frame cut where the line should be
    (the same cut as its last look, whatever box was found)."""
    pairs = []
    for line in active:
        guess = line.predicted(frame)
        own = None
        known = len(line.looks) >= 2
        reach = max(0.6 * guess.h, 6.0) if known else max(2.5 * guess.h, 30.0)
        reach += abs(frame - line.last) * 0.5
        for index, box in enumerate(boxes):
            if not (0.7 <= box.h / max(guess.h, 1.0) <= 1.45 and 0.6 <= box.w / max(guess.w, 1.0) <= 1.65):
                continue
            distance = math.hypot(box.cx - guess.cx, box.cy - guess.cy)
            if distance > reach + 0.25 * guess.w * (not known):
                continue
            alike = likeness(line.thumb, looks[index][1])
            if alike < SAME_LOOK and gray is not None and distance < 0.5 * guess.h:
                if own is None:
                    own = thumbnail(upright(gray, guess))
                alike = max(alike, likeness(line.thumb, own))
            if alike < SAME_LOOK:
                continue
            pairs.append((alike - 0.3 * distance / max(reach, 1.0), id(line), line, index))
    pairs.sort(key=lambda pair: pair[0], reverse=True)
    used_lines, used_boxes, out = set(), set(), []
    for _score, key, line, index in pairs:
        if key in used_lines or index in used_boxes:
            continue
        used_lines.add(key)
        used_boxes.add(index)
        out.append((line, index))
    return out


def _find_start(line, buffer):
    """The line's first frame: back from the first it was found in, through
    the frames not looked at, for as long as it is still there."""
    line.start_found = True
    first_look = line.looks[0]
    box = Box(first_look[1:7])
    start = line.first
    frames = {frame: gray for frame, gray in buffer}

    def at(frame):
        steps = frame - line.first
        return box.moved(line.velocity[0] * steps, line.velocity[1] * steps)

    absent = _absent(frames, line.before, at(line.before), line.first_patch)
    line.keep_behind('first', frames.get(line.before), at(line.before))
    for frame in range(line.first - 1, line.before, -1):
        gray = frames.get(frame)
        if gray is None or not present(gray, line.first_patch, at(frame), absent):
            break
        start = frame
    line.start = start


def _find_end(line, buffer, until):
    """The frame after the line's last: on from the last it was found in,
    through the frames up to `until` not looked at, for as long as it is
    still there."""
    end = line.last + 1
    frames = {frame: gray for frame, gray in buffer}
    box = line.box()

    def at(frame):
        steps = frame - line.last
        return box.moved(line.velocity[0] * steps, line.velocity[1] * steps)

    absent = _absent(frames, until, at(until), line.last_patch)
    line.keep_behind('last', frames.get(until), at(until))
    for frame in range(line.last + 1, until):
        gray = frames.get(frame)
        if gray is None or not present(gray, line.last_patch, at(frame), absent):
            break
        end = frame + 1
    return end


def _close(line, buffer, active, done):
    if not line.start_found:
        _find_start(line, buffer)
    line.closed = True
    if line in active:
        active.remove(line)
    done.append(line)


def _snap(line, cuts, rate):
    """Start and end moved to a shot change a few frames away."""
    for cut in cuts or ():
        frame = int(round(float(cut) * rate))
        if abs(frame - line.start) <= SNAP_FRAMES and frame < line.end - 1:
            line.start = frame
        if abs(frame - line.end) <= SNAP_FRAMES and frame > line.start + 1:
            line.end = frame


# --------------------------------------------------------------------------- #
# Reading                                                                     #
# --------------------------------------------------------------------------- #
def _text_is_light(cut):
    """Whether the text in a cut-out is lighter than what is around it: the
    class of an Otsu threshold the cut's edge is mostly not."""
    _, binary = cv2.threshold(cut, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    edge = np.concatenate([binary[0], binary[-1], binary[:, 0], binary[:, -1]])
    return float(edge.mean()) < 127.5


def reading_picture(cut, polarity='light', margin=8):
    """A line's cut-out as an OCR add-on reads it: grayscale, dark text on
    light (`polarity` 'dark' the other way), READ_HEIGHT tall, as a PGM."""
    h, w = cut.shape
    low, high = READ_HEIGHT
    if h < low or h > high:
        share = (low if h < low else high) / float(h)
        cut = cv2.resize(cut, (max(2, int(round(w * share))), low if h < low else high),
                         interpolation=cv2.INTER_CUBIC if h < low else cv2.INTER_AREA)
    if _text_is_light(cut) == (polarity == 'light'):
        cut = 255 - cut
    paper = int(np.percentile(cut, 90))
    h, w = cut.shape
    framed = np.full((h + 2 * margin, w + 2 * margin), paper, np.uint8)
    framed[margin:margin + h, margin:margin + w] = cut
    return f'P5\n{framed.shape[1]} {framed.shape[0]}\n255\n'.encode('ascii') + framed.tobytes()


# --------------------------------------------------------------------------- #
# From lines to cues                                                          #
# --------------------------------------------------------------------------- #
def _box_at(line, frame):
    """The line's box at `frame` (looks either side met halfway, before
    its first look and after its last, carried on at its speed)."""
    looks = line.looks
    if frame <= looks[0][0]:
        steps = frame - looks[0][0]
        velocity = _speed(looks[:6])
        return Box(looks[0][1:7]).moved(velocity[0] * steps, velocity[1] * steps)
    if frame >= looks[-1][0]:
        steps = frame - looks[-1][0]
        velocity = _speed(looks[-6:])
        return Box(looks[-1][1:7]).moved(velocity[0] * steps, velocity[1] * steps)
    for a, b in zip(looks, looks[1:]):
        if a[0] <= frame <= b[0]:
            share = 0.0 if b[0] == a[0] else (frame - a[0]) / float(b[0] - a[0])
            return Box(tuple(a[i] + (b[i] - a[i]) * share for i in range(1, 7)))
    return Box(looks[-1][1:7])


def _speed(looks):
    """Pixels a frame the looks moved, first to last."""
    if len(looks) < 2 or looks[-1][0] == looks[0][0]:
        return 0.0, 0.0
    steps = float(looks[-1][0] - looks[0][0])
    return (looks[-1][1] - looks[0][1]) / steps, (looks[-1][2] - looks[0][2]) / steps


def _union(boxes):
    bounds = [box.bounds() for box in boxes]
    return (min(b[0] for b in bounds), min(b[1] for b in bounds), max(b[2] for b in bounds),
            max(b[3] for b in bounds))


def _together(a, b, rate):
    """Whether two lines are parts of one cue: on for the same time,
    standing one above the other (or side by side) close together, and
    moving alike."""
    within = TOGETHER_SECONDS * rate
    if abs(a.start - b.start) > within or abs(a.end - b.end) > within:
        return False
    middle = (max(a.start, b.start) + min(a.end, b.end)) // 2
    box_a, box_b = _box_at(a, middle), _box_at(b, middle)
    ax0, ay0, ax1, ay1 = box_a.bounds()
    bx0, by0, bx1, by1 = box_b.bounds()
    height = (box_a.h + box_b.h) / 2
    if not 0.6 <= box_a.h / max(box_b.h, 1.0) <= 1.65:
        return False
    across_gap = max(bx0 - ax1, ax0 - bx1, 0.0)
    down_gap = max(by0 - ay1, ay0 - by1, 0.0)
    rows_overlap = min(ay1, by1) - max(ay0, by0) > 0.5 * min(box_a.h, box_b.h)
    if rows_overlap:
        if across_gap > 2.0 * height:
            return False
    else:
        if down_gap > 1.0 * height:
            return False
        if across_gap > 0 and abs(box_a.cx - box_b.cx) > 0.5 * max(box_a.w, box_b.w):
            return False
    speed_a, speed_b = _speed(a.looks), _speed(b.looks)
    if math.hypot(speed_a[0] - speed_b[0], speed_a[1] - speed_b[1]) > max(0.5, 0.2 * math.hypot(*speed_a)):
        return False
    return True


def group(lines, rate):
    """The lines that make one cue each, as lists of lines."""
    parent = list(range(len(lines)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i, a in enumerate(lines):
        for j in range(i + 1, len(lines)):
            b = lines[j]
            if b.start - a.start > TOGETHER_SECONDS * rate:
                break
            if _together(a, b, rate):
                parent[root(j)] = root(i)
    groups = collections.OrderedDict()
    for index, line in enumerate(lines):
        groups.setdefault(root(index), []).append(line)
    return list(groups.values())


def _rows(lines, frame):
    """The lines in reading order at `frame`: rows top to bottom (lines
    whose heights overlap side by side), each left to right."""
    rows = []
    for line in sorted(lines, key=lambda line: _box_at(line, frame).cy):
        box = _box_at(line, frame)
        row = next((row for row in rows if abs(_box_at(row[0], frame).cy - box.cy) < 0.5 * box.h), None)
        if row is None:
            rows.append([line])
        else:
            row.append(line)
    return [sorted(row, key=lambda line: _box_at(line, frame).cx) for row in rows]


def keypad_of(bounds, size):
    """The keypad number of the cell of a 3 by 3 cut of the picture the
    middle of `bounds` (x0, y0, x1, y1) is in."""
    width, height = size
    cx, cy = (bounds[0] + bounds[2]) / 2 / width, (bounds[1] + bounds[3]) / 2 / height
    column = 0 if cx < 1 / 3 else 2 if cx > 2 / 3 else 1
    row = 2 if cy < 1 / 3 else 0 if cy > 2 / 3 else 1
    return row * 3 + column + 1


def margins_of(bounds, size, keypad):
    """(h, v) margins, as position writes them, that put text at `keypad`
    where `bounds` were."""
    width, height = size
    x0, y0, x1, y1 = bounds
    column, row = (keypad - 1) % 3, (keypad - 1) // 3
    across = [x0 / width, ((x0 + x1) / 2 / width - 0.5), (width - x1) / width][column] * 100
    down = [(height - y1) / height, ((y0 + y1) / 2 / height - 0.5), y0 / height][row] * 100
    return position.percent(across), position.percent(down)


def _samples(lines, start, end, size):
    """[frame, x, y, w, h, confidence] of the cue's lines' joint box, at
    each frame any of them was looked at, and at its first and last."""
    frames = sorted({look[0] for line in lines for look in line.looks if start <= look[0] < end} | {start, end - 1})
    width, height = size
    out = []
    for frame in frames:
        x0, y0, x1, y1 = _union([_box_at(line, frame) for line in lines])
        confidence = min(1.0, max(0.05, min(line.looks[0][6] for line in lines)))
        out.append([frame, (x0 + x1) / 2 / width, (y0 + y1) / 2 / height, (x1 - x0) / width, (y1 - y0) / height,
                    confidence])
    return out


def _clipped(bounds, size):
    return bounds[0] < 1 or bounds[1] < 1 or bounds[2] > size[0] - 1 or bounds[3] > size[1] - 1


def _ramp(looks):
    """(frame at 0, frame at 1) of a line's levels rising from faint to
    full, looks (frame, level) in the order they rise: a straight line
    fitted to those between, or None when it does not rise."""
    rising = []
    for frame, level in looks:
        if FADE_FIT[0] <= level <= FADE_FIT[1]:
            rising.append((frame, level))
        if level >= FADE_FIT[1]:
            break
    if len(rising) < 2:
        return None
    frames = np.array([frame for frame, _ in rising], np.float64)
    levels = np.array([level for _, level in rising], np.float64)
    if float(frames.max() - frames.min()) <= 0:
        return None
    slope, offset = np.polyfit(frames, levels, 1)
    if abs(slope) < 1e-6:
        return None
    zero, full = -offset / slope, (1.0 - offset) / slope
    return (zero, full) if abs(full - zero) >= 1.5 else None


def fades_of(lines, start, end):
    """{'in': (frame at 0, frame at 1), 'out': (frame at 1, frame at 0)}
    of the lines' fades, each None when they do not fade that way: their
    looks of their first and last seconds start or end faint, rising (or
    falling) in a straight line, opacity being blended so."""
    def levels(which):
        found = sorted((pair for line in lines for pair in line.fade_levels(which)), key=lambda pair: pair[0])
        # As shares of the level the line holds once in: the median of the
        # upper half of them.
        upper = sorted(level for _frame, level in found)[len(found) // 2:]
        full = float(np.median(upper)) if upper else 0.0
        return [(frame, level / full) for frame, level in found] if full > 1e-6 and len(found) >= 3 else []

    out = {'in': None, 'out': None}
    looks = levels('first')
    if looks and looks[0][1] < FAINT_STRENGTH:
        ramp = _ramp(looks)
        if ramp is not None and ramp[1] > ramp[0]:
            out['in'] = (max(ramp[0], start - FADE_REACH), min(ramp[1], end - 1))
    looks = levels('last')
    if looks and looks[-1][1] < FAINT_STRENGTH:
        ramp = _ramp([(frame, level) for frame, level in reversed(looks)])
        if ramp is not None and ramp[1] < ramp[0]:
            out['out'] = (max(ramp[1], start + 1), min(ramp[0], end + FADE_REACH))
    return out


def cue_of(lines, texts, size, rate, options):
    """A cue of the lines read as `texts` (each line's, by number)."""
    start = min(line.start for line in lines)
    end = max(line.end for line in lines)
    fades = fades_of(lines, start, end) if options.get('fades') else {'in': None, 'out': None}
    # A fade in begins before the line is faint enough to be found, and a
    # fade out ends after: the cue starts and ends where they do.
    if fades['in'] is not None:
        start = min(start, int(math.floor(fades['in'][0] + 0.5)))
    if fades['out'] is not None:
        end = max(end, int(math.ceil(fades['out'][1] - 0.5)))
    rows = _rows(lines, start)
    text = '\n'.join(' '.join(texts[line.number] for line in row if texts[line.number]) for row in rows)
    text = '\n'.join(part for part in text.split('\n') if part.strip())
    first_bounds = _union([_box_at(line, start) for line in lines])
    keypad = keypad_of(first_bounds, size)
    cue = {'start': round(start / rate, 3), 'end': round(end / rate, 3), 'text': markup.with_alignment('', keypad) + text}
    if not options.get('places_only'):
        h, v = margins_of(first_bounds, size, keypad)
        position.store(cue, position.Place(h=h, v=v))
    samples = _samples(lines, start, end, size)
    if options.get('follow_motion', True) and len(samples) >= 2:
        steady = [sample for sample in samples
                  if not _clipped(_union([_box_at(line, sample[0]) for line in lines]), size)]
        moved = max(max(abs(s[1] - samples[0][1]), abs(s[2] - samples[0][2])) for s in samples)
        grown = 0.0
        if len(steady) >= 2:
            sizes = [math.sqrt(s[3] * s[4]) for s in steady]
            grown = (max(sizes) - min(sizes)) / max(min(sizes), 1e-9)
        if moved > MOVE_SHARE or grown > GROW_SHARE:
            # The move is the subtitle's x and y (modules.appearance), on
            # top of the place and margins of its first frame, which stay.
            links = [{'channel': 'x', 'property': appearance.X}, {'channel': 'y', 'property': appearance.Y}]
            if grown > GROW_SHARE:
                links.append({'channel': 's', 'property': 'scale'})
            box = [samples[0][1] - samples[0][3] / 2, samples[0][2] - samples[0][4] / 2, samples[0][3], samples[0][4]]
            made = tracking.make(TRACKER, 0.0, box, rate, tracking.from_frames(samples, start / rate, rate), cue=cue,
                                 links=links)
            if made is not None:
                tracking.apply(cue, made)
    if fades['in'] is not None or fades['out'] is not None:
        from subtitld.modules import keyframes
        keys = []
        if fades['in'] is not None:
            keys += [(0.0, 0.0), ((fades['in'][1] - start) / rate, 1.0)]
        if fades['out'] is not None:
            keys += [((fades['out'][0] - start) / rate, 1.0), ((end - start) / rate, 0.0)]
        animation = keyframes.of(cue) or {}
        for t, value in keys:
            animation = keyframes.set_key(animation, 'opacity', round(max(0.0, t), 4), value)
        keyframes.store(cue, animation)
    return cue


def _plain(text):
    return ' '.join(markup.split_lead(text)[1].split()).lower()


def cues(scan_result, texts, confidences, options=None):
    """The cues of a scan, its lines read as `texts` with `confidences`
    (by line number)."""
    options = dict(DEFAULT_OPTIONS, **(options or {}))
    rate = scan_result.rate
    keep = [line for line in scan_result.lines
            if texts.get(line.number, '').strip() and confidences.get(line.number, 0.0) >= options['min_confidence']]
    made = []
    for lines in group(keep, rate):
        cue = cue_of(lines, texts, scan_result.size, rate, options)
        cue['_lines'] = lines
        if cue['text'].strip() and markup.split_lead(cue['text'])[1].strip():
            made.append(cue)
    made.sort(key=lambda cue: (cue['start'], cue['end']))
    joined = []
    for cue in made:
        previous = next((other for other in reversed(joined) if cue['start'] - other['end'] <= JOIN_SECONDS
                         and markup.alignment(other['text']) == markup.alignment(cue['text'])
                         and difflib.SequenceMatcher(None, _plain(other['text']), _plain(cue['text'])).ratio()
                         >= JOIN_LIKENESS and other['end'] <= cue['start'] + 1e-6), None)
        if previous is not None and not tracking.tracked(previous) and not tracking.tracked(cue):
            previous['end'] = max(previous['end'], cue['end'])
            if len(_plain(cue['text'])) > len(_plain(previous['text'])) and \
                    _best_confidence(cue, confidences) > _best_confidence(previous, confidences):
                previous['text'] = cue['text']
            previous['_lines'] = previous['_lines'] + cue['_lines']
            continue
        joined.append(cue)
    out, layers = [], []
    for cue in joined:
        lines = cue.pop('_lines', None)
        if cue['end'] - cue['start'] >= options['min_duration'] - 1e-6:
            out.append(cue)
            if options.get('remove') and lines:
                layers.append(removal_of(lines, cue, scan_result.size, rate, options['remove']))
    return out + stacked(layers)


def removal_of(lines, cue, size, rate, effect_id):
    """A video layer that takes the cue's text out of the picture with
    `effect_id`: over the cue's time, on the text's box padded REMOVE_PAD
    of its height each side; when the cue is tracked, tracked the same way
    (the region moving, and growing when the text does)."""
    from subtitld.modules import cue_kinds
    width, height = size
    start, end = int(round(cue['start'] * rate)), int(round(cue['end'] * rate))
    samples = _samples(lines, start, end, size)
    tall = float(np.median([look[4] for line in lines for look in line.looks]))
    pad_x, pad_y = REMOVE_PAD * tall / width, REMOVE_PAD * tall / height
    moving = tracking.tracked(cue)
    if moving:
        # The box of its first frame, as wide and tall as the text ever is.
        first = samples[0]
        w = max(sample[3] for sample in samples) + 2 * pad_x
        h = max(sample[4] for sample in samples) + 2 * pad_y
        region = {'x': first[1] - w / 2, 'y': first[2] - h / 2, 'w': w, 'h': h}
    else:
        x0 = min(sample[1] - sample[3] / 2 for sample in samples) - pad_x
        y0 = min(sample[2] - sample[4] / 2 for sample in samples) - pad_y
        x1 = max(sample[1] + sample[3] / 2 for sample in samples) + pad_x
        y1 = max(sample[2] + sample[4] / 2 for sample in samples) + pad_y
        region = {'x': x0, 'y': y0, 'w': x1 - x0, 'h': y1 - y0}
    # The effect's own settings: the removal add-ons take out all of the
    # selection unless told to take only light or dark letters, which
    # would leave a box behind boxed text, or the outline of outlined text
    # read the wrong way.
    layer = cue_kinds.new_video_layer(cue['start'], cue['end'], effect=effect_id, region=region,
                                      text=' '.join(markup.split_lead(cue['text'])[1].split()))
    if moving:
        made_by = tracking.of(cue) or {}
        links = list(tracking.REGION_LINKS)
        if any(link.get('property') == 'scale' for link in made_by.get('links') or ()):
            links += [{'channel': 'w', 'property': 'region.w'}, {'channel': 'h', 'property': 'region.h'}]
        box = [region['x'], region['y'], region['w'], region['h']]
        made = tracking.make(TRACKER, 0.0, box, rate, tracking.from_frames(samples, start / rate, rate),
                             cue=layer, links=links)
        if made is not None:
            tracking.apply(layer, made)
    return layer


def stacked(layers, segments=(), kind='video'):
    """`layers` each put on the lowest layer number where neither another of
    them nor a video layer of `segments` is at the same time (video layers
    on one layer never overlap). Titles, with their `kind`, on their tracks
    the same way."""
    from subtitld.modules import cue_kinds
    taken = {}
    for other in cue_kinds.of_kind(list(segments), kind):
        taken.setdefault(cue_kinds.layer_of(other), []).append((float(other['start']), float(other['end'])))
    for layer in sorted(layers, key=lambda cue: cue['start']):
        number = 1
        while any(layer['start'] < last and first < layer['end'] for first, last in taken.get(number, ())):
            number += 1
        layer['layer'] = number
        taken.setdefault(number, []).append((layer['start'], layer['end']))
    return layers


def _best_confidence(cue, confidences):
    return max((confidences.get(line.number, 0.0) for line in cue['_lines']), default=0.0)


# --------------------------------------------------------------------------- #
# The job                                                                     #
# --------------------------------------------------------------------------- #
class _Scanner(QThread):
    scanned = Signal(object)
    failed = Signal(str)
    moved = Signal(float)

    def __init__(self, path, rate, size, first, count, fades, cuts):
        super().__init__()
        self.path, self.rate, self.size, self.first, self.count = path, rate, size, first, count
        self.fades, self.cuts = fades, cuts
        self.stopped = False
        self.process = None

    def started_process(self, process):
        self.process = process
        if self.stopped:
            process.kill()

    def run(self):
        try:
            found = scan(self.path, self.rate, self.size, self.first, self.count, self.fades,
                         progress=self.moved.emit, stopped=lambda: self.stopped, started=self.started_process,
                         cuts=self.cuts)
        except Exception as error:                   # FFmpeg missing, the video unreadable
            if not self.stopped:
                log.exception('Scanning for text on screen failed')
                self.failed.emit(str(error) or type(error).__name__)
            return
        if not self.stopped and found is not None:
            self.scanned.emit(found)

    def stop(self):
        self.stopped = True
        if self.process is not None and self.process.poll() is None:
            self.process.kill()


class ScanJob(QObject):
    """The text on screen in the video at `path` as cues: `finished(cues,
    info)`, or `failed(message)`. `span` (first, last) seconds limits it to
    part of the video."""

    progress = Signal(float, str)
    finished = Signal(list, dict)
    failed = Signal(str)

    def __init__(self, path, provider, language='', options=None, rate=None, size=None, span=None, cuts=None,
                 parent=None):
        super().__init__(parent)
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        self._path = path
        self._provider = provider
        self._language = language
        self._options = dict(DEFAULT_OPTIONS, **(options or {}))
        self._rate = float(rate or video.get('framerate') or 25.0)
        self._size = tuple(size or (video.get('width') or 1920, video.get('height') or 1080))
        duration = float(video.get('duration') or 0.0)
        first, last = span if span else (0.0, duration)
        self._first = max(0, int(round(first * self._rate)))
        self._count = max(1, int(round((last - first) * self._rate))) if last and last > first else None
        if cuts is None:
            try:
                from subtitld.modules import shot_changes
                cuts = shot_changes.cached_shot_changes(path) or []
            except Exception:
                cuts = []
        self._cuts = cuts
        self._folder = None
        self._scanner = None
        self._scan = None
        self._lines = []
        self._paths = []
        self._texts = {}
        self._confidences = {}
        self._retry = []
        self._stage = 'idle'
        self._connected = False

    def start(self):
        if not available():
            self._fail('OpenCV is not installed on this platform')
            return
        self._folder = tempfile.mkdtemp(prefix='subtitld_screen_text_', dir=session.PATH_TEMP)
        self._stage = 'scanning'
        self.progress.emit(0.0, '')
        scanner = _Scanner(self._path, self._rate, self._size, self._first, self._count, self._options['fades'],
                           self._cuts)
        scanner.moved.connect(lambda share: self._stage == 'scanning' and self.progress.emit(0.7 * share, ''))
        scanner.scanned.connect(self._scanned)
        scanner.failed.connect(self._fail)
        self._scanner = scanner
        scanner.start()

    @Slot(object)
    def _scanned(self, found):
        if self._stage != 'scanning':
            return
        self._scan = found
        min_frames = self._options['min_duration'] * self._rate
        self._lines = [line for line in found.lines if line.end - line.start >= min(min_frames, 2)]
        if not self._lines:
            self._finish()
            return
        self._paths = []
        for line in self._lines:
            target = os.path.join(self._folder, f'{line.number:05d}.pgm')
            with open(target, 'wb') as handle:
                handle.write(reading_picture(line.best[1]))
            self._paths.append(target)
        self._stage = 'reading'
        self.progress.emit(0.7, '')
        self._connect()
        self._provider.recognize(self._paths, self._language)

    def _connect(self):
        self._connected = True
        self._provider.progress.connect(self._on_progress)
        self._provider.finished.connect(self._on_finished)
        self._provider.error.connect(self._on_error)

    def _disconnect(self):
        if not self._connected:
            return
        self._connected = False
        for signal, slot in ((self._provider.progress, self._on_progress),
                             (self._provider.finished, self._on_finished),
                             (self._provider.error, self._on_error)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    @Slot(float, str)
    def _on_progress(self, value, message):
        if self._stage == 'reading':
            self.progress.emit(0.7 + 0.25 * value, message)
        elif self._stage == 'retrying':
            self.progress.emit(0.95 + 0.05 * value, message)

    @Slot(list, list)
    def _on_finished(self, texts, confidences):
        if self._stage == 'reading':
            for line, text, confidence in zip(self._lines, texts, confidences):
                text = _clean_text(text)
                # Nothing read is not sure, whatever is said of it: PP-OCRv5
                # says nothing, which is taken as certain.
                self._texts[line.number], self._confidences[line.number] = text, float(confidence) if text else 0.0
            self._retry = [line for line in self._lines
                           if not self._texts[line.number] or self._confidences[line.number] < RETRY_BELOW]
            if not self._retry:
                self._finish()
                return
            self._stage = 'retrying'
            paths = []
            for line in self._retry:
                target = os.path.join(self._folder, f'dark-{line.number:05d}.pgm')
                with open(target, 'wb') as handle:
                    handle.write(reading_picture(line.best[1], polarity='dark'))
                paths.append(target)
            self._provider.recognize(paths, self._language)
        elif self._stage == 'retrying':
            for line, text, confidence in zip(self._retry, texts, confidences):
                text = _clean_text(text)
                if text and float(confidence) > self._confidences[line.number]:
                    self._texts[line.number], self._confidences[line.number] = text, float(confidence)
            self._finish()

    @Slot(str)
    def _on_error(self, message):
        if self._stage in ('reading', 'retrying'):
            self._fail(message)

    def _finish(self):
        self._stage = 'done'
        self._disconnect()
        made = cues(self._scan, self._texts, self._confidences, self._options) if self._scan is not None else []
        info = {'lines': len(self._lines), 'unread': sum(1 for line in self._lines if not self._texts.get(line.number)),
                'detector': getattr(self._scan, 'detector', ''), 'frames': getattr(self._scan, 'frames_read', 0),
                'looked_at': getattr(self._scan, 'looked_at', 0), 'texts': dict(self._texts),
                'confidences': dict(self._confidences)}
        if self._options['titles'] and self._scan is not None:
            from subtitld.modules import screen_titles
            info['found'] = screen_titles.sort_out(self._scan, self._texts, self._confidences, self._options)
            info['size'], info['rate'] = self._scan.size, self._scan.rate
        self._cleanup()
        self.progress.emit(1.0, '')
        self.finished.emit(made, info)

    @Slot(str)
    def _fail(self, message):
        if self._stage in ('done', 'failed', 'cancelled'):
            return
        self._stage = 'failed'
        self._disconnect()
        self._cleanup()
        self.failed.emit(message)

    def cancel(self):
        """Stop, and say nothing more."""
        if self._stage in ('done', 'failed', 'cancelled'):
            return
        stage, self._stage = self._stage, 'cancelled'
        self._disconnect()
        if stage in ('reading', 'retrying'):
            self._provider.cancel()
        self._cleanup()

    def _cleanup(self):
        if self._scanner is not None:
            self._scanner.stop()
            self._scanner.wait(5000)
            self._scanner = None
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None


def _clean_text(text):
    return '\n'.join(' '.join(part.split()) for part in str(text or '').splitlines() if part.strip())
