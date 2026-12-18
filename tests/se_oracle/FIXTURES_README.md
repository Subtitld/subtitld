# Subtitle Edit's files, one a format

Made by Subtitle Edit's own library (libse) with `tests/se_oracle/make_fixtures.py`:
the same four-cue subtitle written in every layout Subtitle Edit writes, and in
`expected.json` what Subtitle Edit reads back from each file (the format it
detects and the cues). `manifest.json` lists every format class Subtitle Edit
registers, with the ones it does not write left without a file.

`tests/test_formats_se.py` opens each file with Subtitld and compares.

These files are output of Subtitle Edit (https://github.com/SubtitleEdit/subtitleedit),
used under its licence:

    MIT License

    Copyright (c) 2026 Nikolaj Olsson

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
