"""How long a subtitle's text is, and where its lines are best broken.

Lengths are counted on the text as it reads (modules.markup.plain): tags
and override codes are not characters. Netflix counts a Latin letter, a
space or a punctuation mark as half a character in Japanese and Korean
(`half_width`): any narrow or half-width character (Unicode's East Asian
Width "Na" and "H") counts half then.

A text is broken again by `rebreak()`: its words are kept, and so are its
tags, where they were; only the spaces and line breaks between words
change. Of the ways the words fit in the lines allowed, the one chosen has
the lines most alike in length, does not end a line on a word that leads
into the next (an article, a preposition, a conjunction: `LEADING_WORDS`)
and, where two lines are needed, makes the top one the shorter.
"""

import itertools
import re
import unicodedata

from subtitld.modules import markup

# Words a line should not end on: they belong with the words after them.
# Netflix, Amazon and the BBC ask for this; the lists are each language's
# articles, common prepositions, conjunctions and possessives.
LEADING_WORDS = {
    'en': {'a', 'an', 'the', 'and', 'or', 'but', 'nor', 'of', 'to', 'in', 'on', 'at', 'by', 'for', 'from', 'with',
           'into', 'onto', 'upon', 'about', 'than', 'my', 'your', 'its', 'our', 'their', 'because'},
    'pt': {'o', 'a', 'os', 'as', 'um', 'uma', 'uns', 'umas', 'e', 'ou', 'mas', 'de', 'do', 'da', 'dos', 'das', 'em',
           'no', 'na', 'nos', 'nas', 'por', 'pelo', 'pela', 'pelos', 'pelas', 'para', 'pra', 'com', 'sem', 'que',
           'se', 'meu', 'minha', 'seu', 'sua', 'nosso', 'nossa', 'ao', 'aos', 'à', 'às', 'num', 'numa', 'porque'},
    'es': {'el', 'la', 'los', 'las', 'un', 'una', 'unos', 'unas', 'y', 'e', 'o', 'u', 'pero', 'de', 'del', 'al', 'en',
           'por', 'para', 'con', 'sin', 'que', 'si', 'mi', 'tu', 'su', 'mis', 'tus', 'sus', 'nuestro', 'nuestra',
           'porque', 'a'},
    'fr': {'le', 'la', 'les', "l'", 'un', 'une', 'des', 'du', 'de', "d'", 'et', 'ou', 'mais', 'à', 'au', 'aux', 'en',
           'dans', 'par', 'pour', 'avec', 'sans', 'sur', 'sous', 'que', "qu'", 'si', 'mon', 'ma', 'mes', 'ton', 'ta',
           'tes', 'son', 'sa', 'ses', 'notre', 'votre', 'leur', 'ce', 'cet', 'cette', 'ces', 'parce'},
    'it': {'il', 'lo', 'la', 'i', 'gli', 'le', 'un', 'uno', 'una', 'e', 'o', 'ma', 'di', 'del', 'della', 'dei', 'delle',
           'a', 'al', 'alla', 'da', 'in', 'nel', 'nella', 'con', 'su', 'per', 'tra', 'fra', 'che', 'se', 'mio', 'mia',
           'tuo', 'tua', 'suo', 'sua', 'perché'},
    'de': {'der', 'die', 'das', 'den', 'dem', 'des', 'ein', 'eine', 'einen', 'einem', 'einer', 'und', 'oder', 'aber',
           'von', 'zu', 'zum', 'zur', 'in', 'im', 'an', 'am', 'auf', 'aus', 'bei', 'mit', 'nach', 'für', 'über',
           'unter', 'vor', 'dass', 'wenn', 'weil', 'mein', 'meine', 'dein', 'deine', 'sein', 'seine', 'ihr', 'ihre'},
    'nl': {'de', 'het', 'een', 'en', 'of', 'maar', 'van', 'in', 'op', 'aan', 'met', 'voor', 'naar', 'bij', 'om', 'dat',
           'als', 'mijn', 'jouw', 'zijn', 'haar', 'ons', 'onze', 'omdat'},
}

_SPACE = re.compile(r'\s+')


def language_base(language):
    """'pt' of 'pt-br', 'en' of 'en_US'."""
    return re.split(r'[-_]', str(language or '').lower())[0]


def counts_half(character):
    return unicodedata.east_asian_width(character) in ('Na', 'H')


def length(text, half_width=False):
    """How many characters `text` (plain, as it reads) counts, line breaks
    not counted."""
    text = (text or '').replace('\n', '')
    if not half_width:
        return len(text)
    return sum(0.5 if counts_half(character) else 1 for character in text)


def plain_lines(text):
    """The lines of a subtitle's text as they read."""
    return markup.plain(text or '').split('\n')


def words_of(text):
    """The words of `text` as it reads, for words per minute."""
    return [word for word in _SPACE.split(markup.plain(text or '')) if word]


