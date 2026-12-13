# Subtitle Edit as a test oracle

Subtitle Edit's library (libse) is the best description there is of most of
the formats it reads: many were worked out from files, and its "Unknown"
layouts exist nowhere else. This builds a small console program on libse,
in Docker, so nothing is installed on the host:

- `run.sh gen DIR`: one file for every format class Subtitle Edit writes,
  the same four-cue subtitle each time (Program.cs), and `manifest.json`;
- `run.sh read FILE...`: for each file, the class Subtitle Edit detects and
  the cues it reads, as a JSON line.

On top of it:

- `make_fixtures.py` remakes `tests/formats_se` (the files and
  `expected.json`, what Subtitle Edit reads back from each);
- `check_written.py [LAYOUT_ID...]` writes each layout
  (`modules.layouts`) with Subtitld and has Subtitle Edit read it back.

Both need `SE_SOURCE`, a checkout of
https://github.com/SubtitleEdit/subtitleedit (the fixtures were made at
3427722). The build is cached in `SE_ORACLE_CACHE`
(`~/.cache/subtitld-se-oracle` by default). The image is
`mcr.microsoft.com/dotnet/sdk:10.0`.

`tests/test_formats_se.py` needs none of this: it reads the files made.
