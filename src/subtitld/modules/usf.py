"""USF (Universal Subtitle Format) reader/writer.

USF is XML: <USFSubtitles>, its <metadata>, named <styles>, and one
<subtitles> block for each language, of <subtitle start=... stop=...>
holding a <text>. Subtitld keeps its projects in it (USFX is a USF with
the project's assets), with speakers, their colours and voices, and dubs.

Reading takes what other tools write too: the encoding the XML declares;
"duration" for a missing "stop", and times as seconds alone; the
italic, bold (or weight), underline and colour of the named style a
<text> uses, and its position's alignment, where the text says none;
<font italic="yes" bold="yes" underline="yes">, as USF's own list of
plans has it, besides <i>, <b>, <u> and <font color>; several <text>s
in one subtitle as its lines (in the first's place); the subtitles
sorted by start; each language's block matched to the first's by time,
not by place; ISO 639-2 language codes ("eng"), and the
language's name the element holds ("Portuguese (Brazil)").

Writing gives USF 1.0 as Subtitld reads it back: languages by their ISO
639-2 codes, as the specification asks ("por"), each <language> holding
the language's name ("Portuguese (Brazil)"), which tells Subtitld which
of a code's languages it is when it reads the file again. No style
overrides the player's own default look.
"""


import base64
import bisect
import json
import os
import re

from subtitld.modules import canvas as canvas_module
from subtitld.modules import appearance
from subtitld.modules import cue_kinds
from subtitld.modules import glossary
from subtitld.modules import karaoke
from subtitld.modules import keyframes
from subtitld.modules import look as subtitld_look
from subtitld.modules import markup
from subtitld.modules import position as subtitld_position
from subtitld.modules import review
from subtitld.modules import tracking
from subtitld.modules import video_layer_chain
from subtitld.modules import video_layer_masks
from subtitld.modules import video_layer_place
from subtitld.modules import xmltree
from subtitld.modules.video_link import web_link
from subtitld.modules.segment import EFFECTS, LEVELS, text_of, timed_pieces


# Karaoke timing (modules.karaoke): USF has no word for a syllable's length,
# so the codes stay in the text as they are written, where Subtitld reads
# them back; drawn as formatting, the rest of a subtitle's codes go.
_KARAOKE = re.compile(r'\\(?:kf|ko|k|K)\d+')

# subtitld.cc names where a file came from in its own namespace:
# <subtitldcc:origin share-id="Xk3pQ9aZ2bT" version="3"/> inside <metadata>,
# and each subtitle's stable ID as <subtitle subtitldcc:id="…">.
SUBTITLDCC_NAMESPACE = 'https://subtitld.cc/ns/usf/1'
# The language spoken in the media, which a translation inverted into the
# <metadata>'s <language> no longer says: <subtitldcc:source-language
# code="eng">English (United States)</subtitldcc:source-language>, a
# <language> in Subtitld's namespace. Voice cloning pairs the speaker's
# audio with the subtitles in it (modules.clone_ref).
SUBTITLDCC_SOURCE_LANGUAGE = 'source-language'
# <subtitldcc:video-link href="https://..."/> in <metadata>: the web page or
# file link its video was downloaded from, to get it again where it is not.
SUBTITLDCC_VIDEO_LINK = 'video-link'
# What an audio file is shown with: its size, rate and picture (modules.canvas).
SUBTITLDCC_CANVAS = 'canvas'
SUBTITLDCC_ID = 'subtitldcc:id'
# Forced: shown even where a viewer asked for no subtitles. USF has no word
# for it, so it is Subtitld's own, in Subtitld's namespace.
SUBTITLDCC_FORCED = 'subtitldcc:forced'
# Hidden: a subtitle its own file says a player should draw nothing of,
# read from TTML's tts:display, tts:visibility or tts:opacity. USF has no
# word for that either, so it keeps Subtitld's.
SUBTITLDCC_HIDDEN = 'subtitldcc:hidden'
# The look the subtitle's own file gave it (modules.look). USF styles say
# some of this and nothing of the rest, and a look is a shape rather than a
# handful of words — colours, four sides of padding, a list of shadows — so
# it is kept as it stands, as JSON, in Subtitld's namespace.
SUBTITLDCC_LOOK = 'subtitldcc:look'
# Which way the subtitle's writing runs, and how a run of the other
# direction sits inside its lines (TTML's tts:direction and
# tts:unicodeBidi). USF has no word for either.
SUBTITLDCC_DIRECTION = 'subtitldcc:direction'
SUBTITLDCC_BIDI = 'subtitldcc:bidi'
# Written down the picture, in columns (modules.position). USF has no word
# for it either.
SUBTITLDCC_WRITING = 'subtitldcc:writing'
# How opaque and how big it is drawn (modules.appearance), when not 1.
SUBTITLDCC_OPACITY = 'subtitldcc:opacity'
SUBTITLDCC_SCALE = 'subtitldcc:scale'
# How far its middle is moved from where its place and margins put it, in
# percent of the picture's width and height, right and down, when not 0.
SUBTITLDCC_X = 'subtitldcc:x'
SUBTITLDCC_Y = 'subtitldcc:y'
# A subtitle timed word by word (modules.segment) is a <karaoke>, each piece
# after a <k t="…"/> giving its length in milliseconds, a <k> with no text
# after it a pause, as USF has it. How a piece lights up and the level it
# was cut at are Subtitld's: <k subtitldcc:effect="wipe"
# subtitldcc:level="syllable">.
SUBTITLDCC_EFFECT = 'subtitldcc:effect'
SUBTITLDCC_LEVEL = 'subtitldcc:level'
# Marks and titles (modules.cue_kinds) are subtitles of another kind, which
# USF has no word for: <subtitle subtitldcc:kind="mark"
# subtitldcc:category="chapter" subtitldcc:open-end="true">, <subtitle
# subtitldcc:kind="title" subtitldcc:title-theme="subtitld.plain"
# subtitldcc:title-settings='{"font_size":72}'>. The categories its marks
# use, with their names and colours, are in <metadata>:
# <subtitldcc:mark-categories><subtitldcc:category id="chapter"
# name="Chapter" color="#ffe5a823"/></subtitldcc:mark-categories>.
SUBTITLDCC_KIND = 'subtitldcc:kind'
# Its keyframes (modules.keyframes), which USF has no word for:
# <subtitle subtitldcc:animation='{"position.v":[{"t":0,"value":"-20%"},…]}'>.
# A video layer's are "animation" in its <subtitldcc:video-layer>'s JSON.
SUBTITLDCC_ANIMATION = 'subtitldcc:animation'
# Its motion track (modules.tracking), from which its margins' keys were
# made: <subtitle subtitldcc:tracking='{"reference":1.2,"samples":[…],…}'>.
SUBTITLDCC_TRACKING = 'subtitldcc:tracking'
SUBTITLDCC_CATEGORY = 'subtitldcc:category'
SUBTITLDCC_OPEN_END = 'subtitldcc:open-end'
SUBTITLDCC_TITLE_THEME = 'subtitldcc:title-theme'
SUBTITLDCC_TITLE_SETTINGS = 'subtitldcc:title-settings'
SUBTITLDCC_TITLE_TRANSFORM = 'subtitldcc:title-transform'
SUBTITLDCC_TITLE_SLOTS = 'subtitldcc:title-slots'
SUBTITLDCC_TITLE_LAYER = 'subtitldcc:title-layer'
SUBTITLDCC_TITLE_SLOT_TRANSLATIONS = 'subtitldcc:title-slot-translations'
SUBTITLDCC_MARK_CATEGORIES = 'mark-categories'
# Video layers (modules.cue_kinds) change the picture and have no text, so
# they are not <subtitle>s, which an older Subtitld would show as empty
# subtitles: they are in <metadata>, where it looks for nothing of theirs:
# <subtitldcc:video-layers><subtitldcc:video-layer id="…" start="00:00:12.000"
# stop="00:00:15.400" layer="1" effect="…">{"label": "Logo", "settings": {…},
# "region": {"x": …, "y": …, "w": …, "h": …}}</subtitldcc:video-layer>
# </subtitldcc:video-layers>. A mask adds "role": "mask" and its "shape"
# and "points"; a layer that uses one, its "mask" ({"id", "invert",
# "feather"}).
SUBTITLDCC_VIDEO_LAYERS = 'video-layers'
SUBTITLDCC_VIDEO_LAYER = 'video-layer'
# The subtitle theme the project is drawn with, and what was set of it
# (modules.subtitle_styles.project_table): <subtitldcc:theme id="…"
# version="…">{"values": …, "speakers": …}</subtitldcc:theme> in
# <metadata>; a subtitle drawn with another names it.
SUBTITLDCC_THEME_TABLE = 'theme'
SUBTITLDCC_THEME = 'subtitldcc:theme'
# What the project is checked by (modules.quality_check.presets):
# <subtitldcc:quality>{"tracks": …}</subtitldcc:quality> in <metadata>.
SUBTITLDCC_QUALITY = 'quality'
# Review (modules.review): a subtitle's states, one for each track, as JSON,
# <subtitle subtitldcc:review='{"":{"state":"approved",…},"pt-br":{…}}'>, and
# its notes as elements inside it, after its <text>:
# <subtitldcc:note id="Xk3pQ9aZ2bT0" track="pt-br" author="maria"
# author-name="Maria Souza" at="2026-12-10T14:05:40Z">The words.</subtitldcc:note>,
# an answer with reply-to="…", a resolved thread's first note with
# resolved="true" resolved-by="…" resolved-at="…", a quote with quote="…"
# quote-start="4" quote-end="9". The project's review settings are JSON in
# <metadata>: <subtitldcc:review-settings>{…}</subtitldcc:review-settings>.
SUBTITLDCC_REVIEW = 'subtitldcc:review'
SUBTITLDCC_NOTE = 'note'
SUBTITLDCC_REVIEW_SETTINGS = 'review-settings'
# The glossaries the project uses (modules.glossary), each a full copy, as
# a JSON list in <metadata>: <subtitldcc:glossaries>[…]</subtitldcc:glossaries>.
SUBTITLDCC_GLOSSARIES = 'glossaries'
# A note's keys as attributes ('text' is the element's own text).
_NOTE_ATTRIBUTES = (('author', 'author'), ('author_name', 'author-name'), ('at', 'at'), ('track', 'track'),
                    ('reply_to', 'reply-to'), ('quote', 'quote'), ('quote_start', 'quote-start'),
                    ('quote_end', 'quote-end'), ('resolved', 'resolved'), ('resolved_by', 'resolved-by'),
                    ('resolved_at', 'resolved-at'), ('edited_at', 'edited-at'))