def ends_on_leading_word(line, language):
    words = LEADING_WORDS.get(language_base(language))
    if not words:
        return False
    tokens = [token for token in _SPACE.split(line.strip()) if token]
    if not tokens:
        return False
    last = tokens[-1].lower()
    # "l'" and "qu'" end a word in French: they are written joined.
    return last.strip('.,;:!?…"“”«»()[]') in words and not re.search(r'[.,;:!?…]$', last)


# --------------------------------------------------------------------------- #
# Breaking a text into lines                                                   #
# --------------------------------------------------------------------------- #
def _words_with_places(text):
    """The words of `text` (with its markup) as [(first, last)] raw indexes
    of their visible characters, and the visible characters by raw index."""
    visible = _visible(text)
    words, current = [], None
    for index, character in visible:
        if character.isspace():
            if current is not None:
                words.append(current)
                current = None
        else:
            current = [index, index] if current is None else [current[0], index]
    if current is not None:
        words.append(current)
    return words


def _visible(text):
    """[(raw index, character)] of `text` outside its tags and override codes."""
    out, position = [], 0
    for match in markup._TOKEN.finditer(text):
        out += [(index, text[index]) for index in range(position, match.start())]
        position = match.end()
    return out + [(index, text[index]) for index in range(position, len(text))]


def layouts(words, max_lines):
    """Every way of putting `words` (a list) in 1..max_lines lines: tuples of
    the indexes of the words that start a new line."""
    count = len(words)
    for lines in range(1, max(1, max_lines) + 1):
        if lines > count:
            break
        for cuts in itertools.combinations(range(1, count), lines - 1):
            yield cuts


def _lines_of(words, cuts):
    bounds = (0,) + tuple(cuts) + (len(words),)
    return [' '.join(words[bounds[i]:bounds[i + 1]]) for i in range(len(bounds) - 1)]


def best_layout(words, max_chars, max_lines, language=None, half_width=False, prefer_one_line=False,
                fits=None):
    """The best place for the line breaks between `words` (plain strings):
    the indexes of the words that start a new line, or None when the words
    do not fit. `fits(line)` says whether a line is short enough, when the
    width is measured some other way than by `max_chars`."""
    if not words:
        return ()
    if fits is None:
        def fits(line):
            return not max_chars or length(line, half_width) <= max_chars
    best, best_cost = None, None
    # More than a dozen words in three lines are tried all the same: a
    # subtitle has few.
    for cuts in layouts(words, max_lines):
        lines = _lines_of(words, cuts)
        if not all(fits(line) for line in lines):
            continue
        sizes = [length(line, half_width) for line in lines]
        cost = (max(sizes) - min(sizes)) if len(sizes) > 1 else 0
        cost += sum(10 for line in lines[:-1] if ends_on_leading_word(line, language))
        # A sentence ending inside a line rather than at its end reads worse.
        cost += sum(4 for line in lines for word in line.split(' ')[:-1] if re.search(r'[.!?…]$', word))
        if len(sizes) == 2 and sizes[0] > sizes[1]:
            cost += 1
        if prefer_one_line:
            cost += 1000 * (len(lines) - 1)
        else:
            cost += 2 * (len(lines) - 1)
        if best_cost is None or cost < best_cost:
            best, best_cost = cuts, cost
    return best


def rebreak(text, max_chars, max_lines, language=None, half_width=False, prefer_one_line=False, fits=None):
    """`text` (with its markup) with its lines broken by `best_layout()`, or
    None when its words cannot fit."""
    places = _words_with_places(text)
    if not places:
        return None
    words = [''.join(character for index, character in _visible(text[first:last + 1]))
             for first, last in places]
    cuts = best_layout(words, max_chars, max_lines, language, half_width, prefer_one_line, fits)
    if cuts is None:
        return None
    out = [text[:places[0][0]]]
    for number, (first, last) in enumerate(places):
        out.append(text[first:last + 1])
        if number + 1 < len(places):
            between = text[last + 1:places[number + 1][0]]
            # What lies between two words: spaces, and maybe tags. The
            # spaces become one space or one line break; the tags stay.
            separator = '\n' if number + 1 in cuts else ' '
            tags = ''.join(match.group(0) for match in markup._TOKEN.finditer(between))
            out.append(_place_separator(between, tags, separator))
    out.append(text[places[-1][1] + 1:])
    return ''.join(out)


def _place_separator(between, tags, separator):
    """The text between two words with its whitespace made `separator`: a
    closing tag stays before it, an opening one after."""
    if not tags:
        return separator
    before, after, seen_space, position = [], [], False, 0
    for match in markup._TOKEN.finditer(between):
        if any(character.isspace() for character in between[position:match.start()]):
            seen_space = True
        (after if seen_space else before).append(match.group(0))
        position = match.end()
    return ''.join(before) + separator + ''.join(after)
