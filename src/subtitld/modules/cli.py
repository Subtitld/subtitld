"""Subtitld on the command line, without a window: converting subtitle files
from any format Subtitld reads to any it writes, and checking them against a
style guide's preset (modules.quality_check), fixing what can be fixed.

    subtitld convert IN... -o OUT [--format ID] [options]
    subtitld check IN... [--preset ID|FILE] [--video VIDEO] [--fix ...]
    subtitld formats [--json] [--parity [--tsv FILE]]
    subtitld presets [--json]
    subtitld tm import FILE [--from CODE] [--to CODE]
    subtitld tm export FILE [--from CODE] [--to CODE]
    subtitld tm info [--json]

`--convert` and `--check` are the same as `convert` and `check`. Folders and
globs are read as the files in them; several files go to a folder.

A file is read and written by the same code the app opens and exports with
(modules.file_io): the export options of the export dialog
(modules.export_options) are flags here, or `--option key=value`. Picture
formats (PGS, VobSub, BDN...) are drawn by the preview's renderer, as the
app draws them: a Qt application is made for them alone, off screen.

The texts here are English, as other programs' command lines are; what the
quality check finds is said in the language of the system (English with
--json, which is for programs).

Exit codes: 0 done and nothing found (warnings aside, unless --strict), 1
warnings only, with --strict, 2 errors found (or left after --fix), 3 a file
not read or not written, or the command wrong.
"""
import argparse
import glob
import json
import os
import shutil
import sys

EXIT_OK, EXIT_WARNINGS, EXIT_ERRORS, EXIT_FAILED = 0, 1, 2, 3

COMMANDS = ('convert', 'check', 'formats', 'presets', 'tm')
ALIASES = {'--convert': 'convert', '--check': 'check'}


def wants(argv):
    """Whether `argv` (sys.argv[1:]) is a command of this module."""
    return bool(argv) and (argv[0] in COMMANDS or argv[0] in ALIASES)


