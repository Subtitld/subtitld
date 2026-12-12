"""Layouts: the subtitle formats that are each one way of laying out times
and text in a file, the long tail Subtitle Edit has collected (its
"Unknown" ones, the vendors' text and XML exports, the CSV dialects...).

Each is a `Layout`: a name, its extensions, how to tell a file of it
(`sniff`), how to read it and, where the layout can be written, how to
write it. The family modules in this package register theirs when the
package is loaded (`FAMILIES`); session.py adds them to its tables, so a
layout is a format like the others: opened by file_io, offered for export,
listed by `subtitld formats` and counted by `subtitld formats --parity`
(modules.layouts.parity).

Rules for a family module:
- it imports only modules that need no Qt and no session (markup, srt,
  legacy, generic_text's helpers, the helpers in .common), as session.py
  loads this package;
- `read(data, fps)` takes the file's text (`binary=False`, decoded by
  srt.decode, "\\n" line ends) or its bytes, and returns the subtitles as
  [{'start', 'end', 'text'}], seconds and Subtitld's markup (<i>, <b>,
  <u>, "\\n" between lines); a file it cannot read raises ValueError;
- `write(segments, fps)` returns the text (or bytes) to save;
- `read_path(path, fps)`, for a layout whose subtitles are spread over
  more than one file (times in one, words in another beside it), reads
  them from the file's path instead of `read`; `read` then reads what the
  file alone holds;
- `sniff(data, extension)` is True only for a file of this layout. Make it
  as strict as the layout allows: a layout that sniffs at `stage='first'`
  is asked before every other reader in Subtitld, so it must never take a
  file of another format. A layout whose files can only be told by shape
  (a time and a text on a line) sniffs at `stage='last'`: after the named
  formats, before the shape reader (modules.generic_text).
- `se_class` names the Subtitle Edit format classes the layout is (the
  same layout under two names is one Layout with both).
"""
from dataclasses import dataclass
import os

from subtitld.modules import srt

# The family modules, loaded in this order; detection asks the layouts in
# the order they were registered.
FAMILIES = ('lines', 'promoted', 'blocks', 'markup_dialects', 'editors', 'binary')


@dataclass(frozen=True)
class Layout:
    id: str                 # the format id (session.py's tables, file_io, the CLI)
    name: str               # what the format is called, for people
    extensions: tuple       # without dots, lower case; the first is written
    sniff: object           # (data, extension) -> bool
    read: object            # (data, fps) -> [segments]
    write: object = None    # (segments, fps) -> str or bytes; None: read only
    read_path: object = None  # (path, fps) -> [segments], for a layout read with the files beside it
    se_class: tuple = ()    # Subtitle Edit's classes for this layout
    family: str = ''
    stage: str = 'first'    # 'first' or 'last' (see above)
    binary: bool = False    # read and written as bytes
    frames: bool = False    # counts in frames: the export's rate is asked for
    encoding: str = 'utf-8'  # what a text layout is written in
    kind: str = 'text'      # 'text', or what else it is: 'chapters', 'markers', 'transcript', 'project'


LAYOUTS = {}
_loaded = False


def register(layout):
    """Add `layout`; its id must be new."""
    if layout.id in LAYOUTS:
        raise ValueError(f'layout id {layout.id!r} registered twice')
    if layout.stage not in ('first', 'last'):
        raise ValueError(f'{layout.id}: stage must be first or last')
    LAYOUTS[layout.id] = layout
    return layout


def load():
    """Import the family modules, once."""
    global _loaded
    if not _loaded:
        _loaded = True
        # Imported by name, so a frozen build (PyInstaller) finds them.
        from subtitld.modules.layouts import lines, promoted, blocks, markup_dialects, editors, binary  # noqa: F401
    return LAYOUTS


def _data(path, layout):
    with open(path, 'rb') as layout_file:
        raw = layout_file.read()
    return raw if layout.binary else srt.decode(raw)


def _extension(path):
    return os.path.splitext(path)[1][1:].lower()


def sniff_text(text, extension, stage):
    """The layout of a file's text, asked at `stage`, else None."""
    load()
    for layout in LAYOUTS.values():
        if layout.stage == stage and not layout.binary and extension in layout.extensions:
            try:
                if layout.sniff(text, extension):
                    return layout
            except (ValueError, IndexError, KeyError):
                continue
    return None


def detect(path, stage):
    """The layout of the file at `path`, asked at `stage`, else None."""
    load()
    extension = _extension(path)
    candidates = [layout for layout in LAYOUTS.values() if layout.stage == stage and extension in layout.extensions]
    if not candidates:
        return None
    try:
        with open(path, 'rb') as layout_file:
            raw = layout_file.read()
    except OSError:
        return None
    text = None
    for layout in candidates:
        if not layout.binary and text is None:
            text = srt.decode(raw)
        try:
            if layout.sniff(raw if layout.binary else text, extension):
                return layout
        except (ValueError, IndexError, KeyError):
            continue
    return None


def read_file(path, layout, fps=None):
    """The subtitles in the file at `path`, read as `layout`."""
    if layout.read_path is not None:
        return _normalised(layout.read_path(path, float(fps or 25.0)))
    return read_data(_data(path, layout), layout, fps)


def read_data(data, layout, fps=None):
    return _normalised(layout.read(data, float(fps or 25.0)))


def _normalised(segments):
    out = []
    for segment in segments:
        segment = dict(segment)
        segment['start'] = round(max(0.0, float(segment['start'])), 3)
        segment['end'] = round(max(segment['start'], float(segment['end'])), 3)
        segment['text'] = str(segment.get('text') or '')
        out.append(segment)
    return sorted(out, key=lambda segment: (segment['start'], segment['end']))


def write(segments, layout_id, fps=None):
    layout = load()[layout_id]
    if layout.write is None:
        raise ValueError(f'{layout.name} is read only')
    ordered = sorted((dict(segment) for segment in segments), key=lambda segment: float(segment.get('start', 0)))
    return layout.write(ordered, float(fps or 25.0))


def save(path, segments, layout_id, fps=None, encoding=None, line_end='\n'):
    """Write `segments` to `path` in the layout `layout_id`."""
    layout = load()[layout_id]
    data = write(segments, layout_id, fps)
    if layout.binary or isinstance(data, bytes):
        with open(path, 'wb') as layout_file:
            layout_file.write(data)
        return
    with open(path, 'w', encoding=encoding or layout.encoding, newline=line_end) as layout_file:
        layout_file.write(data)


def tables():
    """({id: {'description', 'extensions'}} of the layouts written,
    the same of those read only), as session.py lists formats."""
    load()
    written, read_only = {}, {}
    for layout in LAYOUTS.values():
        entry = {'description': layout.name, 'extensions': list(layout.extensions)}
        (written if layout.write else read_only)[layout.id] = entry
    return written, read_only