# Where a <k> goes, in the text as it is written into elements and read back.
_K_MARK = karaoke.MARK
# What the file says about itself. USF's <metadata> has a title, an author
# and a date, and a <comment> that holds a description; it has no word for
# a copyright, so that one is Subtitld's.
SUBTITLDCC_COPYRIGHT = 'copyright'

# USF 1.1 formats a subtitle's text as XHTML does: <i>, <b>, <u> and
# <font color="#AARRGGBB">, with <br/> between lines; <s> is the strikeout
# its to-do list plans. A reading above the text is <ruby> and <rt>, as
# XHTML writes one; USF itself says nothing about them, so a reader without
# ruby shows the reading after the text it reads. The text's position is the
# <text> element's "alignment" (TopLeft ... BottomRight). Subtitld keeps
# formatting as SRT-style tags (modules.markup), so these are read into them
# and written from them. Raised and lowered text is <sup> and <sub>, as
# XHTML writes it, and text that flashes the <blink> markup keeps.
_INLINE = ('i', 'b', 'u', 's', 'ruby', 'rt', 'sup', 'sub', markup.FLASH_TAG)

# What a run is drawn in beyond its colours: its size against the
# subtitle's, the edge around its letters and that edge's colour, the
# typeface it asks for and what kind of text it is (modules.markup). USF's
# <font> has no word for any of them as Subtitld means them, so they are
# Subtitld's own, on the <font>, in Subtitld's namespace; a project that
# dropped them would lose them on every save.
_FONT_EXTRAS = (('size', 'subtitldcc:size'), ('edge', 'subtitldcc:edge'),
                ('edge_color', 'subtitldcc:edge-color'), ('face', 'subtitldcc:face'),
                ('kind', 'subtitldcc:kind'), ('emphasis', 'subtitldcc:emphasis'),
                ('combine', 'subtitldcc:combine'))
# Where a ruby puts its reading and how it spreads it, on the <ruby>.
_RUBY_EXTRAS = (('position', 'subtitldcc:position'), ('align', 'subtitldcc:align'))

# ISO 639-2 codes for Subtitld's languages, as Matroska writes them (the
# bibliographic ones: "fre", "ger"); the terminologic ones ("fra", "deu")
# are read too.
ISO639_2 = {
    'af': 'afr', 'am': 'amh', 'ar': 'ara', 'az': 'aze', 'bg': 'bul', 'bn': 'ben', 'ca': 'cat', 'cmn': 'chi',
    'cs': 'cze', 'da': 'dan', 'de': 'ger', 'el': 'gre', 'en': 'eng', 'es': 'spa', 'eu': 'baq', 'fa': 'per',
    'fi': 'fin', 'fil': 'fil', 'fr': 'fre', 'gl': 'glg', 'gu': 'guj', 'he': 'heb', 'hi': 'hin', 'hr': 'hrv',
    'hu': 'hun', 'hy': 'arm', 'id': 'ind', 'is': 'ice', 'it': 'ita', 'ja': 'jpn', 'jv': 'jav', 'ka': 'geo',
    'km': 'khm', 'kn': 'kan', 'ko': 'kor', 'lo': 'lao', 'lt': 'lit', 'lv': 'lav', 'ml': 'mal', 'mr': 'mar',
    'ms': 'may', 'nb': 'nob', 'ne': 'nep', 'nl': 'dut', 'pl': 'pol', 'pt': 'por', 'ro': 'rum', 'ru': 'rus',
    'si': 'sin', 'sk': 'slo', 'sl': 'slv', 'sr': 'srp', 'su': 'sun', 'sv': 'swe', 'sw': 'swa', 'ta': 'tam',
    'te': 'tel', 'th': 'tha', 'tr': 'tur', 'uk': 'ukr', 'ur': 'urd', 'vi': 'vie', 'yue': 'chi', 'zu': 'zul',
}
_TERMINOLOGIC = {'ces': 'cs', 'deu': 'de', 'ell': 'el', 'eus': 'eu', 'fas': 'fa', 'fra': 'fr', 'hye': 'hy',
                 'isl': 'is', 'kat': 'ka', 'msa': 'ms', 'nld': 'nl', 'ron': 'ro', 'slk': 'sk', 'zho': 'cmn',
                 'nor': 'nb', 'nno': 'nb'}
FROM_ISO639_2 = dict({three: two for two, three in ISO639_2.items() if two != 'yue'}, **_TERMINOLOGIC)


def iso639_2(code):
    """The ISO 639-2 code for a language as Subtitld names it ("pt-br" is
    "por"); its own first part when there is none."""
    primary = str(code or '').replace('_', '-').split('-')[0].lower()
    return ISO639_2.get(primary, primary)


def _usf_color(value):
    """'#rrggbb' for a USF colour ("#AARRGGBB", "#RRGGBB" or a name), or ''."""
    value = str(value or '').strip()
    if value.startswith('#') and len(value) == 9:
        value = '#' + value[3:]
    return markup.color_hex(value)


def _usf_background(value):
    """'#rrggbb', or '#rrggbbaa' where it is not opaque, for a USF
    back-color ("#AARRGGBB", "#RRGGBB" or a name), or ''. A background keeps
    the alpha a colour drops: a caption's box is often partly see-through."""
    value = str(value or '').strip()
    if value.startswith('#') and len(value) == 9:
        alpha, value = value[1:3].lower(), '#' + value[3:]
        found = markup.color_hex(value)
        return found + ('' if not found or alpha == 'ff' else alpha)
    return markup.background_hex(value)


def _font_attributes(value):
    """A <font>'s attributes for a run's (colour, background): USF writes a
    colour as #RRGGBB and a background as #AARRGGBB, the alpha first."""
    attributes = {}
    if value.color:
        attributes['color'] = value.color
    if value.background:
        digits = value.background.lstrip('#')
        attributes['back-color'] = '#' + (digits[6:8] + digits[:6] if len(digits) == 8 else 'ff' + digits)
    for field, name in _FONT_EXTRAS:
        if getattr(value, field):
            attributes[name] = getattr(value, field)
    return attributes


