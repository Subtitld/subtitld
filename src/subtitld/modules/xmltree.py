"""The XML Subtitld's USF projects and USFX manifests are, read and written
with lxml alone.

Reading builds a small tree as BeautifulSoup's 'lxml-xml' builder built it,
which Subtitld read these files with before: lxml's recovering parser fed in
512-byte chunks, the encoding a byte-order mark, the XML declaration or
chardet gives (then UTF-8, then Windows-1252); elements by their local name,
an attribute in a namespace by the prefix in scope for it ("subtitldcc:id"),
the namespaces an element declares among its attributes ("xmlns:subtitldcc");
text that is all spaces as one space, or one line break when it holds one.
Comments and processing instructions stay in the text an element's children
give, and not in its `text`.

lxml 6.2.0 told a parser target nothing of the namespaces an element
declares (6.2.1 does again), so no prefix is in scope for any namespace: a
namespace the caller names a prefix for (parse's `prefixes`) is read with
that one, and Subtitld's own attributes are not lost.

Writing gives what BeautifulSoup wrote: attributes in alphabetical order, in
double quotes unless the value has some (then single, or &quot; when it has
both), "&", "<" and ">" escaped, and an element with nothing in it closed in
its own tag (<br/>).
"""
import re

import chardet
from lxml import etree

CHUNK = 512
XML_NAMESPACE = 'http://www.w3.org/XML/1998/namespace'
XMLNS_NAMESPACE = 'http://www.w3.org/2000/xmlns/'
DECLARATION = '<?xml version="1.0" encoding="utf-8"?>\n'
_SPACES = '\x20\x0a\x09\x0c\x0d'
_DECLARED_ENCODING = re.compile(rb'''^\s*<\?.*encoding=['"](.*?)['"].*\?>''', re.I)
_ESCAPE = re.compile('[<>&]')
_ENTITIES = {'<': '&lt;', '>': '&gt;', '&': '&amp;'}


class Text(str):
    """A run of text among an element's children."""
    kind = 'text'


class Comment(Text):
    """A comment's text, without its <!-- -->."""
    kind = 'comment'


class Instruction(Text):
    """A processing instruction, its target and its data."""
    kind = 'pi'


class Element:
    """An element: its local name, prefix and namespace, its attributes
    ({name: value}, a namespaced name as "prefix:name") and its children
    (Elements and Texts, in order)."""
    __slots__ = ('name', 'prefix', 'namespace', 'attrs', 'children')

    def __init__(self, name, attrs=None, prefix=None, namespace=None, text=None):
        self.name, self.prefix, self.namespace = name, prefix, namespace
        self.attrs = dict(attrs or {})
        self.children = [] if text is None else [Text(text)]

    def __repr__(self):
        return f'<Element {self.name}>'

    def get(self, key, default=None):
        return self.attrs.get(key, default)

    def __getitem__(self, key):
        return self.attrs[key]

    def __setitem__(self, key, value):
        self.attrs[key] = value

    def __contains__(self, key):
        return key in self.attrs

    def append(self, child):
        self.children.append(child)

    def elements(self):
        """Its child elements."""
        return [child for child in self.children if isinstance(child, Element)]

    def iter(self):
        """Every element inside it, in document order."""
        stack = [iter(self.children)]
        while stack:
            child = next(stack[-1], None)
            if child is None:
                stack.pop()
            elif isinstance(child, Element):
                yield child
                stack.append(iter(child.children))

    def strings(self):
        """Every run of text inside it, comments and instructions too, in document order."""
        stack = [iter(self.children)]
        while stack:
            child = next(stack[-1], None)
            if child is None:
                stack.pop()
            elif isinstance(child, Element):
                stack.append(iter(child.children))
            else:
                yield child

    def select(self, parent_name, name):
        """Its elements named `name` whose parent is named `parent_name`, in
        document order: CSS's "parent_name > name"."""
        stack = [(self, iter(self.children))]
        while stack:
            parent, children = stack[-1]
            child = next(children, None)
            if child is None:
                stack.pop()
            elif isinstance(child, Element):
                if child.name == name and parent.name == parent_name:
                    yield child
                stack.append((child, iter(child.children)))

    def find_all(self, names, recursive=True):
        """Its elements named `names` (a name or a list of them), in
        document order: anywhere inside it, or only its children."""
        names = (names,) if isinstance(names, str) else tuple(names)
        return [element for element in (self.iter() if recursive else self.elements()) if element.name in names]

    def find(self, names, recursive=True):
        """The first of its elements find_all() gives, or None."""
        names = (names,) if isinstance(names, str) else tuple(names)
        return next((element for element in (self.iter() if recursive else self.elements())
                     if element.name in names), None)

    @property
    def text(self):
        """All the text inside it, without comments and instructions."""
        return ''.join(string for string in self.strings() if type(string) is Text)