class _Parser(argparse.ArgumentParser):
    """A wrong command exits 3, not argparse's 2, which is "errors found"."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_FAILED, f'{self.prog}: error: {message}\n')


class Failed(Exception):
    """A file not read or not written, or a command that cannot be done:
    said on stderr, and the run goes on to the next file."""


# --------------------------------------------------------------------------- #
# Formats                                                                      #
# --------------------------------------------------------------------------- #
def _tables():
    from subtitld.modules import session
    return session


def format_table():
    """Every format there is: {id: {'description', 'extensions', 'read',
    'write', 'kind'}}. `kind`: 'text', 'pictures' (drawn by the renderer),
    'document', 'project' or 'marks'."""
    from subtitld.modules import chapters, documents, project_export
    session = _tables()
    table = {}

    def add(listing, read, write, kind):
        for format_id, entry in listing.items():
            table.setdefault(format_id, {'description': entry['description'],
                                         'extensions': list(entry['extensions']),
                                         'read': read, 'write': write, 'kind': kind})

    add(session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS, True, True, 'text')
    add(session.LIST_OF_PICTURE_SUBTITLE_EXTENSIONS, False, True, 'pictures')
    add(session.LIST_OF_READ_ONLY_SUBTITLE_EXTENSIONS, True, False, 'text')
    add(session.LIST_OF_WRITE_ONLY_SUBTITLE_EXTENSIONS, False, True, 'text')
    add({key: value for key, value in chapters.FORMATS.items()}, False, True, 'marks')
    add({key: session.LIST_OF_SUPPORTED_EXPORT_EXTENSIONS[key] for key in documents.FORMATS
         if key in session.LIST_OF_SUPPORTED_EXPORT_EXTENSIONS}, False, True, 'document')
    add({key: session.LIST_OF_SUPPORTED_PROJECT_EXTENSIONS[key] for key in project_export.FORMATS
         if key in session.LIST_OF_SUPPORTED_PROJECT_EXTENSIONS}, False, True, 'project')
    # Pictures in a format of text, by its options: DCP's and BDN's PNGs.
    table['BDN']['kind'] = 'pictures'
    return table


# The extension a file written to a folder gets, where it is not the one
# named as the format is (VTT's .vtt before .webvtt, DFXP's .dfxp before .itt).
EXTENSIONS = {'SAMI': 'smi'}


def extension_of(format_id):
    extensions = format_table()[format_id]['extensions']
    if format_id in EXTENSIONS:
        return EXTENSIONS[format_id]
    return format_id.lower() if format_id.lower() in extensions else extensions[0]


def readable_extensions():
    return {extension.lower() for entry in format_table().values() if entry['read'] for extension in entry['extensions']}


def output_format(path, asked=None):
    """The format to write `path` in: `asked` (an id, any case), else the
    one its extension names. Failed when there is none, or several: those
    are listed, for --format."""
    table = format_table()
    if asked:
        format_id = asked.upper()
        if format_id not in table or not table[format_id]['write']:
            raise Failed(f'{asked}: not a format Subtitld writes (subtitld formats lists them)')
        return format_id
    extension = os.path.splitext(path)[1].lstrip('.').lower()
    if not extension:
        raise Failed(f'{path}: no extension to tell the format by; give --format')
    found = [format_id for format_id, entry in table.items()
             if entry['write'] and extension in [e.lower() for e in entry['extensions']]]
    # A format of subtitles before a document, a project or marks of the
    # same extension (.fcpxml, .vtt, .txt...), when it is the only one.
    subtitles = [format_id for format_id in found if table[format_id]['kind'] in ('text', 'pictures')]
    if len(subtitles) == 1:
        return subtitles[0]
    if len(found) == 1:
        return found[0]
    if not found:
        raise Failed(f'.{extension}: no format Subtitld writes has this extension (subtitld formats lists them)')
    raise Failed(f'.{extension} is the extension of several formats; give --format, one of: {", ".join(found)}')


# --------------------------------------------------------------------------- #
# Files                                                                        #
# --------------------------------------------------------------------------- #
def expand(inputs, recursive=False):
    """[(path, relative name)]: the files given, the files of a folder given
    (the ones of a subtitle extension; its folders too, `recursive`) and
    what a glob matches (Windows' shell leaves them to the program)."""
    extensions = readable_extensions()
    found = []
    for value in inputs:
        if os.path.isdir(value):
            walker = os.walk(value) if recursive else [(value, [], sorted(os.listdir(value)))]
            for folder, folders, names in walker:
                folders.sort()
                for name in sorted(names):
                    path = os.path.join(folder, name)
                    if os.path.isfile(path) and os.path.splitext(name)[1].lstrip('.').lower() in extensions:
                        found.append((path, os.path.relpath(path, value)))
        elif os.path.exists(value):
            found.append((value, os.path.basename(value)))
        elif glob.has_magic(value):
            matches = sorted(glob.glob(value, recursive=recursive))
            if not matches:
                raise Failed(f'{value}: no file matches')
            found.extend((path, os.path.basename(path)) for path in matches if os.path.isfile(path))
        else:
            raise Failed(f'{value}: no such file or folder')
    return found


def _video(path):
    """What the app reads of a video: its size, rate and length."""
    from subtitld.modules import file_io
    if not os.path.isfile(path):
        raise Failed(f'{path}: no such video')
    try:
        video = file_io.process_video_file(path)
    except Exception as error:
        raise Failed(f'{path}: not read as a video ({error})') from error
    if not video.get('framerate') and video.get('kind') != 'audio':
        raise Failed(f'{path}: not read as a video')
    return video


def language_from_name(path):
    """The language a file's name gives, as players read it ('film.pt-BR.srt'
    is Brazilian Portuguese), in Subtitld's code, or '' when it gives none."""
    from subtitld.modules import file_io
    stem = os.path.splitext(os.path.basename(str(path)))[0]
    if '.' not in stem:
        return ''
    return file_io._known_language(stem.rsplit('.', 1)[1])


def _preset_language(preset):
    """The language a preset is for, when it is for one: its first, or a
    country's of it named next ('en', 'en-gb' is British English)."""
    from subtitld.modules import file_io
    languages = [str(language).lower() for language in preset.get('languages') or [] if language != '*']
    if not languages:
        return ''
    first = languages[0]
    if '-' not in first:
        first = next((language for language in languages[1:] if language.split('-')[0] == first), first)
    return file_io._known_language(first)


def read(path, fps=None, video=None, language=None):
    """Open `path` as the app opens it: the project is it now. Its format."""
    from subtitld.modules import file_io, session
    if language:
        language = file_io._known_language(language) or str(language).strip().lower().replace('_', '-')
    session.document_closed()
    if video:
        session.VIDEO.update(video)
    if fps:
        session.VIDEO['framerate'] = float(fps)
    if language:
        session.SUBTITLE.language = language
    try:
        segments, format_id = file_io.process_subtitles_file(os.path.abspath(path))
    except file_io.PictureSubtitlesError as error:
        raise Failed(f'{path}: its subtitles are pictures; open it in Subtitld with an OCR add-on to make text of it') \
            from error
    except file_io.CorruptedProjectFileError as error:
        raise Failed(f'{path}: {error}') from error
    except Exception as error:
        raise Failed(f'{path}: not read ({type(error).__name__}: {error})') from error
    if not segments:
        raise Failed(f'{path}: no subtitles read from it')
    session.SUBTITLE.segments = segments
    session.SUBTITLE.filepath = os.path.abspath(path)
    if language:
        session.SUBTITLE.language = language
    elif not session.SUBTITLE.language:
        session.SUBTITLE.language = language_from_name(path) or None
    for segment in session.SUBTITLE.segments:
        session.SPEAKERS.setdefault(segment.get('speaker', 'A') or 'A', {})
    return format_id


_app = None


def _picture_app():
    """The Qt application the renderer needs to draw pictures, made once,
    off screen: no window shows, and no display is needed (a server, a
    pipeline). The renderer's helper process inherits it."""
    global _app
    if _app is None:
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        from PySide6.QtWidgets import QApplication
        _app = QApplication.instance() or QApplication([sys.argv[0]])
    return _app


def _draws_pictures(format_id, options):
    """Whether writing `format_id` draws: pictures by the renderer, a PDF's
    pages with Qt's painter."""
    from subtitld.modules import ttml
    table = format_table()
    return (table.get(format_id, {}).get('kind') == 'pictures' or format_id == 'PDF'
            or (format_id in ('DCP', 'DCPMXF') and options.get('dcp_content') == 'pictures')
            or (format_id in ('DFXP', 'TTML') and options.get('profile') in ttml.IMAGE_PROFILES))


def write(path, format_id, options):
    """Write the project to `path` in `format_id`, with the export's
    `options` over what the file opened had."""
    from subtitld.modules import file_io, session
    session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **options)
    session.FORMAT['format'] = format_id
    if _draws_pictures(format_id, session.FORMAT['options']):
        _picture_app()
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    try:
        file_io.save_file(os.path.abspath(path), format_id, session.SUBTITLE.language or 'en')
    except Exception as error:
        raise Failed(f'{path}: not written ({type(error).__name__}: {error})') from error
    if not os.path.exists(path):
        raise Failed(f'{path}: not written')