def _inline_text(tag, karaoke=False):
    """The text of an element as tags: its inline formatting kept, <br/> a
    line break and, in a karaoke, each <k> a mark."""
    parts = []
    for child in tag.children:
        if isinstance(child, str):
            parts.append(str(child))
        elif karaoke and child.name == 'k':
            parts.append(_K_MARK)
        elif child.name == 'br':
            parts.append('\n')
        elif child.name == 'ruby':
            said = ''.join(f' {name}="{str(child.get(attribute)).strip()}"' for name, attribute in _RUBY_EXTRAS
                           if str(child.get(attribute) or '').strip())
            parts.append(f'<ruby{said}>' + _inline_text(child, karaoke) + '</ruby>')
        elif child.name in _INLINE:
            parts.append(f'<{child.name}>' + _inline_text(child, karaoke) + f'</{child.name}>')
        elif child.name == 'font':
            # Its colour, and the italic, weight and underline USF's plans
            # give it and some tools write.
            opening, closing = '', ''
            color, background = _usf_color(child.get('color')), _usf_background(child.get('back-color'))
            # Subtitld's own, as markup writes them (edge_color is edge-color).
            said = [('color', color), ('background', background)] + \
                [(field.replace('_', '-'), str(child.get(name) or '').strip()) for field, name in _FONT_EXTRAS]
            attributes = ''.join(f' {name}="{value}"' for name, value in said if value)
            if attributes:
                opening, closing = f'<font{attributes}>', '</font>'
            for name, on in (('i', _yes(child.get('italic'))), ('b', _bold(child)), ('u', _yes(child.get('underline')))):
                if on:
                    opening, closing = opening + f'<{name}>', f'</{name}>' + closing
            parts.append(opening + _inline_text(child, karaoke) + closing)
        else:
            parts.append(_inline_text(child, karaoke))
    return ''.join(parts)


def _karaoke_marked(pieces, length):
    """A timed subtitle's text with a mark where each <k> goes, and the
    <k>s' attributes in order: a piece's length in milliseconds, a pause's,
    and what is left of the subtitle after its last piece. What the first
    piece starts with that places the subtitle stays first."""
    lead, first = markup.split_lead(pieces[0]['text'])
    out, marks, at = [lead], [], 0
    for number, piece in enumerate(pieces):
        start = max(at, round(float(piece['start']) * 1000))
        if start > at:
            out.append(_K_MARK)
            marks.append({'t': str(start - at)})
        end = max(start, round(float(piece['end']) * 1000))
        mark = {'t': str(end - start)}
        if piece.get('effect') in EFFECTS:
            mark[SUBTITLDCC_EFFECT] = piece['effect']
        if piece.get('level') in LEVELS:
            mark[SUBTITLDCC_LEVEL] = piece['level']
        out.append(_K_MARK + (first if number == 0 else piece['text']))
        marks.append(mark)
        at = end
    if round(length * 1000) > at:
        out.append(_K_MARK)
        marks.append({'t': str(round(length * 1000) - at)})
    return ''.join(out), marks


def _place_marks(element, marks):
    """Each mark in the text of `element` a <k> with the next of `marks` (an iterator)."""
    children = []
    for child in element.children:
        if isinstance(child, xmltree.Element):
            _place_marks(child, marks)
            children.append(child)
        elif _K_MARK not in child:
            children.append(child)
        else:
            for number, part in enumerate(str(child).split(_K_MARK)):
                if number:
                    children.append(xmltree.Element('k', next(marks, {'t': '0'})))
                if part:
                    children.append(xmltree.Text(part))
    element.children = children


def _karaoke_pieces(text, marks):
    """A subtitle's timed pieces from its karaoke's text, a mark where each
    <k> was, and the <k>s' attributes (karaoke.marked_pieces)."""
    lengths = []
    for mark in marks:
        try:
            length = max(0, round(float(mark.get('t') or 0))) / 1000
        except ValueError:
            length = 0.0
        extras = {}
        if mark.get(SUBTITLDCC_EFFECT) in EFFECTS:
            extras['effect'] = mark[SUBTITLDCC_EFFECT]
        if mark.get(SUBTITLDCC_LEVEL) in LEVELS:
            extras['level'] = mark[SUBTITLDCC_LEVEL]
        lengths.append((length, extras))
    return karaoke.marked_pieces(text, lengths)


def _yes(value):
    return str(value or '').strip().lower() in ('yes', 'true', '1')


def _bold(element):
    """Whether a <font> or <fontstyle> is bold: bold="yes", or a weight of
    bold, bolder or 600 and more."""
    weight = str(element.get('weight') or '').strip().lower()
    return _yes(element.get('bold')) or weight in ('bold', 'bolder') or (weight.isdigit() and int(weight) >= 600)


def _extract_inline_text(tag, style=None, karaoke=False):
    """Return the text of a <text> element: its formatting as tags, its
    position as an {\\anN} code before them. `style`, the named style it
    uses ({'italic', 'bold', 'underline', 'color', 'alignment'}), formats
    all of it, and places it where the text says nowhere. In a karaoke, each
    <k> is a mark."""
    text = _inline_text(tag, karaoke).strip()
    style = style or {}
    for name in ('u', 'b', 'i'):
        if style.get({'i': 'italic', 'b': 'bold', 'u': 'underline'}[name]):
            text = f'<{name}>{text}</{name}>'
    if style.get('color'):
        text = f'<font color="{style["color"]}">{text}</font>'
    if style:
        text = markup.from_spans(markup.spans(text))
    alignment = str(tag.get('alignment') or style.get('alignment') or '').lower()
    keypad = {name.lower(): key for key, name in markup.KEYPAD_NAMES.items()}.get(alignment)
    if keypad and keypad != 2:
        text = markup.with_alignment('', keypad) + text
    return text


def format_time(seconds):
    """USF time for ``seconds``: "HH:MM:SS.mmm", to the nearest millisecond."""
    total = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total, 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}'


def parse_time(text):
    """Seconds from a USF time ("HH:MM:SS.mmm"; hours and minutes may be left out, the fraction may have
    any number of digits). Subtitld used to write times 1 ms early, and a start of 0 as 23:59:59.999:
    that value reads as 0 again; the 1 ms is left as it is."""
    text = str(text).strip()
    if text == '23:59:59.999':
        return 0.0
    whole, _dot, fraction = text.partition('.')
    seconds = 0
    for part in whole.split(':'):
        seconds = seconds * 60 + int(part or 0)
    millis = int(round(float('0.' + fraction) * 1000)) if fraction else 0
    return (seconds * 1000 + millis) / 1000


def _parse_numeric(value, caster):
    try:
        return caster(value)
    except (TypeError, ValueError):
        return None


