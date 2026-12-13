"""Shared by test_formats_se.py and the oracle checks: Subtitle Edit's own
files for each of its formats (tests/formats_se, made by tests/se_oracle)
and what Subtitle Edit reads back from them, compared with what Subtitld
reads.

Import it after the suite has set up its off-screen Qt and scratch config
directories, like the other suites do.

The comparison is of what both programs can agree on: the number of cues,
their times (to 21 ms: a frame at 25 fps is 40, so a time read as the
wrong frame fails) and their words. Styling, line breaks and letter case
are left out, as many of these layouts carry none of them or carry them
differently (a caption log in capitals, two lines joined with "//").
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent / 'formats_se'
EXPECTED = json.loads((HERE / 'expected.json').read_text(encoding='utf-8'))
TOLERANCE = 0.021

# The subtitle tests/se_oracle/Program.cs writes in every format.
SAMPLE = [(1.0, 3.52), (4.0, 6.24), (10.48, 12.0), (3723.04, 3725.52)]

_TAGS = re.compile(r'<[^>]*>|\{\\[^}]*\}')


def words(text):
    """A cue's text as compared: no tags, no line breaks, one space between
    words, case folded."""
    return ' '.join(_TAGS.sub(' ', str(text or '')).replace('\\N', ' ').split()).casefold()


def compare(got, want, tolerance=TOLERANCE):
    """None when the cues `got` ([{'start', 'end', 'text'}]) are the cues
    `want` (Subtitle Edit's), else why not."""
    got = sorted(got, key=lambda cue: float(cue['start']))
    if len(got) != len(want):
        return f'{len(got)} cues, Subtitle Edit reads {len(want)}'
    for index, (mine, theirs) in enumerate(zip(got, want), 1):
        for key in ('start', 'end'):
            # A time the reference leaves out (None: a layout of starts
            # only, whose ends each program makes up) is not compared.
            if theirs.get(key) is None:
                continue
            if mine.get(key) is None:
                return f'cue {index} has no {key}'
            # A time the layout does not carry (an end in a format of
            # starts only) is made up by each program its own way: only
            # where Subtitle Edit gets the written time back must we.
            written = SAMPLE[index - 1][key == 'end'] if index <= len(SAMPLE) else None
            if written is not None and abs(float(theirs[key]) - written) > tolerance:
                continue
            if abs(float(mine[key]) - float(theirs[key])) > tolerance:
                return f'cue {index} {key} {mine.get(key)} where Subtitle Edit reads {theirs[key]}'
        if words(mine.get('text')) != words(theirs['text']):
            return f'cue {index} text {words(mine.get("text"))!r} where Subtitle Edit reads {words(theirs["text"])!r}'
    return None