def _count(number, thing):
    return f'{number} {thing}' + ('' if number == 1 else 's')


def _left_out(format_id, options):
    """What of the project the file written leaves out, said as warnings."""
    from subtitld.modules import chapters, cue_kinds, export_options, file_io, review, session
    if format_id in file_io.KIND_FORMATS:
        return []
    segments = session.SUBTITLE.segments
    said = []
    marks = len(cue_kinds.of_kind(segments, cue_kinds.MARK))
    titles = len(cue_kinds.of_kind(segments, cue_kinds.TITLE))
    if marks and format_id not in chapters.FORMATS:
        said.append(f'{_count(marks, "mark")} left out: USF, USFX and the chapter formats carry them')
    if titles and not (format_id in file_io.TITLE_FORMATS and options.get('titles')):
        said.append(f'{_count(titles, "title")} left out' + (': --titles writes them' if format_id in file_io.TITLE_FORMATS
                                                    else f': {", ".join(file_io.TITLE_FORMATS)} carry them (--titles)'))
    languages = sorted({language for segment in segments
                        for language, text in (segment.get('translations') or {}).items() if str(text or '').strip()})
    if languages and format_id != 'TMX':
        written = options.get('language') if options.get('text') in ('translation', 'both') else None
        others = [language for language in languages if language != written]
        if others:
            said.append(f'translations left out ({", ".join(others)}): --translation {others[0]} writes one')
    notes = sum(1 for segment in segments for _thread in review.open_threads(segment))
    if notes and not (format_id in export_options.NOTE_FORMATS and options.get('notes')):
        said.append(f'{_count(notes, "open review note")} left out' + (': --notes writes them' if format_id in
                                                              export_options.NOTE_FORMATS else ''))
    return said


# --------------------------------------------------------------------------- #
# convert                                                                      #
# --------------------------------------------------------------------------- #
def _option_value(text):
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return {'true': True, 'false': False}.get(text.lower(), text)


def export_options_of(args):
    """The export's options the flags ask for (modules.export_options)."""
    from subtitld.modules import export_options
    options = {}
    if args.text:
        options['text'] = args.text
    if args.translation:
        options['language'] = args.translation
        options.setdefault('text', 'translation')
    if args.speakers:
        options['speakers'] = args.speakers
    if args.no_formatting:
        options['formatting'] = 'remove'
    if args.offset:
        options['offset'] = args.offset
    if args.encoding:
        if args.encoding not in export_options.ENCODINGS:
            raise Failed(f'--encoding: one of {", ".join(export_options.ENCODINGS)}')
        options['encoding'] = args.encoding
    if args.line_ends:
        options['line_ends'] = args.line_ends
    if getattr(args, 'fps', None):
        options['fps'] = args.fps
    if args.titles:
        options['titles'] = True
    if args.notes:
        options['notes'] = True
    for item in args.option or []:
        key, sep, value = item.partition('=')
        if not sep or not key:
            raise Failed(f'--option {item}: give it as key=value')
        options[key.strip()] = _option_value(value.strip())
    return options


def convert(args):
    try:
        options = export_options_of(args)
        files = expand(args.inputs, args.recursive)
        video = _video(args.video) if args.video else None
    except Failed as error:
        print(f'subtitld: {error}', file=sys.stderr)
        return EXIT_FAILED
    if not files:
        print('subtitld: no subtitle files given', file=sys.stderr)
        return EXIT_FAILED
    output = args.output
    to_folder = len(files) > 1 or os.path.isdir(output) or output.endswith(('/', os.sep)) \
        or any(os.path.isdir(value) or glob.has_magic(value) for value in args.inputs)
    if to_folder and not args.format:
        print('subtitld: writing to a folder needs --format', file=sys.stderr)
        return EXIT_FAILED
    failed = 0
    written = set()
    for path, relative in files:
        try:
            if to_folder:
                format_id = output_format('', args.format)
                stem = os.path.splitext(relative)[0]
                target = os.path.join(output, f'{stem}.{extension_of(format_id)}')
            else:
                target = output
                format_id = output_format(target, args.format)
            if os.path.abspath(target) == os.path.abspath(path):
                raise Failed(f'{target}: would be written over the file it is converted from')
            if os.path.abspath(target) in written:
                raise Failed(f'{target}: written already from another file of the same name')
            if os.path.exists(target) and not args.overwrite:
                raise Failed(f'{target}: there already; --overwrite writes over it')
            read(path, fps=args.fps, video=video, language=args.language)
            write(target, format_id, options)
            written.add(os.path.abspath(target))
            if not args.quiet:
                print(f'{path} -> {target} ({format_id})')
            for warning in _left_out(format_id, options):
                print(f'subtitld: warning: {path}: {warning}', file=sys.stderr)
        except Failed as error:
            failed += 1
            print(f'subtitld: {error}', file=sys.stderr)
    if len(files) > 1 and not args.quiet:
        print(f'{len(files) - failed} of {len(files)} files converted')
    return EXIT_FAILED if failed else EXIT_OK