class USFReader():
    """USFReader class. `language_of(code, name)` gives the code a
    language's block and translations go by (by default its code)."""
    def __init__(self, *args, language_of=None, **kwargs):
        super(USFReader, self).__init__(*args, **kwargs)
        self.language_of = language_of or (lambda code, name: code)
        self.metadata = {}
        self.language = None
        self.speakers = {}  # name -> {'color': '#RRGGBB'}
        self.origin = None  # {'share_id', 'version'} when the file came from subtitld.cc
        self.source_language = None  # what the media speaks, when the file says
        self.video_url = None  # where its video was downloaded from, when the file says
        self.canvas = None  # what its audio file is shown with (modules.canvas), when it says
        self.has_embedded_images = False
        self.has_embedded_audio_clips = False
        self._styles = {}   # name -> {'italic', 'bold', 'underline', 'color', 'alignment'}

    def detect(self, content):
        """Function to return if this is a USF file"""
        return '<usfsubtitles' in content.lower()

    def read(self, content):
        """Parse USF content (bytes, read in the encoding the XML declares,
        or text) and return a list of subtitle dicts.

        Populates self.metadata, self.language and self.speakers as a side
        effect so the caller can reflect title/author/date/language and the
        per-speaker colors back into session state. Raises ValueError for
        a document that is not USF.
        """
        self.metadata = {}
        self.language = None
        self.speakers = {}
        self.origin = None
        self.source_language = None
        self.video_url = None
        self.canvas = None
        self.mark_categories = {}
        self.theme = None
        self.quality = None
        self.review_settings = None
        self.glossaries = None
        self.video_layers = []
        self.has_embedded_images = False
        self.has_embedded_audio_clips = False
        self._styles = {}

        soup = xmltree.parse(content, prefixes={SUBTITLDCC_NAMESPACE: 'subtitldcc'})
        if soup.find('USFSubtitles') is None:
            root = next((tag.name for tag in soup.iter()), None)
            raise ValueError(f'Not a USF document: it is <{root}>, not <USFSubtitles>' if root else
                             'Not a USF document: there is no XML in it')

        meta = soup.find('metadata')
        if meta:
            for key in ('title', 'date'):
                tag = meta.find(key)
                if tag and tag.text:
                    self.metadata[key] = tag.text.strip()
            comment = meta.find('comment', recursive=False)
            if comment and comment.text:
                self.metadata['description'] = comment.text.strip()
            rights = meta.find(SUBTITLDCC_COPYRIGHT)
            if rights is not None and rights.namespace == SUBTITLDCC_NAMESPACE and rights.text:
                self.metadata['copyright'] = rights.text.strip()
            lang = meta.find('language', recursive=False)
            if lang and lang.attrs.get('code'):
                self.language = self.language_of(lang.attrs['code'], lang.text.strip())
            author = meta.find('author')
            if author:
                name = author.find('name')
                if name and name.text:
                    self.metadata['author'] = name.text.strip()
            origin = meta.find('origin')
            if origin is not None and origin.namespace == SUBTITLDCC_NAMESPACE and origin.attrs.get('share-id'):
                self.origin = {
                    'share_id': origin.attrs['share-id'],
                    'version': _parse_numeric(origin.attrs.get('version'), int),
                }
            spoken = meta.find(SUBTITLDCC_SOURCE_LANGUAGE)
            if spoken is not None and spoken.namespace == SUBTITLDCC_NAMESPACE and spoken.attrs.get('code'):
                self.source_language = self.language_of(spoken.attrs['code'], spoken.text.strip())
            link = meta.find(SUBTITLDCC_VIDEO_LINK)
            if link is not None and link.namespace == SUBTITLDCC_NAMESPACE:
                self.video_url = web_link(link.attrs.get('href')) or None
            shown = meta.find(SUBTITLDCC_CANVAS)
            if shown is not None and shown.namespace == SUBTITLDCC_NAMESPACE:
                self.canvas = canvas_module.from_attributes(shown.attrs, shown.text)
            theme = meta.find(SUBTITLDCC_THEME_TABLE)
            if theme is not None and theme.namespace == SUBTITLDCC_NAMESPACE and theme.attrs.get('id'):
                try:
                    body = json.loads(theme.text or '{}')
                except ValueError:
                    body = {}
                body = body if isinstance(body, dict) else {}
                self.theme = dict(body, id=theme.attrs['id'], version=theme.attrs.get('version') or '')
            quality = meta.find(SUBTITLDCC_QUALITY)
            if quality is not None and quality.namespace == SUBTITLDCC_NAMESPACE:
                try:
                    body = json.loads(quality.text or '{}')
                except ValueError:
                    body = None
                self.quality = body if isinstance(body, dict) and isinstance(body.get('tracks'), dict) else None
            review_settings = meta.find(SUBTITLDCC_REVIEW_SETTINGS)
            if review_settings is not None and review_settings.namespace == SUBTITLDCC_NAMESPACE:
                try:
                    self.review_settings = review.clean_settings(json.loads(review_settings.text or '{}'))
                except ValueError:
                    self.review_settings = None
            glossaries = meta.find(SUBTITLDCC_GLOSSARIES)
            if glossaries is not None and glossaries.namespace == SUBTITLDCC_NAMESPACE:
                try:
                    self.glossaries = glossary.clean_project(json.loads(glossaries.text or '[]'))
                except ValueError:
                    self.glossaries = None
            layers = meta.find(SUBTITLDCC_VIDEO_LAYERS)
            if layers is not None and layers.namespace == SUBTITLDCC_NAMESPACE:
                for entry in layers.find_all(SUBTITLDCC_VIDEO_LAYER):
                    layer = _read_video_layer(entry)
                    if layer is not None:
                        self.video_layers.append(layer)
            table = meta.find(SUBTITLDCC_MARK_CATEGORIES)
            if table is not None and table.namespace == SUBTITLDCC_NAMESPACE:
                for entry in table.find_all('category'):
                    if entry.attrs.get('id'):
                        self.mark_categories[entry.attrs['id']] = {'name': entry.attrs.get('name') or entry.attrs['id'],
                                                                   'color': entry.attrs.get('color') or ''}

        for style in soup.select('styles', 'style'):
            name = style.attrs.get('name')
            if not name:
                continue
            # How the style formats and places a text that uses it.
            look = {}
            fontstyle = style.find('fontstyle')
            if fontstyle is not None:
                look = {'italic': _yes(fontstyle.get('italic')), 'bold': _bold(fontstyle),
                        'underline': _yes(fontstyle.get('underline')), 'color': _usf_color(fontstyle.get('color'))}
                if look['color'] == '#ffffff':
                    look['color'] = ''
            position = style.find('position')
            if position is not None:
                if position.get('alignment'):
                    look['alignment'] = position.get('alignment')
                # The margins, what they are measured against and the
                # rotations the style places its texts by, which a text of
                # its own may say again.
                placed = subtitld_position.from_usf(position.attrs)
                if placed.any():
                    look['place'] = placed
            self._styles[name] = {key: value for key, value in look.items() if value}
            if name == 'Default':
                continue
            entry = {}
            fontstyle = style.find('fontstyle')
            if fontstyle and fontstyle.attrs.get('color'):
                entry['color'] = fontstyle.attrs['color']
            avatar = style.find('avatar')
            if avatar and avatar.attrs.get('encoding') == 'base64' and avatar.text:
                try:
                    entry['image_bytes'] = base64.b64decode(avatar.text.strip())
                    self.has_embedded_images = True
                except Exception:
                    pass
            dub_elem = style.find('dubbing')
            if dub_elem:
                dub_data = {}
                for key in ('engine', 'voice'):
                    if key in dub_elem.attrs:
                        dub_data[key] = dub_elem.attrs[key]
                for key in ('rate', 'pitch'):
                    if key in dub_elem.attrs:
                        parsed = _parse_numeric(dub_elem.attrs[key], int)
                        if parsed is not None:
                            dub_data[key] = parsed
                # "Fit dub to subtitle duration". Absent means off, which is
                # what every project saved before the flag existed holds.
                if 'fit_to_subtitle' in dub_elem.attrs:
                    dub_data['fit_to_subtitle'] = (
                        str(dub_elem.attrs['fit_to_subtitle']).strip().lower() in ('true', '1', 'yes'))
                if dub_data:
                    entry['dubbing'] = dub_data
            if entry:
                self.speakers[name] = entry

        blocks = soup.find_all('subtitles')
        if not blocks:
            return sorted(self.video_layers, key=lambda sub: sub['start'])

        primary_block = blocks[0]
        primary_lang = self._block_language(primary_block)
        if primary_lang and not self.language:
            self.language = primary_lang

        subtitles_list = []
        for element in primary_block.find_all('subtitle', recursive=False):
            entry = self._parse_subtitle(element)
            if entry:
                subtitles_list.append(entry)
        subtitles_list.sort(key=lambda sub: sub['start'])

        # Each other language's subtitles go to the first's of their kind
        # that start with them (as Subtitld writes them), else the ones they
        # overlap most: blocks need not hold the same number.
        by_start = {}
        for primary_sub in subtitles_list:
            by_start.setdefault((cue_kinds.kind_of(primary_sub), round(primary_sub['start'], 3)), primary_sub)
        ordered = sorted(subtitles_list, key=lambda sub: sub['start'])
        starts = [sub['start'] for sub in ordered]

        def overlap(primary_sub, other):
            return min(primary_sub['end'], other['end']) - max(primary_sub['start'], other['start'])

        for block in blocks[1:]:
            lang = self._block_language(block)
            if not lang:
                continue
            for tr_sub in block.find_all('subtitle', recursive=False):
                translated = self._parse_subtitle(tr_sub, dubs=False)
                if not translated or not translated['text']:
                    continue
                kind = cue_kinds.kind_of(translated)
                best = by_start.get((kind, round(translated['start'], 3)))
                if best is None:
                    nearby = [sub for sub in ordered[max(0, bisect.bisect_right(starts, translated['start']) - 1):
                                                     bisect.bisect_left(starts, translated['end'])]
                              if cue_kinds.kind_of(sub) == kind]
                    best = max(nearby, key=lambda sub: overlap(sub, translated), default=None)
                    if best is not None and overlap(best, translated) <= 0:
                        best = None
                if best is not None:
                    translations = best.setdefault('translations', {})
                    translations[lang] = (translations[lang] + '\n' + text_of(translated)) if translations.get(lang) \
                        else text_of(translated)

        if self.video_layers:
            subtitles_list = sorted(subtitles_list + self.video_layers, key=lambda sub: sub['start'])
        # Titles of a file made before they had tracks may be over one another.
        cue_kinds.settle_titles(subtitles_list)
        return subtitles_list

    def _block_language(self, block):
        lang = block.find('language')
        if lang and lang.attrs.get('code'):
            return self.language_of(lang.attrs['code'], lang.text.strip())
        return None

    def _parse_subtitle(self, element, dubs=True):
        if 'start' not in element.attrs:
            return None
        start = parse_time(element.attrs['start'])
        if 'stop' in element.attrs:
            end = parse_time(element.attrs['stop'])
        elif 'duration' in element.attrs:
            end = start + parse_time(element.attrs['duration'])
        else:
            return None

        subtitle = {'start': start, 'end': max(start, round(end, 3))}
        if element.attrs.get(SUBTITLDCC_ID):
            subtitle['id'] = element.attrs[SUBTITLDCC_ID]
        if str(element.attrs.get(SUBTITLDCC_FORCED) or '').strip().lower() == 'true':
            subtitle['forced'] = True
        if str(element.attrs.get(SUBTITLDCC_HIDDEN) or '').strip().lower() == 'true':
            subtitle['hidden'] = True
        if element.attrs.get(SUBTITLDCC_DIRECTION) in ('ltr', 'rtl'):
            subtitle['direction'] = element.attrs[SUBTITLDCC_DIRECTION]
        if element.attrs.get(SUBTITLDCC_BIDI) in ('embed', 'override', 'isolate'):
            subtitle['bidi'] = element.attrs[SUBTITLDCC_BIDI]
        if element.attrs.get(SUBTITLDCC_WRITING) in subtitld_position.WRITING_MODES:
            subtitle['writing'] = element.attrs[SUBTITLDCC_WRITING]
        for key, attribute in ((appearance.OPACITY, SUBTITLDCC_OPACITY), (appearance.SCALE, SUBTITLDCC_SCALE),
                               (appearance.X, SUBTITLDCC_X), (appearance.Y, SUBTITLDCC_Y)):
            if element.attrs.get(attribute):
                appearance.store(subtitle, key, element.attrs[attribute])
        if element.attrs.get(SUBTITLDCC_LOOK):
            try:
                subtitld_look.store(subtitle, json.loads(element.attrs[SUBTITLDCC_LOOK]))
            except (ValueError, TypeError):
                pass
        if element.attrs.get(SUBTITLDCC_THEME):
            subtitle['theme'] = element.attrs[SUBTITLDCC_THEME]
        if element.attrs.get(SUBTITLDCC_ANIMATION):
            try:
                keyframes.store(subtitle, json.loads(element.attrs[SUBTITLDCC_ANIMATION]))
            except ValueError:
                pass
        if element.attrs.get(SUBTITLDCC_TRACKING):
            try:
                tracking.store(subtitle, json.loads(element.attrs[SUBTITLDCC_TRACKING]))
            except ValueError:
                pass
        kind = element.attrs.get(SUBTITLDCC_KIND)
        if kind == cue_kinds.MARK:
            subtitle['kind'] = kind
            subtitle['category'] = element.attrs.get(SUBTITLDCC_CATEGORY) or cue_kinds.DEFAULT_CATEGORY
            if _yes(element.attrs.get(SUBTITLDCC_OPEN_END)):
                subtitle['open_end'] = True
        elif kind == cue_kinds.TITLE:
            subtitle['kind'] = kind
            subtitle['title_theme'] = element.attrs.get(SUBTITLDCC_TITLE_THEME) or ''
            # Its track in the timeline, when it is above the first.
            if cue_kinds.layer_number(element.attrs.get(SUBTITLDCC_TITLE_LAYER)) > 1:
                subtitle['layer'] = cue_kinds.layer_number(element.attrs.get(SUBTITLDCC_TITLE_LAYER))
            try:
                settings = json.loads(element.attrs.get(SUBTITLDCC_TITLE_SETTINGS) or '{}')
            except ValueError:
                settings = {}
            subtitle['title_settings'] = settings if isinstance(settings, dict) else {}
            # Its own move, turn and size (title_themes.set_transform), when it has one.
            try:
                transform = json.loads(element.attrs.get(SUBTITLDCC_TITLE_TRANSFORM) or '{}')
            except ValueError:
                transform = {}
            if isinstance(transform, dict) and transform:
                subtitle['title_transform'] = transform
            # What it puts in its theme's other slots, and their translations.
            for attribute, key in ((SUBTITLDCC_TITLE_SLOTS, 'title_slots'),
                                   (SUBTITLDCC_TITLE_SLOT_TRANSLATIONS, 'title_slot_translations')):
                try:
                    value = json.loads(element.attrs.get(attribute) or '{}')
                except ValueError:
                    value = {}
                if isinstance(value, dict) and value:
                    subtitle[key] = value

        # Its texts, each formatted by the named style it uses unless that
        # style is its speaker's, as Subtitld names them (that one gives the
        # speaker's colour, not the text's).
        texts, speaker, places, marks = [], None, [], []
        for text_tag in element.find_all(['text', 'karaoke'], recursive=False):
            speaker = speaker or text_tag.attrs.get('speaker')
            style_name = text_tag.attrs.get('style')
            style = self._styles.get(style_name) if style_name and style_name != text_tag.attrs.get('speaker') else None
            timed = text_tag.name == 'karaoke' and text_tag.find('k') is not None
            if timed:
                # Each <k> a mark in its text, its length and Subtitld's
                # words on it kept in order.
                marks.extend(dict(k_tag.attrs) for k_tag in text_tag.find_all('k'))
            texts.append(_extract_inline_text(text_tag, style, karaoke=timed))
            # The text's own margins and rotations, else those of the style
            # it uses, as its alignment is taken.
            placed = subtitld_position.from_usf(text_tag.attrs)
            places.append(placed if placed.any() else (style or {}).get('place'))
        # One place for them all: the first text's.
        lead = markup.split_lead(texts[0])[0] if texts else ''
        placed = next((place for place in places if place and place.any()), None)
        if placed:
            subtitld_position.store(subtitle, placed)
        subtitle['text'] = lead + '\n'.join(markup.split_lead(text)[1] for text in texts if text)
        if marks:
            # Timed, the one karaoke of a subtitle; among other texts, its words.
            timed = _karaoke_pieces(subtitle['text'], marks) if len(texts) == 1 else None
            subtitle['text'] = timed or subtitle['text'].replace(_K_MARK, '')
        if 'kind' not in subtitle:
            subtitle['speaker'] = speaker or 'A'
        _read_review(element, subtitle)
        if not dubs:
            return subtitle

        dubs = []
        for dub_elem in element.find_all('dubbing', recursive=False):
            dub = {}
            for key, value in dub_elem.attrs.items():
                dub[key] = value
            for key in ('start', 'end'):
                if key in dub:
                    parsed = _parse_numeric(dub[key], float)
                    if parsed is not None:
                        dub[key] = parsed
            for key in ('rate', 'pitch'):
                if key in dub:
                    parsed = _parse_numeric(dub[key], int)
                    if parsed is not None:
                        dub[key] = parsed
            data_tag = dub_elem.find('data')
            if data_tag and data_tag.attrs.get('encoding') == 'base64' and data_tag.text:
                try:
                    dub['_embedded_bytes'] = base64.b64decode(data_tag.text.strip())
                    dub['_embedded_format'] = data_tag.attrs.get('format', 'wav')
                    self.has_embedded_audio_clips = True
                except Exception:
                    pass
            # Per-subclip data (independent subclips schema — see
            # dub_clip.py). Each <subclip> carries source coords (start,
            # end), timeline offset (offset), and an optional rate/raw_path
            # for ffmpeg-stretched subclips. Without persisting these the
            # split/stretch a user did is silently discarded on reload.
            segs = []
            for seg_elem in dub_elem.find_all('subclip', recursive=False):
                seg = {}
                for key, value in seg_elem.attrs.items():
                    seg[key] = value
                for key in ('start', 'end', 'offset'):
                    if key in seg:
                        parsed = _parse_numeric(seg[key], float)
                        if parsed is not None:
                            seg[key] = parsed
                if 'rate' in seg:
                    parsed = _parse_numeric(seg['rate'], int)
                    if parsed is not None:
                        seg['rate'] = parsed
                seg.setdefault('type', 'audio')
                segs.append(seg)
            if segs:
                dub['segments'] = segs
            dubs.append(dub)
        if dubs:
            subtitle['dubbing'] = dubs

        return subtitle