class _Builder:
    """An lxml parser target that builds Elements as BeautifulSoup did."""

    def __init__(self, prefixes=None):
        self.known = prefixes or {}
        self.document = Element('[document]')
        self.stack = [self.document]
        self.open = {}  # name: how many elements of that name are open
        self.pending = []
        # Namespace URIs to their prefixes, innermost last; None where an
        # element declared nothing (BeautifulSoup's stack, quirks and all).
        self.nsmaps = [{XML_NAMESPACE: 'xml'}]

    def _prefix(self, namespace):
        if namespace is None:
            return None
        for inverted in reversed(self.nsmaps):
            if inverted is not None and namespace in inverted:
                return inverted[namespace]
        return self.known.get(namespace)

    def _end_data(self, kind=Text):
        if not self.pending:
            return
        data = ''.join(self.pending)
        self.pending = []
        if not data.strip(_SPACES):
            data = '\n' if '\n' in data else ' '
        self.stack[-1].children.append(kind(data))

    def start(self, tag, attrib, nsmap={}):
        self._end_data()
        attributes = dict(attrib)
        if not nsmap and len(self.nsmaps) > 1:
            self.nsmaps.append(None)
        elif nsmap:
            self.nsmaps.append({namespace: prefix for prefix, namespace in nsmap.items()})
            for prefix, namespace in nsmap.items():
                attributes['{%s}%s' % (XMLNS_NAMESPACE, prefix) if prefix else '{%s}' % XMLNS_NAMESPACE] = namespace
        attrs = {}
        for key, value in attributes.items():
            namespace, name = _split(key)
            if namespace == XMLNS_NAMESPACE:
                attrs[f'xmlns:{name}' if name else 'xmlns'] = value
            elif namespace is None:
                attrs[name] = value
            else:
                prefix = self._prefix(namespace)
                attrs[f'{prefix}:{name}' if prefix else name] = value
        namespace, name = _split(tag)
        element = Element(name, attrs, self._prefix(namespace), namespace)
        self.stack[-1].children.append(element)
        self.stack.append(element)
        self.open[name] = self.open.get(name, 0) + 1

    def end(self, tag):
        # What lxml recovers from a broken document can end an element that
        # is not the innermost: the elements inside it end with it. One no
        # element of that name is open ends nothing.
        self._end_data()
        namespace, name = _split(tag)
        prefix = self._prefix(namespace)
        while len(self.stack) > 1 and self.open.get(name):
            top = self.stack.pop()
            self.open[top.name] -= 1
            if top.name == name and top.prefix == prefix:
                break
        if len(self.nsmaps) > 1:
            self.nsmaps.pop()

    def data(self, data):
        self.pending.append(data)

    def comment(self, text):
        self._end_data()
        self.pending.append(text)
        self._end_data(Comment)

    def pi(self, target, data):
        self._end_data()
        self.pending.append(target + ' ' + data)
        self._end_data(Instruction)

    def doctype(self, *args):
        self._end_data()

    def close(self):
        self._end_data()
        return self.document


def _split(name):
    if name[:1] == '{' and '}' in name:
        namespace, local = name[1:].split('}', 1)
        return namespace, local
    return None, name


def _encodings(data):
    """`data` without its byte-order mark, and the encodings to try it in."""
    sniffed = None
    if len(data) >= 4 and data[:2] == b'\xfe\xff' and data[2:4] != b'\x00\x00':
        sniffed, data = 'utf-16be', data[2:]
    elif len(data) >= 4 and data[:2] == b'\xff\xfe' and data[2:4] != b'\x00\x00':
        sniffed, data = 'utf-16le', data[2:]
    elif data[:3] == b'\xef\xbb\xbf':
        sniffed, data = 'utf-8', data[3:]
    elif data[:4] == b'\x00\x00\xfe\xff':
        sniffed, data = 'utf-32be', data[4:]
    elif data[:4] == b'\xff\xfe\x00\x00':
        sniffed, data = 'utf-32le', data[4:]

    def candidates():
        yield sniffed
        declared = _DECLARED_ENCODING.search(data, endpos=1024)
        yield declared.group(1).decode('ascii', 'replace').lower() if declared and declared.group(1) else None
        yield chardet.detect(data)['encoding']
        yield 'utf-8'
        yield 'windows-1252'

    def tried():
        seen = set()
        for encoding in candidates():
            if encoding and encoding.lower() not in seen:
                seen.add(encoding.lower())
                yield encoding
    return data, tried()


def _parse(data, encoding, prefixes):
    builder = _Builder(prefixes)
    parser = etree.XMLParser(target=builder, recover=True, huge_tree=False, encoding=encoding)
    for start in range(0, max(len(data), 1), CHUNK):
        parser.feed(data[start:start + CHUNK])
    return parser.close()


def parse(content, prefixes=None):
    """The document in `content` (bytes, or text) as an Element holding its
    top-level nodes; `prefixes` ({namespace: prefix}) where lxml gives none.
    Raises ValueError when it cannot be read at all."""
    if isinstance(content, str):
        if content[:1] == '\N{BYTE ORDER MARK}':
            content = content[1:]
        attempts = ((content, None), (content.encode('utf8'), 'utf8'))
    else:
        data, encodings = _encodings(bytes(content))
        attempts = ((data, encoding) for encoding in encodings)
    for data, encoding in attempts:
        try:
            return _parse(data, encoding, prefixes)
        except (UnicodeDecodeError, LookupError, etree.ParserError):
            continue
    raise ValueError('The XML could not be read in any encoding')


def _escape(text):
    return _ESCAPE.sub(lambda match: _ENTITIES[match.group()], text)


def _quoted(value):
    value = _escape(value)
    if '"' in value:
        if "'" in value:
            return '"' + value.replace('"', '&quot;') + '"'
        return "'" + value + "'"
    return '"' + value + '"'


def _write(node, out):
    if not isinstance(node, Element):
        if node.kind == 'comment':
            out.append(f'<!--{node}-->')
        elif node.kind == 'pi':
            out.append(f'<?{node}?>')
        else:
            out.append(_escape(node))
        return
    name = f'{node.prefix}:{node.name}' if node.prefix else node.name
    attributes = ''.join(f' {key}' if value is None else f' {key}={_quoted(str(value))}'
                         for key, value in sorted(node.attrs.items()))
    if not node.children:
        out.append(f'<{name}{attributes}/>')
        return
    out.append(f'<{name}{attributes}>')
    for child in node.children:
        _write(child, out)
    out.append(f'</{name}>')


def serialize(nodes):
    """The XML declaration and `nodes` (Elements and Texts) after it."""
    out = [DECLARATION]
    for node in nodes:
        _write(node, out)
    return ''.join(out)
