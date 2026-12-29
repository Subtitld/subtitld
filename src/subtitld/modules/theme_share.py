"""What sending a subtitle or title theme to subtitld.cc takes of its file
(interface/title_share.py is the window).

A theme says in itself where it came from, in a line browsers and every
Subtitld since 26.12 pass over:

    <meta name="subtitld-origin" content="Xk3pQ9aZ2bT/v3">

A copy made of a theme from subtitld.cc names that theme there, and one that
was published names what it was published as. So it goes with the file, to
another project or computer, and one line answers both questions asked when
it is sent: whether it is the next version of a theme of one's own, or, of
someone else's, a remix that owes them credit. subtitld.cc reads the same line.
"""

import json
import re
from html.parser import HTMLParser

from subtitld.modules import theme_doc, theme_store, themes

_MARK = re.compile(r"""[ \t]*<meta\s+name\s*=\s*["']subtitld-origin["']\s+content\s*=\s*["']([\w-]{11})(?:/v(\d{1,6}))?["']\s*/?>\n?""",
                   re.IGNORECASE)
_FONT_FACE = re.compile(r'@font-face\s*\{(.*?)\}', re.IGNORECASE | re.DOTALL)
_FAMILY = re.compile(r"""font-family\s*:\s*(['"]?)([^;'"}]+)\1""", re.IGNORECASE)
_DATA = re.compile(r"""url\(\s*['"]?data:""", re.IGNORECASE)
_PICTURE = re.compile(r'data:image/[^\s"\'()<>\\]+', re.IGNORECASE)
LICENCE = 'CC-BY-4.0'                   # every public theme's, on subtitld.cc


def origin(html):
    """(share ID, version or None) of the theme on subtitld.cc `html` came
    from, or was published as; None when it says none."""
    match = _MARK.search(html)
    return (match.group(1), int(match.group(2)) if match.group(2) else None) if match else None


def with_origin(html, share_id, version=None):
    """`html` saying it came from that theme, in place of what it said."""
    html = _MARK.sub('', html)
    place = theme_doc.Doc(html).manifest()
    if place is None:
        raise ValueError('no manifest')
    at = html.index('>', html.lower().index('</script', place[1])) + 1
    of = f'{share_id}/v{version}' if version else share_id
    return f'{html[:at]}\n<meta name="subtitld-origin" content="{of}">{html[at:]}'


def copied(theme):
    """The file of a theme (modules.themes.Theme) for a copy of it: one from
    subtitld.cc is said to be where the copy came from."""
    share_id = theme_store.share_id_from(theme.id)
    if share_id is None:
        return theme.html
    # The version installed; one a project carries does not say which it is.
    version = None if theme.carried else theme_store.file_record(theme.id).get('version')
    return with_origin(theme.html, share_id, version)


def fonts(html):
    """The families of the fonts in the file: each needs a licence that lets
    it be passed on. Read as subtitld.cc reads them, which asks by name."""
    found = set()
    for block in _FONT_FACE.findall(html):
        family = _FAMILY.search(block)
        if family and _DATA.search(block):
            found.add(family.group(2).strip())
    return sorted(found)


class _Texts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inside, self.found = '', []

    def handle_starttag(self, tag, attrs):
        if tag in ('style', 'script', 'title'):
            self.inside = tag
        for name, value in attrs:
            if name in ('alt', 'title') and value:
                self.found.append(value)

    def handle_endtag(self, tag):
        if tag == self.inside:
            self.inside = ''

    def handle_data(self, data):
        if not self.inside:
            self.found.append(data)


def texts(html):
    """The words in the file that would be public: what its layers say, and
    what its parts and settings have when nothing is typed."""
    reader = _Texts()
    reader.feed(html)
    reader.close()
    found = reader.found
    place = theme_doc.Doc(html).manifest()
    manifest = json.loads(html[place[0]:place[1]]) if place else {}
    for part in [*(manifest.get('slots') or []), *(manifest.get('fields') or [])]:
        for value in (part.get('placeholder'), part.get('default') if part.get('type') in ('text', 'list') else None):
            found += value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return list(dict.fromkeys(' '.join(one.split()) for one in found if isinstance(one, str) and one.strip()))


def pictures(html):
    """How many pictures are in the file."""
    return len(set(_PICTURE.findall(html)))


def next_version(version):
    """A theme's version, one on: '26.12.1' → '26.12.2'."""
    parts = version.split('.') if version else []
    return '.'.join([*parts[:-1], str(int(parts[-1]) + 1)]) if parts and parts[-1].isdigit() else '1'


def to_send(html, name, author=None):
    """The file as it is sent. `author`: of a new theme, who publishes it;
    None for the next version of one, whose version goes up (Subtitld tells
    the newer of two by it) and whose author stays."""
    theme = themes.parse(html)
    html = theme_doc.set_manifest(html, 'name', name)
    html = theme_doc.set_manifest(html, 'licence', LICENCE)
    if author is None:
        return theme_doc.set_manifest(html, 'version', next_version(theme.version))
    return theme_doc.set_manifest(html, 'author', author)


def file_name(name):
    return (re.sub(r'[\\/:*?"<>|\x00-\x1f]+', ' ', name).strip()[:100] or 'theme') + themes.EXTENSION