def _read_review(element, subtitle):
    """Give `subtitle` the review states and notes its <subtitle> holds."""
    if element.attrs.get(SUBTITLDCC_REVIEW):
        try:
            found = review.clean_states(json.loads(element.attrs[SUBTITLDCC_REVIEW]))
        except ValueError:
            found = {}
        if found:
            subtitle['review'] = found
    found = {}
    for number, tag in enumerate(element.find_all(SUBTITLDCC_NOTE, recursive=False)):
        if tag.namespace != SUBTITLDCC_NAMESPACE:
            continue
        note = {'text': tag.text}
        for key, attribute in _NOTE_ATTRIBUTES:
            value = tag.attrs.get(attribute)
            if value is None:
                continue
            if key in ('quote_start', 'quote_end'):
                value = _parse_numeric(value, int)
            elif key == 'resolved':
                value = True if _yes(value) else None
            if value is not None:
                note[key] = value
        # A note with no ID (or one already used) gets one when cleaned.
        note_id = tag.attrs.get('id')
        found[note_id if note_id and note_id not in found else f'#{number}'] = note
    found = review.clean_notes(found)
    if found:
        subtitle['notes'] = found


def _review_elements(subtitle):
    """The <subtitldcc:note>s of `subtitle`, threads in the order they were
    written, each followed by its answers."""
    out = []
    for thread_id, first, answers in review.threads(subtitle):
        for note_id, note in [(thread_id, first)] + answers:
            attrs = {'id': note_id}
            for key, attribute in _NOTE_ATTRIBUTES:
                value = note.get(key)
                if key == 'resolved':
                    value = 'true' if value is True else None
                if value is None or value == '':
                    continue
                attrs[attribute] = str(value)
            out.append(_own(SUBTITLDCC_NOTE, attrs, text=str(note.get('text') or '').replace('\r\n', '\n')))
    return out