# --------------------------------------------------------------------------- #
# check                                                                        #
# --------------------------------------------------------------------------- #
def _preset_from(value):
    """A preset by its id, or read from a file."""
    from subtitld.modules.quality_check import presets
    preset = presets.get(value)
    if preset is not None:
        return preset
    if os.path.isfile(value):
        try:
            with open(value, encoding='utf-8') as preset_file:
                return presets.validate(json.load(preset_file))
        except (OSError, ValueError) as error:
            raise Failed(f'{value}: not a preset ({error})') from error
    raise Failed(f'{value}: no preset of this id, nor a file (subtitld presets lists them)')


def _rules(track, preset_value, variants):
    """(preset, variants, rules) `track` is checked by: the one asked for,
    else the project's own (a USFX's), else the default for its language."""
    from subtitld.modules.quality_check import presets
    chosen, chosen_variants, _own = presets.selection(track)
    if preset_value:
        chosen = _preset_from(preset_value)
    if variants is not None:
        offered = presets.variant_ids(chosen)
        unknown = [name for name in variants if name not in offered]
        if unknown:
            raise Failed(f'{chosen["id"]} has no variant {", ".join(unknown)}'
                         + (f' (it has {", ".join(offered)})' if offered else ' (it has none)'))
        chosen_variants = list(variants)
    return chosen, chosen_variants, presets.apply_variants(chosen, chosen_variants)


def _spelling_ready(ctx, checked, timeout=180.0):
    """The spelling rule looks only at the words already looked up (it runs
    while the timeline paints): look every word up first, and wait. The
    languages there is no dictionary for, which are not checked."""
    import time
    from subtitld.modules import gui_gc, spelling
    from subtitld.modules.quality_check import rules as rules_module, textfit
    missing = []
    pending = []
    for track in checked:
        if 'spelling' not in ctx.rules(track):
            continue
        language = spelling.normal_language(ctx.language(track))
        if spelling.status(language) not in (spelling.READY, spelling.LOADING, spelling.AVAILABLE):
            missing.append((track, language))
            continue
        for cue in ctx.subtitles:
            for _start, _end, word in spelling.words(textfit.markup.plain(rules_module.text_of_track(cue, track))):
                pending.append((language, word))
    deadline = time.monotonic() + timeout
    while pending and time.monotonic() < deadline:
        pending = [(language, word) for language, word in pending
                   if spelling.known(language, word) is None and spelling.status(language) != spelling.FAILED]
        gui_gc.look()       # no event loop here to do it
        if pending:
            time.sleep(0.05)
    return missing


def _clock(seconds):
    milliseconds = int(round(max(0.0, float(seconds)) * 1000))
    hours, rest = divmod(milliseconds, 3600000)
    minutes, rest = divmod(rest, 60000)
    return f'{hours:02d}:{minutes:02d}:{rest // 1000:02d}.{rest % 1000:03d}'


def _issue_dict(issue, number, ctx, english):
    from subtitld.modules.quality_check import fixes
    cue = issue.cue
    return {'cue': number, 'start': round(float(cue['start']), 3), 'end': round(float(cue['end']), 3),
            'rule': issue.rule, 'code': issue.code, 'severity': issue.severity, 'track': issue.track,
            'values': issue.values, 'fixable': bool(fixes.fix_for(issue, ctx)), 'message': _message(issue, english)}


def _message(issue, english):
    from subtitld.interface import translation
    from subtitld.modules import quality_check
    if english:
        language = translation.get_language()
        translation.set_language(translation.FALLBACK_LANGUAGE)
        try:
            return quality_check.message(issue)
        finally:
            translation.set_language(language)
    return quality_check.message(issue)