def _video_layer_element(layer):
    """A video layer as its <subtitldcc:video-layer>."""
    attributes = {}
    if layer.get('id'):
        attributes['id'] = str(layer['id'])
    attributes.update({'start': format_time(float(layer['start'])), 'stop': format_time(float(layer['end'])),
                       'layer': str(cue_kinds.layer_of(layer))})
    body = {}
    if str(layer.get('text') or '').strip():
        body['label'] = str(layer['text']).strip()
    effects = video_layer_chain.clean(video_layer_chain.effects_of(layer))
    if effects:
        body['effects'] = effects
    region = cue_kinds.clean_region(layer.get('region'))
    if region:
        body['region'] = region
    if keyframes.of(layer):
        body['animation'] = keyframes.of(layer)
    # Its turn (modules.video_layer_place): an older app lays it unturned.
    if video_layer_place.rotation(layer):
        body['rotation'] = video_layer_place.rotation(layer)
    # Its opacity: an older app lays it opaque.
    if video_layer_place.opacity(layer) < 1.0:
        body['opacity'] = video_layer_place.opacity(layer)
    # A guide's track, or the copy a mask follows (modules.guides).
    if tracking.tracked(layer):
        body['tracking'] = tracking.stored(layer)
    # Guides: an older app reads one as a layer with no effect, drawing nothing.
    if cue_kinds.is_guide(layer):
        body['role'] = cue_kinds.GUIDE_ROLE
    # Masks (VIDEO_LAYERS_PLAN.md, Masks): an older app reads a drawn mask as a layer with no effect.
    elif cue_kinds.is_mask(layer):
        body['role'] = cue_kinds.MASK_ROLE
        shape = video_layer_masks.clean_shape(layer.get('mask_shape'))
        if shape:
            body['shape'] = shape
        points = video_layer_masks.clean_points(layer.get('mask_points'))
        if points:
            body['points'] = points
    else:
        link = video_layer_masks.clean_link(layer.get('mask'))
        if link:
            body['mask'] = link
    return _own(SUBTITLDCC_VIDEO_LAYER, attributes,
                text=json.dumps(body, ensure_ascii=False, separators=(',', ':'), sort_keys=True) if body else None)


def _read_video_layer(element):
    """The video layer a <subtitldcc:video-layer> is, or None for one with no
    times."""
    try:
        start, end = parse_time(element.attrs['start']), parse_time(element.attrs['stop'])
    except (KeyError, ValueError):
        return None
    try:
        body = json.loads(element.text or '{}')
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    settings = body.get('settings')
    # A layer written before piles has one 'effect' (an attribute) and its 'settings'.
    layer = cue_kinds.new_video_layer(start, max(start, end), layer=element.attrs.get('layer'),
                                      effect=element.attrs.get('effect') or '',
                                      settings=settings if isinstance(settings, dict) else None,
                                      effects=body.get('effects') if isinstance(body.get('effects'), list) else None,
                                      region=body.get('region'),
                                      text=body.get('label') if isinstance(body.get('label'), str) else '')
    if element.attrs.get('id'):
        layer['id'] = element.attrs['id']
    keyframes.store(layer, body.get('animation'))
    video_layer_place.adopt(layer)
    if isinstance(body.get('rotation'), (int, float)) and not isinstance(body.get('rotation'), bool):
        video_layer_place.set_rotation(layer, body['rotation'])
    if isinstance(body.get('opacity'), (int, float)) and not isinstance(body.get('opacity'), bool):
        appearance.store(layer, video_layer_place.OPACITY, body['opacity'])
    tracking.store(layer, body.get('tracking'))
    if body.get('role') == cue_kinds.GUIDE_ROLE:
        layer['role'] = cue_kinds.GUIDE_ROLE
    elif body.get('role') == cue_kinds.MASK_ROLE:
        layer['role'] = cue_kinds.MASK_ROLE
        shape = video_layer_masks.clean_shape(body.get('shape'))
        if shape:
            layer['mask_shape'] = shape
        points = video_layer_masks.clean_points(body.get('points'))
        if points:
            layer['mask_points'] = points
    else:
        link = video_layer_masks.clean_link(body.get('mask'))
        if link:
            layer['mask'] = link
    return layer


def _json(value):
    """`value` as Subtitld's attributes write JSON: compact, keys in order."""
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _own(name, attrs=None, text=None):
    """An element in Subtitld's namespace, written with its "subtitldcc" prefix."""
    return xmltree.Element(name, attrs, prefix='subtitldcc', namespace=SUBTITLDCC_NAMESPACE, text=text)


class USFWriter():
    """USFWriter class"""
    def __init__(self, *args, **kwargs):
        super(USFWriter, self).__init__(*args, **kwargs)

    def write(self, subtitles, speakers=None, language=None, metadata=None,
              embed_audio_clips=False, origin=None, names=None, source_language=None, mark_categories=None,
              theme=None, quality=None, review_settings=None, video_url=None, canvas=None, glossaries=None):
        """Serialize subtitles to USF XML.

        Parameters:
          subtitles: list of subtitle dicts (from session.SUBTITLE.segments).
          speakers:  dict name -> {'color': '#RRGGBB', 'image_bytes': bytes, ...}.
                     Emits one <style> per speaker; writes `speaker` + `style` on
                     <text>. If a speaker has `image_bytes`, embeds it inside the
                     <style> as <avatar encoding="base64" format="png">…</avatar>.
          language:  ISO language code for the primary <subtitles> block.
          metadata:  dict with optional 'title', 'author', 'date',
                     'description' and 'copyright' keys.
          embed_audio_clips: if True, reads each dub's WAV file from disk and
                     embeds base64 bytes as <data encoding="base64"> inside the
                     <dubbing> element.
          origin:    {'share_id', 'version'} of the subtitld.cc subtitle this
                     came from, so it can be published back as a new version.
          names:     {Subtitld's language code: its name}, written as each
                     <language>'s text beside its ISO 639-2 code.
          source_language: the language spoken in the media, when it is
                     known (it is not `language` once a translation is
                     inverted).
          mark_categories: {id: {'name', 'color'}} of the categories its
                     marks use (modules.cue_kinds.project_table).
          theme:     the subtitle theme it is drawn with and what was set
                     of it (modules.subtitle_styles.project_table).
          quality:   what the quality check checks it by, per track
                     (modules.quality_check.presets).
          review_settings: the project's review settings (modules.review).
          glossaries: copies of the glossaries the project uses
                      (modules.glossary).
          video_url: the web page or file link its video was downloaded
                     from.
          canvas:    what its audio file is shown with (modules.canvas),
                     for a project of a file with no picture.
        """
        speakers = speakers or {}
        metadata = metadata or {}
        names = names or {}

        def language_tag(code, tag_name='language', own=False):
            tag = (_own if own else xmltree.Element)(tag_name, {'code': iso639_2(code)})
            name = names.get(code) or names.get(str(code).lower().replace('_', '-'))
            if name:
                tag.children = [xmltree.Text(name)]
            return tag

        # The comment, root and line breaks Subtitld's USF files have always
        # started with.
        usf = xmltree.Element('USFSubtitles', {'version': '1.0'})
        meta_tag, styles_tag = xmltree.Element('metadata'), xmltree.Element('styles')
        usf.children = [xmltree.Text('\n'), meta_tag, xmltree.Text('\n'), styles_tag, xmltree.Text('\n')]

        if 'title' in metadata:
            meta_tag.append(xmltree.Element('title', text=str(metadata['title'])))
        author = xmltree.Element('author')
        author.append(xmltree.Element('name', text=str(metadata.get('author', 'Subtitld'))))
        meta_tag.append(author)
        if language:
            meta_tag.append(language_tag(language))
        if 'date' in metadata:
            meta_tag.append(xmltree.Element('date', text=str(metadata['date'])))
        if str(metadata.get('description') or '').strip():
            meta_tag.append(xmltree.Element('comment', text=str(metadata['description']).strip()))
        if str(metadata.get('copyright') or '').strip():
            meta_tag.append(_own(SUBTITLDCC_COPYRIGHT, text=str(metadata['copyright']).strip()))
        if (origin and origin.get('share_id')) or mark_categories or theme or quality or review_settings or glossaries \
                or any(subtitle.get('id') or subtitle.get('forced') or subtitle.get('kind')
                       or subtitle.get('notes') or subtitle.get('review')
                       or subtitle.get('hidden') or subtitle.get('look')
                       or subtitle.get('direction') or subtitle.get('bidi')
                       or subtitld_position.writing(subtitle)
                       or subtitle.get('animation') or subtitle.get('tracking')
                       or appearance.drawn(subtitle) is not None
                       for subtitle in subtitles) \
                or str(metadata.get('copyright') or '').strip() or source_language or web_link(video_url) or canvas:
            usf['xmlns:subtitldcc'] = SUBTITLDCC_NAMESPACE
        if origin and origin.get('share_id'):
            origin_tag = _own('origin')
            origin_tag['share-id'] = origin['share_id']
            if origin.get('version') is not None:
                origin_tag['version'] = str(origin['version'])
            meta_tag.append(origin_tag)
        if source_language:
            meta_tag.append(language_tag(source_language, SUBTITLDCC_SOURCE_LANGUAGE, own=True))
        if web_link(video_url):
            meta_tag.append(_own(SUBTITLDCC_VIDEO_LINK, {'href': web_link(video_url)}))
        if canvas:
            attributes, picture = canvas_module.to_attributes(canvas)
            meta_tag.append(_own(SUBTITLDCC_CANVAS, attributes, text=picture or None))
        if theme and theme.get('id'):
            body = {key: theme[key] for key in ('values', 'speakers') if theme.get(key)}
            meta_tag.append(_own(SUBTITLDCC_THEME_TABLE, {'id': theme['id'], 'version': str(theme.get('version') or '')},
                                 text=json.dumps(body, separators=(',', ':'), sort_keys=True)))
        if quality and quality.get('tracks'):
            meta_tag.append(_own(SUBTITLDCC_QUALITY, text=json.dumps(quality, ensure_ascii=False, separators=(',', ':'),
                                                                    sort_keys=True)))
        if review_settings:
            meta_tag.append(_own(SUBTITLDCC_REVIEW_SETTINGS, text=json.dumps(review_settings, separators=(',', ':'),
                                                                             sort_keys=True)))
        if glossaries:
            meta_tag.append(_own(SUBTITLDCC_GLOSSARIES, text=json.dumps(glossaries, ensure_ascii=False,
                                                                        separators=(',', ':'))))
        layers = [subtitle for subtitle in subtitles if cue_kinds.kind_of(subtitle) == cue_kinds.VIDEO]
        if layers:
            subtitles = [subtitle for subtitle in subtitles if cue_kinds.kind_of(subtitle) != cue_kinds.VIDEO]
            table = _own(SUBTITLDCC_VIDEO_LAYERS)
            for layer in layers:
                table.append(_video_layer_element(layer))
            meta_tag.append(table)
        if mark_categories:
            table = _own(SUBTITLDCC_MARK_CATEGORIES)
            for category_id, values in mark_categories.items():
                table.append(_own('category', {'id': category_id, 'name': str(values.get('name') or category_id),
                                               'color': str(values.get('color') or '')}))
            meta_tag.append(table)

        # No "Default" style: one would override the player's own look for
        # every subtitle (Subtitld's used to be pale blue, outlined in blue).

        for speaker_name, speaker_data in speakers.items():
            if speaker_name == 'Default':
                continue
            style = xmltree.Element('style', {'name': speaker_name})
            color = speaker_data.get('color') if isinstance(speaker_data, dict) else None
            if color:
                style.append(xmltree.Element('fontstyle', {'color': color}))
            image_bytes = speaker_data.get('image_bytes') if isinstance(speaker_data, dict) else None
            if image_bytes:
                style.append(xmltree.Element('avatar', {'encoding': 'base64', 'format': 'png'},
                                             text=base64.b64encode(image_bytes).decode('ascii')))
            dubbing_settings = speaker_data.get('dubbing') if isinstance(speaker_data, dict) else None
            if isinstance(dubbing_settings, dict):
                dub_tag = xmltree.Element('dubbing')
                for key in ('engine', 'voice'):
                    val = dubbing_settings.get(key)
                    if val:
                        dub_tag[key] = str(val)
                for key in ('rate', 'pitch'):
                    val = dubbing_settings.get(key)
                    if val is not None:
                        dub_tag[key] = str(val)
                # Written only when on, so files without the setting stay
                # byte-for-byte what they were.
                if dubbing_settings.get('fit_to_subtitle'):
                    dub_tag['fit_to_subtitle'] = 'true'
                if dub_tag.attrs:
                    style.append(dub_tag)
            styles_tag.append(style)

        primary = xmltree.Element('subtitles')
        if language:
            primary.append(language_tag(language))
        usf.append(primary)

        for subtitle in subtitles:
            primary.append(self._build_subtitle(usf, subtitle, speakers, embed_audio_clips=embed_audio_clips))

        translation_languages = []
        for subtitle in subtitles:
            for lang in subtitle.get('translations', {}):
                if lang and lang not in translation_languages and lang != language:
                    translation_languages.append(lang)

        for tr_lang in translation_languages:
            block = xmltree.Element('subtitles')
            block.append(language_tag(tr_lang))
            for subtitle in subtitles:
                block.append(self._build_subtitle(
                    usf,
                    subtitle,
                    speakers,
                    text_override=subtitle.get('translations', {}).get(tr_lang, ''),
                    include_dubs=False,
                ))
            usf.append(block)

        return xmltree.serialize([xmltree.Comment(' USF file generated by Subtitld '), usf])

    def _build_subtitle(self, usf, subtitle, speakers, text_override=None, include_dubs=True, embed_audio_clips=False):
        new_sub = xmltree.Element('subtitle', {'start': format_time(subtitle['start']), 'stop': format_time(subtitle['end'])})
        # Only in the language's own block: a translation's block repeats its
        # subtitles, and is matched to them by time when read.
        if text_override is None and subtitle.get('id'):
            new_sub[SUBTITLDCC_ID] = subtitle['id']
        if text_override is None and subtitle.get('forced'):
            new_sub[SUBTITLDCC_FORCED] = 'true'
        if text_override is None and subtitle.get('hidden'):
            new_sub[SUBTITLDCC_HIDDEN] = 'true'
        if text_override is None and subtitle.get('direction') in ('ltr', 'rtl'):
            new_sub[SUBTITLDCC_DIRECTION] = subtitle['direction']
        if text_override is None and subtitle.get('bidi') in ('embed', 'override', 'isolate'):
            new_sub[SUBTITLDCC_BIDI] = subtitle['bidi']
        if text_override is None and subtitld_position.writing(subtitle):
            new_sub[SUBTITLDCC_WRITING] = subtitld_position.writing(subtitle)
        if text_override is None and appearance.opacity(subtitle) != 1.0:
            new_sub[SUBTITLDCC_OPACITY] = f'{appearance.opacity(subtitle):g}'
        if text_override is None and appearance.scale(subtitle) != 1.0:
            new_sub[SUBTITLDCC_SCALE] = f'{appearance.scale(subtitle):g}'
        for attribute, amount in zip((SUBTITLDCC_X, SUBTITLDCC_Y), appearance.offset(subtitle)):
            if text_override is None and amount:
                new_sub[attribute] = f'{amount:g}'
        if text_override is None and subtitld_look.of(subtitle):
            new_sub[SUBTITLDCC_LOOK] = json.dumps(subtitld_look.of(subtitle), separators=(',', ':'), sort_keys=True)
        kind = cue_kinds.kind_of(subtitle)
        if text_override is None and kind == cue_kinds.SUBTITLE and subtitle.get('theme'):
            new_sub[SUBTITLDCC_THEME] = subtitle['theme']
        if text_override is None and keyframes.of(subtitle):
            new_sub[SUBTITLDCC_ANIMATION] = _json(keyframes.of(subtitle))
        if text_override is None and tracking.tracked(subtitle):
            new_sub[SUBTITLDCC_TRACKING] = _json(tracking.stored(subtitle))
        if text_override is None and review.states(subtitle):
            new_sub[SUBTITLDCC_REVIEW] = json.dumps(review.states(subtitle), separators=(',', ':'), sort_keys=True,
                                                    ensure_ascii=False)
        if kind != cue_kinds.SUBTITLE:
            # In a translation's block too: it is matched to its kind's.
            new_sub[SUBTITLDCC_KIND] = kind
        if text_override is None and kind == cue_kinds.MARK:
            new_sub[SUBTITLDCC_CATEGORY] = subtitle.get('category') or cue_kinds.DEFAULT_CATEGORY
            if subtitle.get('open_end'):
                new_sub[SUBTITLDCC_OPEN_END] = 'true'
        elif text_override is None and kind == cue_kinds.TITLE:
            if subtitle.get('title_theme'):
                new_sub[SUBTITLDCC_TITLE_THEME] = subtitle['title_theme']
            if cue_kinds.layer_of(subtitle) > 1:
                new_sub[SUBTITLDCC_TITLE_LAYER] = str(cue_kinds.layer_of(subtitle))
            if subtitle.get('title_settings'):
                new_sub[SUBTITLDCC_TITLE_SETTINGS] = json.dumps(subtitle['title_settings'], separators=(',', ':'),
                                                                sort_keys=True)
            if subtitle.get('title_transform'):
                new_sub[SUBTITLDCC_TITLE_TRANSFORM] = json.dumps(subtitle['title_transform'], separators=(',', ':'),
                                                                 sort_keys=True)
            if subtitle.get('title_slots'):
                new_sub[SUBTITLDCC_TITLE_SLOTS] = json.dumps(subtitle['title_slots'], separators=(',', ':'),
                                                             sort_keys=True, ensure_ascii=False)
            if subtitle.get('title_slot_translations'):
                new_sub[SUBTITLDCC_TITLE_SLOT_TRANSLATIONS] = json.dumps(
                    subtitle['title_slot_translations'], separators=(',', ':'), sort_keys=True, ensure_ascii=False)

        text_tag = xmltree.Element('text')
        # Marks and titles are nobody's lines.
        speaker = subtitle.get('speaker', 'A') if kind == cue_kinds.SUBTITLE else None
        if speaker:
            text_tag['speaker'] = speaker
            if speaker in speakers:
                text_tag['style'] = speaker

        text_value = text_of(subtitle) if text_override is None else text_override
        pieces = timed_pieces(subtitle) if text_override is None else None
        if pieces:
            length = float(subtitle.get('end', 0) or 0) - float(subtitle.get('start', 0) or 0)
            text_value, marks = _karaoke_marked(pieces, length)
        # A translation sits where the subtitle it translates does.
        self._append_text_with_breaks(usf, text_tag, text_value, subtitld_position.of(subtitle))
        if pieces:
            if any(len(mark) > 1 for mark in marks):
                usf['xmlns:subtitldcc'] = SUBTITLDCC_NAMESPACE
            _place_marks(text_tag, iter(marks))
            text_tag.name = 'karaoke'
        new_sub.append(text_tag)
        if text_override is None:
            for note_tag in _review_elements(subtitle):
                new_sub.append(note_tag)

        if include_dubs:
            for dub in subtitle.get('dubbing', []):
                dub_tag = xmltree.Element('dubbing')
                for key in ('engine', 'path', 'uid', 'voice', 'raw_path'):
                    if key in dub and dub[key] is not None:
                        dub_tag[key] = str(dub[key])
                for key in ('start', 'end', 'rate', 'pitch'):
                    if key in dub and dub[key] is not None:
                        dub_tag[key] = str(dub[key])
                # Persist independent subclips (the split/stretch list).
                # Without these elements the schema collapses on reload to
                # a single subclip synthesised from `dub['path']` — every
                # split or per-subclip stretch the user made is lost.
                for seg in dub.get('segments', []) or []:
                    seg_tag = xmltree.Element('subclip')
                    for key in ('type', 'path', 'raw_path'):
                        if key in seg and seg[key] is not None:
                            seg_tag[key] = str(seg[key])
                    for key in ('start', 'end', 'offset'):
                        if key in seg and seg[key] is not None:
                            seg_tag[key] = str(seg[key])
                    if seg.get('rate') is not None:
                        seg_tag['rate'] = str(seg['rate'])
                    dub_tag.append(seg_tag)
                if embed_audio_clips:
                    path = dub.get('path')
                    if path and os.path.isfile(path):
                        try:
                            with open(path, 'rb') as f:
                                raw = f.read()
                            dub_tag.append(xmltree.Element(
                                'data', {'encoding': 'base64',
                                         'format': os.path.splitext(path)[1].lstrip('.').lower() or 'wav'},
                                text=base64.b64encode(raw).decode('ascii')))
                        except Exception:
                            pass
                new_sub.append(dub_tag)

        return new_sub

    def _append_text_with_breaks(self, usf, text_tag, value, place=None):
        """The text into `text_tag` as USF writes it: formatting as inline
        elements, a reading as <ruby> and <rt>, line breaks as <br/>, the
        position as "alignment" and, for a subtitle placed more finely than
        the nine places, USF's margins, relative-to and rotations beside it.
        Other override codes it starts with, and karaoke codes anywhere,
        stay as they are written."""
        if not value:
            return
        lead, rest = markup.split_lead(str(value))
        keypad = markup.alignment(lead)
        if keypad != 2:
            text_tag['alignment'] = markup.KEYPAD_NAMES[keypad]
        for name, attribute in subtitld_position.to_usf(place or subtitld_position.NOWHERE).items():
            text_tag[name] = attribute
        other = markup.with_alignment(lead, 2)
        if other:
            text_tag.append(xmltree.Text(other))
        for group in markup.ruby_groups(markup.spans(rest, keep=_KARAOKE)):
            if group[0] == 'plain':
                self._append_runs(usf, text_tag, group[1])
                continue
            base, reading = group[1], group[2]
            if not ''.join(run for run, _style in base) or not ''.join(run for run, _style in reading):
                # A base with no reading, or a reading with no base, is the
                # text it is.
                self._append_runs(usf, text_tag, base + reading)
                continue
            said = markup.ruby_attributes(group)
            attributes = {name: getattr(said, field) for field, name in _RUBY_EXTRAS if getattr(said, field)}
            if attributes:
                usf['xmlns:subtitldcc'] = SUBTITLDCC_NAMESPACE
            ruby = xmltree.Element('ruby', attributes)
            self._append_runs(usf, ruby, base)
            rt = xmltree.Element('rt')
            self._append_runs(usf, rt, reading)
            ruby.append(rt)
            text_tag.append(ruby)

    def _append_runs(self, usf, parent, runs):
        """`runs` ([(text, markup.Style)]) into `parent`: each run's
        formatting as inline elements around it, opened once for as long as
        it lasts, and a line break as <br/>."""
        stack = []                                    # [((name, value), element)]
        for run, style in runs:
            wanted = markup.tags_for(style)
            keep = 0
            while keep < len(stack) and stack[keep][0] in wanted:
                keep += 1
            del stack[keep:]
            kept = [item for item, _element in stack]
            for item in sorted((item for item in wanted if item not in kept), key=lambda item: markup.TAG_ORDER.index(item[0])):
                attributes = _font_attributes(item[1]) if item[0] == 'font' else {}
                if any(name.startswith('subtitldcc:') for name in attributes):
                    # A run only Subtitld's namespace can hold: the file says
                    # what that namespace is, wherever the run turns up.
                    usf['xmlns:subtitldcc'] = SUBTITLDCC_NAMESPACE
                element = xmltree.Element(item[0], attributes)
                (stack[-1][1] if stack else parent).append(element)
                stack.append((item, element))
            inner = stack[-1][1] if stack else parent
            for index, line in enumerate(run.split('\n')):
                if index:
                    inner.append(xmltree.Element('br'))
                if line:
                    inner.append(xmltree.Text(line))