def _check_file(path, args, video, cuts, glossaries=None):
    """Check (and fix) one file: its report, as a dict."""
    from subtitld.modules import session
    from subtitld.modules.quality_check import check, fixes, presets
    format_id = read(path, fps=args.fps, video=video, language=args.language)
    fps = float(args.fps or (video or {}).get('framerate') or 0) or check.DEFAULT_FPS
    checked = [None] + ([args.translation] if args.translation else [])
    if args.translation and not any(str((cue.get('translations') or {}).get(args.translation) or '').strip()
                                    for cue in session.SUBTITLE.segments):
        raise Failed(f'{path}: has no {args.translation} translation')
    notes = []
    rules = {}
    used = {}
    if not session.SUBTITLE.language and args.preset:
        # A file that does not say its language (an SRT) is in the one of
        # the preset asked for, when that preset is for one.
        session.SUBTITLE.language = _preset_language(_preset_from(args.preset)) or None
    given = list(glossaries or [])
    if given:
        session.SUBTITLE.glossaries = [item for item in (session.SUBTITLE.glossaries or [])
                                       if item['id'] not in {other['id'] for other in given}] + given
    if session.SUBTITLE.glossaries and not args.translation:
        notes.append('glossaries not checked: they check a translation, give --translation')
    for track in checked:
        preset, variants, track_rules = _rules(track, args.preset if track is None else args.translation_preset,
                                               args.variant if track is None else None)
        if args.no_spelling:
            track_rules.pop('spelling', None)
        elif track is None and not session.SUBTITLE.language and 'spelling' in track_rules:
            # Not in English by default: a guess makes every word of
            # another language a spelling error.
            track_rules.pop('spelling')
            notes.append('spelling not checked: the file does not say its language; give --language')
        if track and given:
            # Asked for: checked whatever the preset says.
            track_rules.setdefault('glossary', {})
        if cuts is None and 'shot_changes' in track_rules:
            track_rules.pop('shot_changes')
            if track is None:
                notes.append('shot changes not checked: give --video')
        rules[track or presets.ORIGINAL] = track_rules
        used[track or presets.ORIGINAL] = {'preset': preset['id'], 'name': preset.get('name', preset['id']),
                                           'variants': variants,
                                           'language': (session.SUBTITLE.language or None) if track is None else track}

    def context():
        ctx = check.Context(segments=session.SUBTITLE.segments, cuts=cuts or [], fps=fps)
        ctx._rules = {key: dict(value) for key, value in rules.items()}
        return ctx

    ctx = context()
    missing = _spelling_ready(ctx, checked)
    for track, language in missing:
        notes.append(f'spelling not checked in {language}: no dictionary (Subtitld downloads it when '
                     'spelling is checked in the app)')
        rules[track or presets.ORIGINAL].pop('spelling', None)
    if missing:
        ctx = context()
    report = {'path': path, 'format': format_id, 'fps': fps, 'checked': used, 'notes': notes,
              'shot_changes': cuts is not None, 'fixed': 0, 'written': None}
    if args.fix:
        plan = fixes.plan_all(ctx, checked)
        report['fixed'] = fixes.apply_changes(plan, undo=False)
        target = args.output or path
        target_format = format_id if not args.output else output_format(args.output, args.format)
        if not args.output:
            if format_id not in format_table() or not format_table()[format_id]['write']:
                raise Failed(f'{path}: Subtitld does not write {format_id}; give -o with another format')
            backup = path + '.bak'
            shutil.copy2(path, backup)
            report['backup'] = backup
        elif os.path.exists(target) and not args.overwrite:
            raise Failed(f'{target}: there already; --overwrite writes over it')
        write(target, target_format, {})
        report['written'] = target
        ctx = context()
        _spelling_ready(ctx, checked)
    numbers = {id(cue): index + 1 for index, cue in enumerate(ctx.subtitles)}
    report['issues'] = [_issue_dict(issue, numbers.get(id(issue.cue)), ctx, bool(args.json))
                        for issue in check.report(ctx, checked)]
    return report


def _print_report(report):
    issues = report['issues']
    for issue in issues:
        print(f'{report["path"]}:{issue["cue"]} {_clock(issue["start"])} {issue["severity"]} {issue["rule"]}: '
              f'{issue["message"]}' + (' [fixable]' if issue['fixable'] and not report['written'] else ''))
    errors = sum(1 for issue in issues if issue['severity'] == 'error')
    warnings = len(issues) - errors
    checked = report['checked']
    by = '; '.join(f'{entry["name"]}' + (f' ({", ".join(entry["variants"])})' if entry['variants'] else '')
                   + ('' if track == 'original' else f' for {track}') for track, entry in checked.items())
    summary = (f'{report["path"]}: {_count(errors, "error")}, {_count(warnings, "warning")}, by {by} '
               f'at {report["fps"]:g} fps')
    if report['written']:
        summary += f'; {_count(report["fixed"], "subtitle")} fixed, written to {report["written"]}'
        if report.get('backup'):
            summary += f' (the file as it was: {report["backup"]})'
    print(summary)
    for note in report['notes']:
        print(f'  note: {note}')


def _glossary(path):
    """The glossary in file `path`."""
    from subtitld.modules import glossary
    try:
        return glossary.load_file(path)
    except OSError as error:
        raise Failed(f'{path}: {error.strerror or error}')
    except ValueError as error:
        raise Failed(f'{path}: not a glossary ({error})')


def check_command(args):
    from subtitld.modules import shot_changes
    if args.fix and args.output is None and not args.in_place:
        print('subtitld: --fix writes to -o/--output, or over the file with --in-place', file=sys.stderr)
        return EXIT_FAILED
    if not args.fix and (args.output or args.in_place):
        print('subtitld: -o and --in-place go with --fix', file=sys.stderr)
        return EXIT_FAILED
    try:
        files = expand(args.inputs, args.recursive)
        if args.output and len(files) != 1:
            raise Failed('-o takes one file to check; --in-place fixes several')
        video = _video(args.video) if args.video else None
        glossaries = [_glossary(path) for path in (args.glossary or [])]
    except Failed as error:
        print(f'subtitld: {error}', file=sys.stderr)
        return EXIT_FAILED
    cuts = None
    if video:
        cuts = shot_changes.cached_shot_changes(args.video)
        if cuts is None:
            if not args.json:
                print(f'Finding the shot changes in {args.video}...', file=sys.stderr)
            cuts = shot_changes.detect(args.video, float(video.get('duration') or 0))
            if cuts is None:
                print(f'subtitld: {args.video}: shot changes not found (FFmpeg failed)', file=sys.stderr)
                return EXIT_FAILED
    reports = []
    worst = EXIT_OK
    for path, _relative in files:
        try:
            report = _check_file(path, args, video, cuts, glossaries)
        except Failed as error:
            print(f'subtitld: {error}', file=sys.stderr)
            worst = max(worst, EXIT_FAILED)
            continue
        reports.append(report)
        if not args.json:
            _print_report(report)
        severities = {issue['severity'] for issue in report['issues']}
        if 'error' in severities:
            worst = max(worst, EXIT_ERRORS)
        elif severities and args.strict:
            worst = max(worst, EXIT_WARNINGS)
    if args.json:
        json.dump({'files': reports, 'exit': worst}, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write('\n')
    return worst


# --------------------------------------------------------------------------- #
# formats, presets                                                             #
# --------------------------------------------------------------------------- #
def parity_command(args):
    """The formats counted as Subtitle Edit counts its own (modules.layouts.parity)."""
    from subtitld.modules.layouts import parity
    numbers = parity.counts()
    table = parity.rows()
    if args.tsv:
        with open(args.tsv, 'w', encoding='utf-8', newline='') as out:
            out.write('subtitle_edit_class\tsubtitld\tread\twrite\n')
            for row in table:
                out.write(f"{row['se_class'] or ''}\t{row['subtitld']}\t{'yes' if row['read'] else ''}\t"
                          f"{'yes' if row['write'] else ''}\n")
    if args.json:
        json.dump({'counts': numbers, 'formats': table}, sys.stdout, indent=2)
        sys.stdout.write('\n')
        return EXIT_OK
    print(f"Subtitle Edit registers {numbers['se_classes']} format classes (at {numbers['se_commit'][:7]}).")
    print(f"Subtitld reads or writes {numbers['se_covered']} of them ({numbers['se_read']} read, "
          f"{numbers['se_written']} written), and has {numbers['subtitld_only']} formats Subtitle Edit has not.")
    print(f"Counted Subtitle Edit's way: {numbers['total']} formats, {numbers['total_read']} read, "
          f"{numbers['total_written']} written.")
    return EXIT_OK


def formats_command(args):
    if getattr(args, 'parity', False):
        return parity_command(args)
    table = format_table()
    if args.json:
        json.dump(table, sys.stdout, indent=2)
        sys.stdout.write('\n')
        return EXIT_OK
    width = max(len(format_id) for format_id in table)
    for format_id, entry in sorted(table.items()):
        how = 'read+write' if entry['read'] and entry['write'] else 'read' if entry['read'] else 'write'
        kind = '' if entry['kind'] == 'text' else f' [{entry["kind"]}]'
        print(f'{format_id:<{width}}  {how:<10}  {" ".join("." + e for e in entry["extensions"]):<16}  '
              f'{entry["description"]}{kind}')
    return EXIT_OK


def presets_command(args):
    from subtitld.modules.quality_check import presets
    found = presets.all_presets()
    if args.json:
        json.dump([{'id': preset['id'], 'name': preset.get('name'), 'languages': preset.get('languages'),
                    'variants': presets.variant_ids(preset), 'builtin': presets.is_builtin(preset['id']),
                    'source': preset.get('source'), 'rules': preset.get('rules')} for preset in found.values()],
                  sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write('\n')
        return EXIT_OK
    width = max(len(preset_id) for preset_id in found)
    for preset_id, preset in found.items():
        variants = presets.variant_ids(preset)
        extra = f'  variants: {", ".join(variants)}' if variants else ''
        mine = '' if presets.is_builtin(preset_id) else '  (yours)'
        print(f'{preset_id:<{width}}  {preset.get("name", "")}{mine}{extra}')
    return EXIT_OK


# --------------------------------------------------------------------------- #
# The translation memory                                                       #
# --------------------------------------------------------------------------- #
def tm_command(args):
    """The user's translation memory (modules/translation_memory.py): a
    TMX file imported into it, it exported to one, or what it holds."""
    from subtitld import __version__
    from subtitld.modules import tmx_memory
    from subtitld.modules import translation_memory as tm
    import sqlite3
    try:
        if args.action == 'import':
            try:
                found = tmx_memory.file_info(args.file)
            except OSError as error:
                raise Failed(f'{args.file}: {error.strerror or error}')
            except ValueError as error:
                raise Failed(f'{args.file}: {error}')
            if found['timed']:
                raise Failed(f'{args.file}: this TMX has times: it is subtitles; open it, or convert it')
            new, read = tmx_memory.import_file(args.file, args.source, args.target)
            if not read:
                raise Failed(f'{args.file}: no pairs of {args.source or "its original language"} and '
                             f'{args.target or "another language"} in it (it has {", ".join(found["languages"]) or "none"})')
            if not args.quiet:
                print(f'{args.file}: {read} pairs read, {new} new in the memory')
        elif args.action == 'export':
            if os.path.exists(args.file) and not args.overwrite:
                raise Failed(f'{args.file}: there is a file there (--overwrite writes over it)')
            try:
                count = tmx_memory.export_file(args.file, args.source, args.target, __version__)
            except OSError as error:
                raise Failed(f'{args.file}: {error.strerror or error}')
            if not args.quiet:
                print(f'{args.file}: {count} pairs written')
        else:
            stats = tm.stats()
            if args.json:
                print(json.dumps({'file': str(tm.path()), 'units': stats['units'], 'projects': stats['projects'],
                                  'pairs': [{'source': a, 'target': b, 'units': n} for a, b, n in stats['pairs']],
                                  'imports': [{'file': a, 'units': n} for a, n in stats['imports']]},
                                 ensure_ascii=False, indent=1))
            else:
                print(f'{tm.path()}')
                print(f'{stats["units"]} pairs from {stats["projects"]} projects')
                for source, target, count in stats['pairs']:
                    print(f'  {source} -> {target}: {count}')
                for name, count in stats['imports']:
                    print(f'  imported from {name}: {count}')
    except Failed as error:
        print(f'subtitld: {error}', file=sys.stderr)
        return EXIT_FAILED
    except sqlite3.Error as error:
        print(f'subtitld: the translation memory cannot be opened: {error}', file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


# --------------------------------------------------------------------------- #
# The command line                                                             #
# --------------------------------------------------------------------------- #
def parser():
    from subtitld import __version__
    main = _Parser(prog='subtitld', description='Convert and check subtitle files without opening a window. '
                   'Without a command, subtitld opens its window (subtitld [FILE...]).',
                   epilog='Exit codes: 0 done, nothing found; 1 warnings (check --strict); 2 errors found; '
                          '3 a file not read or written, or a wrong command.')
    main.add_argument('--version', action='version', version=f'Subtitld {__version__}')
    commands = main.add_subparsers(dest='command', metavar='COMMAND', parser_class=_Parser)

    def common(command, output_help):
        command.add_argument('inputs', nargs='+', metavar='INPUT',
                             help='Subtitle files, folders (their subtitle files) or globs')
        command.add_argument('-o', '--output', metavar='OUT', help=output_help)
        command.add_argument('--format', metavar='ID',
                             help='The format to write, when the extension names several (.txt, .xml, .sub, .stl, '
                                  '.cap...) or when writing to a folder; subtitld formats lists them')
        command.add_argument('--recursive', action='store_true', help="Read folders' folders too")
        command.add_argument('--overwrite', action='store_true', help='Write over files that are there')
        command.add_argument('--fps', type=float, metavar='RATE',
                             help="The video's frame rate, for formats that count in frames (default: the file's, "
                                  "else the video's, else 25)")
        command.add_argument('--video', metavar='VIDEO',
                             help="The video the subtitles are for: its frame rate, size and length; and for check, "
                                  "its shot changes")
        command.add_argument('--language', metavar='CODE',
                             help="The language the subtitles are written in, when neither the file nor its name says (en, pt-br...)")

    convert_parser = commands.add_parser('convert', help='Convert subtitle files to another format',
                                         description='Convert subtitle files from any format Subtitld reads to any it '
                                                     'writes, as the export dialog writes them.')
    common(convert_parser, 'The file to write, or a folder (several files, or a folder given, write to a folder)')
    convert_parser._option_string_actions['--output'].required = True
    convert_parser.add_argument('--text', choices=('original', 'translation', 'both'),
                                help='Which text to write (default: original)')
    convert_parser.add_argument('--translation', metavar='CODE',
                                help='The translation to write (implies --text translation)')
    convert_parser.add_argument('--speakers', choices=('none', 'prefix', 'voice'),
                                help="Speakers' names: none, before the text, or in the format's own way")
    convert_parser.add_argument('--no-formatting', action='store_true', help='Leave out italics, colours and the like')
    convert_parser.add_argument('--offset', type=float, metavar='SECONDS', help='Shift every subtitle by this')
    convert_parser.add_argument('--encoding', metavar='NAME',
                                help='SRT, SAMI, SUB, LRC, AVID and DVD scripts: utf-8, utf-8-sig, utf-16, cp1252, '
                                     'cp1250, cp1251 or cp949')
    convert_parser.add_argument('--line-ends', choices=('lf', 'crlf'), help='The same formats: line ends')
    convert_parser.add_argument('--titles', action='store_true', help='ASS, DFXP and TTML: write the titles too')
    convert_parser.add_argument('--notes', action='store_true',
                                help="ASS, VTT, DFXP and TTML: write the review's open notes as comments")
    convert_parser.add_argument('--option', action='append', metavar='KEY=VALUE',
                                help="Any of the export's options, as the export dialog sets them (stl_fps=30, "
                                     "dcp_standard=smpte, profile=imsc1.1, timecode=drop...); repeatable")
    convert_parser.add_argument('-q', '--quiet', action='store_true', help='Say only warnings and errors')
    convert_parser.set_defaults(run=convert)

    check_parser = commands.add_parser('check', help='Check subtitle files against a style guide',
                                       description="Check subtitle files with the quality check's rules, by a "
                                                   "style guide's preset, and fix what can be fixed.")
    common(check_parser, 'With --fix: the file to write the fixed subtitles to (its extension, or --format, says '
                         'the format)')
    check_parser.add_argument('--preset', metavar='ID|FILE',
                              help="The preset to check by (subtitld presets lists them), or a preset file; default: "
                                   "the file's own (USFX), else the one for its language, as in the app")
    check_parser.add_argument('--variant', action='append', metavar='NAME',
                              help="The preset's variant (children, sdh...: subtitld presets lists them); repeatable")
    check_parser.add_argument('--translation', metavar='CODE', help='Check this translation too')
    check_parser.add_argument('--translation-preset', metavar='ID|FILE',
                              help="The translation's preset (default: the one for its language)")
    check_parser.add_argument('--no-spelling', action='store_true', help='Do not check spelling')
    check_parser.add_argument('--glossary', action='append', metavar='FILE',
                              help="Check the translation's terms by this glossary (Subtitld's .json, CSV/TSV or "
                                   "TBX); repeat for more")
    check_parser.add_argument('--json', action='store_true', help='Say what was found as JSON, in English')
    check_parser.add_argument('--strict', action='store_true', help='Exit 1 for warnings too')
    check_parser.add_argument('--fix', action='store_true',
                              help='Fix what can be fixed safely; to -o, or with --in-place over the file (kept as '
                                   'FILE.bak); what is left is said and sets the exit code')
    check_parser.add_argument('--in-place', action='store_true', help='With --fix: write over the file checked')
    check_parser.set_defaults(run=check_command)

    formats_parser = commands.add_parser('formats', help='List the formats Subtitld reads and writes')
    formats_parser.add_argument('--json', action='store_true')
    formats_parser.add_argument('--parity', action='store_true',
                                help="Count the formats as Subtitle Edit counts its own, one a layout, against its list")
    formats_parser.add_argument('--tsv', help='With --parity: write the list, a format a row, to this file')
    formats_parser.set_defaults(run=formats_command)
    presets_parser = commands.add_parser('presets', help="List the quality check's presets")
    presets_parser.add_argument('--json', action='store_true')
    presets_parser.set_defaults(run=presets_command)

    tm_parser = commands.add_parser('tm', help='Import a TMX file into your translation memory, or export it',
                                    description="Your translation memory, the one the app suggests translations "
                                                "from: import another tool's TMX into it, export it as TMX, or "
                                                "say what it holds.")
    actions = tm_parser.add_subparsers(dest='action', metavar='ACTION', parser_class=_Parser, required=True)
    for action, help_text in (('import', 'Put the pairs of a TMX file in the memory (removable together in the app)'),
                              ('export', 'Write the memory, or the pairs asked for, to a TMX file')):
        command = actions.add_parser(action, help=help_text, description=help_text + '.')
        command.add_argument('file', metavar='FILE', help='The TMX file')
        command.add_argument('--from', dest='source', metavar='CODE',
                             help="The originals' language (default: the file's srclang; export: every one); "
                                  "en takes en-us, en-gb...")
        command.add_argument('--to', dest='target', metavar='CODE',
                             help="The translations' language (default: every other one)")
        command.add_argument('-q', '--quiet', action='store_true', help='Say only errors')
        if action == 'export':
            command.add_argument('--overwrite', action='store_true', help='Write over a file that is there')
        command.set_defaults(run=tm_command)
    info_parser = actions.add_parser('info', help='Say what the memory holds')
    info_parser.add_argument('--json', action='store_true')
    info_parser.set_defaults(run=tm_command)
    return main


def _setup():
    """What the app sets up before it opens a file, without a window: the
    user's settings (their presets, their default presets by language),
    read and never written, and the interface's language."""
    from subtitld.interface import translation
    from subtitld.modules import config, session
    try:
        session.CONFIG = config.Config()
    except Exception:
        session.CONFIG = {}
    translation.set_language(translation.pick_language(session.CONFIG.get('interface_language')))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ALIASES:
        argv[0] = ALIASES[argv[0]]
    args = parser().parse_args(argv)
    if not getattr(args, 'run', None):
        parser().print_help()
        return EXIT_FAILED
    # What is said in order: a file's line before the next one's error.
    sys.stdout.reconfigure(line_buffering=True)
    # Windows writes a pipe or a file in the ANSI code page, which has no
    # room for most languages' text (and --json's): UTF-8 there, as on the
    # other systems. A console takes Unicode as it is.
    if sys.platform == 'win32':
        for stream in (sys.stdout, sys.stderr):
            if not stream.isatty():
                stream.reconfigure(encoding='utf-8', errors='replace')
    import logging
    logging.basicConfig(level=logging.ERROR, format='subtitld: %(message)s')
    _setup()
    try:
        return args.run(args)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return EXIT_OK
