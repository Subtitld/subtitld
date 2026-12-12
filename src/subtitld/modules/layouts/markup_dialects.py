"""Batch D: the XML and HTML dialects, each told by its root element and
its own names.

Every layout here is a small XML (or HTML) vocabulary some program saves
its subtitles, cue points, markers or transcript in: a root element no
other format uses, one element (or one table row) a subtitle, and the
times in the program's own notation. They were collected by Subtitle Edit
(github.com/SubtitleEdit/subtitleedit, MIT, Copyright (c) 2026 Nikolaj
Olsson), whose readers and writers these follow: where Subtitle Edit
writes a layout, Subtitld writes what it writes, byte for byte where that
is practical (the fixed headers below are Subtitle Edit's, as its XML
writer lays them out), and reads it back as Subtitle Edit does.

Each is told by its root element, and then by the element a subtitle is,
so a sniffer here (all of them at stage 'first') never takes another
format's file. The XML is read with the standard library's ElementTree,
names compared without their namespace.

Writing mimics .NET's XmlWriter, which Subtitle Edit writes these with:
two spaces an indent level, an empty element as "<name />", an element
holding text on one line, and line breaks in an attribute as "&#xA;".
"""
from decimal import Decimal, ROUND_HALF_UP
import math
import re
import xml.etree.ElementTree as ET

from subtitld.modules import markup
from subtitld.modules.layouts import Layout, common, register

FAMILY = 'markup_dialects'

# ------------------------------------------------------------------ reading

# What may come before the root element: a byte-order mark, the XML
# declaration, processing instructions, comments and a document type.
_PROLOG = re.compile(r'(?:﻿|\s+|<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^>\[]*(?:\[.*?\])?\s*>)*', re.S | re.I)
_ROOT = re.compile(r'<([A-Za-z_][\w:.\-]*)')


def _root_name(text):
    """The root element's name as written ("w:document"), else ''."""
    match = _ROOT.match(text, _PROLOG.match(text).end())
    return match.group(1) if match else ''


def _root_is(text, *names):
    """True when the root element's local name is one of `names`."""
    return _local(_root_name(text)) in names


def _local(name):
    return name.rsplit('}', 1)[-1].rsplit(':', 1)[-1]


def _parse(text):
    """The root element of `text`. The prolog is left out: ElementTree
    reads a str, and a declared encoding means nothing to it."""
    try:
        return ET.fromstring(text[_PROLOG.match(text).end():])
    except ET.ParseError as error:
        raise ValueError(f'not well-formed XML: {error}') from error


def _kids(element, name):
    """`element`'s children called `name` (any namespace)."""
    return [child for child in element if _local(child.tag) == name] if element is not None else []


def _kid(element, name):
    found = _kids(element, name)
    return found[0] if found else None


def _path(element, *names):
    """The elements down `names` from `element`, as an XPath "a/b/c"."""
    found = [element]
    for name in names:
        found = [child for parent in found for child in _kids(parent, name)]
    return found


def _descendants(element, name):
    return [node for node in element.iter() if _local(node.tag) == name]


def _attr(element, name, default=None):
    """An attribute by its local name."""
    if element is None:
        return default
    if name in element.attrib:
        return element.attrib[name]
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return default


def _inner(element):
    """All the text inside `element`, as .NET's InnerText."""
    return ''.join(element.itertext()) if element is not None else ''


def _text(text):
    """A subtitle's text as read: "\\n" line ends, each line trimmed, the
    empty ones gone. Tags (<i>...) are Subtitld's markup as they are."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    return '\n'.join(line.strip() for line in text.split('\n') if line.strip())


def _number(text):
    return float(str(text).strip().replace(',', '.'))


def _segments(found):
    if not found:
        raise ValueError('no subtitles')
    return found


# -------------------------------------------------------------------- times

def _ms(seconds):
    return int(round(float(seconds) * 1000))


def _hmsm(seconds):
    """(hours, minutes, seconds, milliseconds) of `seconds`."""
    hours, rest = divmod(_ms(seconds), 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return hours, minutes, secs, millis


def _away(value):
    """Rounded half away from zero, as .NET's MidpointRounding.AwayFromZero."""
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def _timecode(seconds, fps, separator=':'):
    """"HH:MM:SS:FF" as Subtitle Edit's ToHHMMSSFF writes it: the frames of
    the millisecond part, carried into the next second when they round up
    to a whole one."""
    hours, minutes, secs, millis = _hmsm(seconds)
    frames = round(millis / (1000.0 / fps))
    if frames >= fps - 0.001:
        hours, minutes, secs, _millis = _hmsm(int(_ms(seconds) / 1000) + 1)
        frames = 0
    return f'{hours:02d}:{minutes:02d}:{secs:02d}{separator}{frames:02d}'


def _timecode_clamped(seconds, fps):
    """"HH:MM:SS:FF" with the frames held below the frame rate instead of
    carried (Subtitle Edit's MillisecondsToFramesMaxFrameRate)."""
    hours, minutes, secs, millis = _hmsm(seconds)
    frames = _away(millis / (1000.0 / fps))
    if frames >= fps:
        frames = int(fps - 0.01)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}:{frames:02d}'


def _from_timecode(text, fps):
    """Seconds of "HH:MM:SS:FF" (or ";" before the frames) at `fps`."""
    parts = [int(part) for part in re.split(r'[:;]', text.strip()) if part != '']
    if len(parts) != 4:
        raise ValueError(f'not a time code: {text!r}')
    hours, minutes, secs, frames = parts
    return common.rounded(hours * 3600 + minutes * 60 + secs + min(999, _away(frames * 1000.0 / fps)) / 1000.0)


def _clock_parts(text):
    """Seconds of "H:MM:SS<sep>mmm" whose last field is whole milliseconds,
    whatever its digits (Subtitle Edit's TimeSpan(h, m, s, ms))."""
    parts = [int(part) for part in re.split(r'[:.,]', text.strip()) if part != '']
    if len(parts) != 4:
        raise ValueError(f'not a time: {text!r}')
    hours, minutes, secs, millis = parts
    return common.rounded(hours * 3600 + minutes * 60 + secs + millis / 1000.0)


def _net_number(value):
    """A number as .NET's double.ToString() writes it: no ".0" when whole,
    else the shortest digits that read back the same."""
    value = float(value)
    return str(int(value)) if value == int(value) else repr(value)


def _decimals(value, least, most):
    """`value` with `most` decimals at most and `least` at least, rounded
    half up (.NET's "0.0##" custom formats)."""
    text = str(Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-most), rounding=ROUND_HALF_UP))
    if '.' in text:
        whole, fraction = text.split('.')
        fraction = fraction.rstrip('0')
        fraction = fraction + '0' * (least - len(fraction))
        text = f'{whole}.{fraction}' if fraction else whole
    return text


def _seconds_text(seconds, least=1, most=3):
    return _decimals(_ms(seconds) / 1000.0, least, most)


def _optimal(text):
    """How long a subtitle of `text` stays up where a layout says only
    when it starts: Subtitle Edit's optimal display time (15 characters a
    second, held between one and eight seconds)."""
    characters = len(markup.plain(str(text or '')).replace('\n', '').replace('\r', ''))
    duration = characters / 15.0 * 1000
    if duration < 1400:
        duration *= 1.2
    elif duration < 1400 * 1.2:
        duration = 1400 * 1.2
    elif duration > 2900:
        duration = max(2900.0, duration * 0.96)
    return min(max(duration, 1000.0), 8000.0) / 1000.0


def _until_next(segments, gap=0.024):
    """Ends that run into the next subtitle stop `gap` seconds before it."""
    segments.sort(key=lambda segment: segment['start'])
    for segment, following in zip(segments, segments[1:]):
        if segment['end'] > following['start']:
            segment['end'] = common.rounded(following['start'] - gap)
    return segments


# --------------------------------------------------------------------- text

def _raw(segment):
    """A subtitle's text as Subtitle Edit's writers take it: with its tags,
    "\\n" between lines."""
    text = str(segment.get('text') or '').replace('\r\n', '\n').replace('\r', '\n')
    return '\n'.join(line.strip() for line in text.split('\n') if line.strip())


def _plain(segment, separator='\n'):
    """A subtitle's text without tags or override codes."""
    return common.joined(segment, separator)


def _keypad(segment):
    return markup.alignment(str(segment.get('text') or ''))


def _with_keypad(text, keypad):
    """`text` placed at `keypad` (an {\\anN} code before it, none for 2)."""
    lead = markup.with_alignment('', keypad)
    return lead + text if text else text


# ------------------------------------------------------------------ writing
# A small tree written as .NET's XmlWriter (Indent = true) writes one.

class _E:
    """An element: its name as written ("w:tc"), its attributes in order,
    its children (elements, strings of text, _CData)."""
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag, attrs=None, children=None, text=None):
        self.tag = tag
        self.attrs = list(attrs.items()) if isinstance(attrs, dict) else list(attrs or [])
        self.children = list(children or [])
        if text is not None:
            self.children.append(str(text))

    def add(self, child):
        self.children.append(child)
        return child


class _CData(str):
    """A CDATA section's text."""


def _escape_text(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\r', '&#xD;')


def _escape_attribute(text):
    return (text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')
            .replace('\n', '&#xA;').replace('\r', '&#xD;').replace('\t', '&#x9;'))


def _open(node):
    return f'<{node.tag}' + ''.join(f' {name}="{_escape_attribute(str(value))}"' for name, value in node.attrs)


def _flat(node):
    """`node` on one line: an element with text in it is written so, and
    so is everything inside it."""
    if isinstance(node, _CData):
        return f'<![CDATA[{node}]]>'
    if isinstance(node, str):
        return _escape_text(node)
    if not node.children:
        return _open(node) + ' />'
    return _open(node) + '>' + ''.join(_flat(child) for child in node.children) + f'</{node.tag}>'


def _node(node, level=0):
    pad = '  ' * level
    if node.children and all(isinstance(child, _E) for child in node.children):
        inner = '\n'.join(_node(child, level + 1) for child in node.children)
        return f'{pad}{_open(node)}>\n{inner}\n{pad}</{node.tag}>'
    return pad + _flat(node)


def _nodes(nodes, level):
    return ''.join(_node(node, level) + '\n' for node in nodes)


def _document(root, standalone=None):
    declaration = '<?xml version="1.0" encoding="utf-8"' + (f' standalone="{standalone}"' if standalone else '') + '?>'
    return declaration + '\n' + _node(root)


def _layout(**fields):
    fields.setdefault('family', FAMILY)
    fields.setdefault('stage', 'first')
    return register(Layout(**fields))


# ------------------------------------------------------- fixed headers
# The headers and footers Subtitle Edit writes around the subtitles of the
# layouts below, as its XML writer lays them out (MIT, see above).

_ISS_HEAD = '''<?xml version="1.0" encoding="utf-8"?>
<ISS>
  <Project ScreenHeight="480" ScreenWidth="720" OffsetTc="0" TcMemo="" TcEnd="" TcStart="" TcUser="" TransMemo="" TransEnd="" TransStart="" TransUser="" CreateMemo="" CreateDate="2012-06-30" CreateUser="" MovieFile="C:\\Documents and Settings\\Imac\\My Documents\\밀레니엄3부_1.5.mpg" Title="프로젝트명" />
  <StyleList CurStyle="">
    <Style Name="해설자">
      <FontAttr BoxGradientType="0" BoxGradient="0" BoxOpacity2="100" BoxColor2="0,0,0" BoxOpacity="100" BoxColor="0,255,0" BoxMargin="(0,0)" Box="0" ShadowDepth="(2,2)" ShadowOpacity="10" ShadowAntiAlias="1" ShadowColor="128,128,128" Shadow="0" OutlineHardness2="50" OutlineWidth2="3" OutlineAntiAlias2="1" OutlineColor2="0,0,0" Outline2="0" OutlineHardness="50" OutlineWidth="2" OutlineAntiAlias="1" OutlineColor="0,0,0" Outline="0" GradientType="0" Gradient="0" Opacity2="100" AntiAlias2="1" Color2="255,255,255" Opacity="100" AntiAlias="1" Color="255,0,255" StrikeOut="0" Underline="0" Italic="0" Bold="1" CharSet="129" Width="12" Height="14" FaceName="굴림" />
      <ParaAttr ORDER="LEFT" ALIGN="MIDDLE" JUSTIFY="CENTER" />
    </Style>
    <Style Name="보통">
      <FontAttr BoxGradientType="0" BoxGradient="0" BoxOpacity2="100" BoxColor2="0,0,0" BoxOpacity="100" BoxColor="0,255,0" BoxMargin="(0,0)" Box="0" ShadowDepth="(2,2)" ShadowOpacity="10" ShadowAntiAlias="1" ShadowColor="128,128,128" Shadow="0" OutlineHardness2="50" OutlineWidth2="3" OutlineAntiAlias2="1" OutlineColor2="0,0,0" Outline2="0" OutlineHardness="50" OutlineWidth="2" OutlineAntiAlias="1" OutlineColor="0,0,0" Outline="1" GradientType="0" Gradient="0" Opacity2="100" AntiAlias2="1" Color2="255,255,255" Opacity="100" AntiAlias="1" Color="255,255,255" StrikeOut="0" Underline="0" Italic="0" Bold="0" CharSet="129" Width="12" Height="12" FaceName="굴림체" />
      <ParaAttr ORDER="CENTER" ALIGN="MIDDLE" JUSTIFY="CENTER" />
    </Style>
  </StyleList>
  <Environment DefaultStyle="해설자" />
  <VoiceCheckInOut VoiceOutCheckFrame="3" VoiceOutCheckPoint="4" VoiceInCheckFrame="3" VoiceInCheckPoint="8" />
  <MoveUserTcFrame Value="3" />
  <AutoSave DurationMin="10" Use="1" />
  <AutoMoveByEnter Use="1" />
  <AutoMoveByCharCount Use="0" />
  <TrackList>
    <Track Name="기본 트랙" DisplayChannel="0" Display="1" RowCount="280" Bottom="470" Right="710" Top="320" Left="10" StyleName="해설자">
      <FcpProperty Use2997DropFrame="1" LineColor="0,0,0" UseLineColor="0" TextColor="255,255,255" UseTextColor="0" CenterY="0" CenterX="0" UseCenter="0" TextOpacity="100" LineWidth="50" UseLineWidth="0" Aspect="1.000000" FontSize="26" UseFontSize="0" Alignment="2" UseAlignment="0" Style="1" UseStyle="0" FontName="Stone Sans ITC TT" UseFontName="0" Tracking="0.800000" LineSoftness="15" Leading="-10.000000" />
      <ChannelDefineList>
        <ChannelDefine Name="기본 채널" Bottom="470" Right="710" Top="320" Left="10" StyleName="해설자" />
        <ChannelDefine Name="영어" Bottom="470" Right="710" Top="320" Left="10" StyleName="해설자" />
        <ChannelDefine Name="시간" Bottom="470" Right="710" Top="320" Left="10" StyleName="해설자" />
      </ChannelDefineList>
      <StItemList>
'''

_ISS_TAIL = '''      </StItemList>
    </Track>
  </TrackList>
</ISS>'''

_OPENDVT_HEAD = '''<?xml version="1.0" encoding="utf-8"?>
<OpenDVT UUID="{00000000-0000-0000-0000-000000000000" ShortID="[TITLE]" Type="Deposition" Version="1.3">
  <Information>
    <Origination>
      <ID>00000000-0000-0000-0000-000000000000</ID>
      <AppName>Subtitld</AppName>
      <AppVersion></AppVersion>
      <VendorName>Subtitld</VendorName>
      <VendorPhone></VendorPhone>
      <VendorURL>subtitld.org</VendorURL>
    </Origination>
    <Case>
      <MatterNumber />
    </Case>
    <Deponent>
      <FirstName></FirstName>
      <LastName></LastName>
    </Deponent>
    <ReportingFirm>
      <Name />
    </ReportingFirm>
    <FirstPageNo>1</FirstPageNo>
    <LastPageNo>3</LastPageNo>
    <MaxLinesPerPage>25</MaxLinesPerPage>
    <Volume>1</Volume>
    <TakenOn>06/02/2010</TakenOn>
    <TranscriptVerify></TranscriptVerify>
    <PrintVerify></PrintVerify>
  </Information>
  '''

_OPENDVT_TAIL = '''  </Lines>
  <Streams Count="0">
    <Stream ID="0"></Stream>
  </Streams>
</OpenDVT>'''

_ORESME_HEAD = '''<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<w:document xmlns:wpc="http://schemas.microsoft.com/office/word/2010/wordprocessingCanvas" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:w10="urn:schemas-microsoft-com:office:word" xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" xmlns:wpg="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup" xmlns:wpi="http://schemas.microsoft.com/office/word/2010/wordprocessingInk" xmlns:wne="http://schemas.microsoft.com/office/word/2006/wordml" xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" mc:Ignorable="w14 wp14">
  <w:body>
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="0" w:type="auto" />
        <w:tblBorders>
          <w:top w:val="single" w:sz="4" w:space="0" w:color="FFCC00" />
          <w:left w:val="single" w:sz="4" w:space="0" w:color="FFCC00" />
          <w:bottom w:val="single" w:sz="4" w:space="0" w:color="FFCC00" />
          <w:right w:val="single" w:sz="4" w:space="0" w:color="FFCC00" />
          <w:insideH w:val="single" w:sz="4" w:space="0" w:color="FFCC00" />
          <w:insideV w:val="single" w:sz="4" w:space="0" w:color="FFCC00" />
        </w:tblBorders>
        <w:tblLayout w:type="fixed" />
        <w:tblCellMar>
          <w:left w:w="70" w:type="dxa" />
          <w:right w:w="70" w:type="dxa" />
        </w:tblCellMar>
        <w:tblLook w:val="0000" w:firstRow="0" w:lastRow="0" w:firstColumn="0" w:lastColumn="0" w:noHBand="0" w:noVBand="0" />
      </w:tblPr>
      <w:tblGrid>
        <w:gridCol w:w="1240" />
        <w:gridCol w:w="5560" />
      </w:tblGrid>
'''

_ORESME_TAIL = '''    </w:tbl>
    <w:p w:rsidR="00D56C9E" w:rsidRDefault="00D56C9E" />
    <w:sectPr w:rsidR="00D56C9E">
      <w:pgSz w:w="12240" w:h="15840" />
      <w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0" />
      <w:cols w:space="720" />
    </w:sectPr>
  </w:body>
</w:document>'''

_WORKBOOK_HEAD = '''<?xml version="1.0" encoding="utf-8"?>
<Workbook xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet" xmlns:html="http://www.w3.org/TR/REC-html40" xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:x="urn:schemas-microsoft-com:office:excel" xmlns:o="urn:schemas-microsoft-com:office:office">
  <DocumentProperties xmlns="urn:schemas-microsoft-com:office:office">
    <Author>Author</Author>
    <LastAuthor>No Author</LastAuthor>
    <Created>2020-08-05T17:33:25Z</Created>
  </DocumentProperties>
  <Styles>
    <Style ss:ID="s0">
      <Alignment ss:WrapText="1"></Alignment>
    </Style>
    <Style ss:ID="s00">
      <Font ss:FontName="Calibri" ss:Size="12" ss:Bold="1"></Font>
      <Interior ss:Color="#c0c0c0" ss:Pattern="Solid"></Interior>
      <Alignment ss:Vertical="Center"></Alignment>
      <Borders>
        <Border ss:LineStyle="Continuous" ss:Color="#000000" ss:Weight="0.3" ss:Position="Bottom"></Border>
        <Border ss:LineStyle="Continuous" ss:Color="#000000" ss:Weight="0.3" ss:Position="Right"></Border>
      </Borders>
    </Style>
    <Style ss:ID="s2">
      <Alignment ss:WrapText="1" ss:Horizontal="Center"></Alignment>
      <Font ss:FontName="Calibri" ss:Size="12"></Font>
    </Style>
  </Styles>
  <Worksheet ss:Name="Sheet1">
    <Table>
      <Column ss:Width="80"></Column>
      <Column ss:Width="80"></Column>
      <Column ss:Width="300"></Column>
      <Column ss:Width="200"></Column>
      <Column ss:Width="200"></Column>
      <Column ss:Width="50"></Column>
      <Column ss:Width="50"></Column>
      <Column ss:Width="50"></Column>
      <Column ss:Width="50"></Column>
      <Column ss:Width="120"></Column>
      <Row ss:Height="30">
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Start</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">End</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Text</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Description</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Comment</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Good</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Marked</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Position</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Line Shift</Data>
        </Cell>
        <Cell ss:StyleID="s00">
          <Data ss:Type="String">Actors</Data>
        </Cell>
      </Row>
'''

_WORKBOOK_TAIL = '''    </Table>
  </Worksheet>
</Workbook>'''

_MEDIATRANS_HEAD = '''<?xml version="1.0" encoding="utf-8"?>
<MediaTransData Version="1">
  <Settings Version="1">
    <Type></Type>
    <Description Version="1">
      <Count>2</Count>
      <Item1>For editing SDTV video</Item1>
      <Item2>Standard PAL video (4:3interlaced)</Item2>
    </Description>
    <General Version="1">
      <EditingMode>SDTV</EditingMode>
      <Timebase>25.00 fps</Timebase>
      <DropFrame>True</DropFrame>
      <Horizontal>720</Horizontal>
      <Vertical>400</Vertical>
      <ScreenAspectRatio>720/400</ScreenAspectRatio>
      <PixelAspectRatio>D1/DV PAL (1.067)</PixelAspectRatio>
      <Editor>
        <LineSeparator>|</LineSeparator>
      </Editor>
    </General>
    <Render Version="1">
      <Location>Default</Location>
      <Name>Default</Name>
      <Type>24Bit PNG</Type>
      <Index>0001</Index>
      <ExportPartial>False</ExportPartial>
      <ServerData Version="1">
        <Track>0</Track>
        <Field>1</Field>
        <PAC>False</PAC>
        <Category>Default</Category>
        <Subtitle>FOX-HD-Malaysia</Subtitle>
        <Timecode>Default</Timecode>
        <NBJ>False</NBJ>
      </ServerData>
    </Render>
    <TimecodeBase Version="1">
      <FramesPerSecTimesOneHundred>2500</FramesPerSecTimesOneHundred>
      <UseTimecodeBaseOfFile>FALSE</UseTimecodeBaseOfFile>
      <TimecodeBaseOfFile>00:00:00:00</TimecodeBaseOfFile>
      <RepeatOfTimecodeBaseOfFile>1</RepeatOfTimecodeBaseOfFile>
      <TimecodeBaseUserSupplied>09:59:35:00</TimecodeBaseUserSupplied>
      <RepeatOfTimecodeBaseUserSupplied>1</RepeatOfTimecodeBaseUserSupplied>
    </TimecodeBase>
  </Settings>
  <Movie Version="1">
    <Name>C:\\Project\\uknown.mpg</Name>
    <Format>29.97DF</Format>
  </Movie>
  <Tracks Version="1">
    <Count>1</Count>
    <Track1 Version="1">
      <Owner></Owner>
      <Name>Track 1</Name>
      <Enabled>True</Enabled>
      <Locked>False</Locked>
      <Password></Password>
      <Columns Version="1">
        <Count>7</Count>
        <Column1>
          <Name>No</Name>
          <Length>40</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column1>
        <Column2>
          <Name>In</Name>
          <Length>64</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column2>
        <Column3>
          <Name>Out</Name>
          <Length>66</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column3>
        <Column4>
          <Name>Style</Name>
          <Length>15</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column4>
        <Column5>
          <Name>StyleEx</Name>
          <Length>96</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column5>
        <Column6>
          <Name>Comment</Name>
          <Length>77</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column6>
        <Column7>
          <Name>Language 01</Name>
          <Length>349</Length>
          <Locked>False</Locked>
          <Password></Password>
          <NonText>False</NonText>
        </Column7>
      </Columns>
      <Rows Version="1">
        <Count>4096</Count>
      </Rows>
      <Data Version="1">
'''

_MEDIATRANS_TAIL = '''      </Data>
      <Highlights Version="1">
        <Count>0</Count>
      </Highlights>
    </Track1>
  </Tracks>
</MediaTransData>'''

_CCTV_HEAD = '''<?xml version="1.0" encoding="utf-8"?>
<Document version="1.0">
  <FileInfo>
    <FileID>CCTV Subtitle Sequence File</FileID>
    <FileVersion>1.0</FileVersion>
    <CodePage>1</CodePage>
    <Program>CG1</Program>
    <Author>Jetsen</Author>
    <Description>CCTV Subtitle Sequence Generate by Jetsen</Description>
    <CreationDate>[DATE]</CreationDate>
    <RevisionDate>[DATE]</RevisionDate>
    <RevisionNumber>1</RevisionNumber>
    <Language>
      <Primary>0</Primary>
      <Secondary>0</Secondary>
    </Language>
    <VideoStandard>HD_1080_25i</VideoStandard>
    <SectionCount>1</SectionCount>
  </FileInfo>
  <TextSection>
    <SectionInfo>
      <ScreenCount>1008</ScreenCount>
      <BlockCount>2</BlockCount>
      <TimeCodeMode>2</TimeCodeMode>
      <StartTimeCode>[FIRST]</StartTimeCode>
      <EndTimeCode>[LAST]</EndTimeCode>
      <TrimCodeIn>0</TrimCodeIn>
      <TrimCodeOut>66373</TrimCodeOut>
      <DisplayParameters>
        <BlockParameters version="1.0">
          <Language></Language>
          <UnicodeBitField></UnicodeBitField>
          <Position X="125" Y="908" Width="390" Height="60" />
          <Bound X="125" Y="908" Width="390" Height="60" />
          <Font Name="黑体" Width="102" Height="62" Bold="0" Italic="0" Underline="0" />
          <FontLatin Name="Arial" Width="102" Height="62" Bold="0" Italic="0" Underline="0" />
          <LineAlign Align="0" />
          <Layout CharSpace="1" LineSpace="2" Alignment="0" Direction="0" />
          <TextColor R="229" G="229" B="229" A="255" />
          <Side Width="3" Direction="8" />
          <SideColor R="16" G="16" B="16" A="255" />
          <Edge Angle="1" Width="0" />
          <EdgeColor R="235" G="235" B="235" A="255" />
          <Shadow OffsetX="0" OffsetY="0" Blur="0" />
          <ShadowColor R="235" G="235" B="235" A="255" />
          <Background Mode="0" />
          <BackgroundColor R="0" G="0" B="0" A="0" />
        </BlockParameters>
        <BlockParameters version="1.0">
          <Language></Language>
          <UnicodeBitField></UnicodeBitField>
          <Position X="130" Y="974" Width="266" Height="47" />
          <Bound X="130" Y="974" Width="266" Height="47" />
          <Font Name="黑体" Width="54" Height="38" Bold="0" Italic="0" Underline="0" />
          <FontLatin Name="Arial" Width="54" Height="38" Bold="0" Italic="0" Underline="0" />
          <LineAlign Align="0" />
          <Layout CharSpace="2" LineSpace="2" Alignment="0" Direction="0" />
          <TextColor R="235" G="235" B="235" A="255" />
          <Side Width="3" Direction="8" />
          <SideColor R="16" G="16" B="16" A="255" />
          <Edge Angle="0" Width="0" />
          <EdgeColor R="235" G="235" B="235" A="255" />
          <Shadow OffsetX="0" OffsetY="0" Blur="0" />
          <ShadowColor R="235" G="235" B="235" A="255" />
          <Background Mode="0" />
          <BackgroundColor R="0" G="0" B="0" A="0" />
        </BlockParameters>
      </DisplayParameters>
      <Private>
        <FreeCG>IsContinuousClip=FALSE</FreeCG>
      </Private>
      <ActionIn>
        <TCIn>0</TCIn>
        <TCOut>0</TCOut>
        <Type>0</Type>
      </ActionIn>
      <ActionStay>
        <TCIn>0</TCIn>
        <TCOut>52</TCOut>
        <Type>0</Type>
      </ActionStay>
      <ActionOut>
        <TCIn>52</TCIn>
        <TCOut>53</TCOut>
        <Type>0</Type>
      </ActionOut>
    </SectionInfo>
'''

_CCTV_TAIL = '''  </TextSection>
</Document>'''



# ---------------------------------------------------------------- ABC iView
# <root fps="25" ...><reel><title start="00:00:01:00" end="00:00:03:520">:
# the last field is milliseconds however many digits it has ("|" between
# lines), unless every time has two, when they are hundredths.

def _sniff_abc(text, _extension):
    return _root_is(text, 'root') and '<reel' in text and bool(
        [title for title in _path(_parse(text), 'reel', 'title') if _attr(title, 'start') is not None])


def _read_abc(text, _fps):
    titles = _path(_parse(text), 'reel', 'title')
    times = [(_attr(title, 'start') or '', _attr(title, 'end') or '') for title in titles]
    hundredths = all(len(value) == 11 and value[8] == ':' for pair in times for value in pair)
    out = []
    for title, (start, end) in zip(titles, times):
        try:
            begin, finish = _clock_parts(start), _clock_parts(end)
        except ValueError:
            continue
        if hundredths:
            begin, finish = (common.rounded(int(value) + (value - int(value)) * 10) for value in (begin, finish))
        out.append({'start': begin, 'end': finish, 'text': _text(_inner(title).replace('|', '\n'))})
    return _segments(out)


def _abc_time(seconds):
    hours, minutes, secs, millis = _hmsm(seconds)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}:{millis:02d}'


def _write_abc(segments, _fps):
    reel = _E('reel', {'start': '', 'first': '', 'last': ''})
    for segment in segments:
        reel.add(_E('title', {'start': _abc_time(segment['start']), 'end': _abc_time(segment['end'])},
                    text=_plain(segment, '|')))
    root = _E('root', {'fps': '25', 'movie': 'program title', 'language': 'GBR:English (UK)', 'font': 'Arial',
                       'style': 'normal', 'size': '48'}, [reel])
    return _document(root)


_layout(id='ABCIVIEW', name='ABC iView XML', extensions=('xml',), sniff=_sniff_abc, read=_read_abc,
        write=_write_abc, se_class=('AbcIViewer',))


# ------------------------------------------- After Effects ft-MarkerExporter
# <xml><layers><layer><marker><comment value="..."/><time value="1"/>
# <duration value="2.52"/>: seconds, "||" between lines.

def _sniff_ftme(text, _extension):
    return _root_is(text, 'xml') and '<layers' in text and bool(_path(_parse(text), 'layers', 'layer', 'marker'))


def _read_ftme(text, _fps):
    out = []
    for marker in _path(_parse(text), 'layers', 'layer', 'marker'):
        try:
            start = _number(_attr(_kid(marker, 'time'), 'value'))
            duration = _number(_attr(_kid(marker, 'duration'), 'value'))
        except (TypeError, ValueError):
            continue
        comment = _attr(_kid(marker, 'comment'), 'value') or ''
        out.append({'start': common.rounded(start), 'end': common.rounded(start + duration),
                    'text': _text(comment.replace('||', '\n'))})
    return _segments(out)


def _write_ftme(segments, _fps):
    layer = _E('layer', {'name': 'myLayer', 'index': '1'})
    for segment in segments:
        layer.add(_E('marker', children=[
            _E('comment', {'value': _plain(segment, '||')}),
            _E('time', {'value': _net_number(_ms(segment['start']) / 1000.0)}),
            _E('duration', {'value': _net_number((_ms(segment['end']) - _ms(segment['start'])) / 1000.0)})]))
    root = _E('xml', children=[_E('general', children=[_E('version', text='1')]), _E('layers', children=[layer])])
    return _document(root)


_layout(id='AFTEREFFECTSMARKERS', name='Adobe After Effects markers (ft-MarkerExporter XML)', extensions=('xml',),
        sniff=_sniff_ftme, read=_read_ftme, write=_write_ftme, se_class=('AdobeAfterEffectsFTME',), kind='markers')


# ------------------------------------------------------------------ EEG 708
# <EEG708Captions><Caption timecode="00:00:01:00"><Text>...</Text></Caption>
# <Caption timecode="00:00:03:13"/>: a caption, then an empty one where it
# is cleared. Frames at the file's rate.

def _sniff_eeg708(text, _extension):
    return _root_is(text, 'EEG708Captions') and bool(_kids(_parse(text), 'Caption'))


def _read_eeg708(text, fps):
    out, last = [], None
    for caption in _kids(_parse(text), 'Caption'):
        try:
            time = _from_timecode(_attr(caption, 'timecode') or '', fps)
        except ValueError:
            continue
        if last is not None:
            last['end'] = time
        words = _kid(caption, 'Text')
        if words is None:
            # The clear after a caption: its end is set, the next caption
            # starts another.
            last = None
            continue
        last = {'start': time, 'end': common.rounded(time + 3.0),
                'text': _text(re.sub(r'<br\s*/?>', '\n', _inner(words)))}
        out.append(last)
    return _segments(out)


def _write_eeg708(segments, fps):
    root = _E('EEG708Captions')
    for segment in segments:
        root.add(_E('Caption', {'timecode': _timecode_clamped(segment['start'], fps)},
                    [_E('Text', text=_raw(segment))]))
        root.add(_E('Caption', {'timecode': _timecode_clamped(segment['end'], fps)}))
    return _document(root)


_layout(id='EEG708XML', name='EEG 708 captions XML', extensions=('xml',), sniff=_sniff_eeg708, read=_read_eeg708,
        write=_write_eeg708, se_class=('Eeg708',), frames=True)


# ------------------------------------------------------------------ ESUB-XF
# The FAB subtitle exchange format (urn:esub-xf): <subtitle display=""
# clear=""><hregion><line><span italic="on">: SMPTE time codes at the
# frame rate the root declares, or milliseconds (timebase="msec").

_ESUB_NAMESPACE = 'urn:esub-xf'
_ESUB_COLORS = {'white': 'FFFFFF', 'green': '72FD59', 'cyan': '91FFFF', 'purple': 'F55FF5', 'red': 'FF2D34',
                'blue': '4545FF', 'yellow': 'E8E858', 'violet': '8505FD'}


def _sniff_esub(text, _extension):
    root = _parse(text) if _root_is(text, 'esub-xf') else None
    return root is not None and bool(_path(root, 'subtitlelist', 'subtitle'))


def _read_esub(text, fps):
    root = _parse(text)
    smpte = _attr(root, 'timebase') != 'msec'
    try:
        declared = float(_attr(root, 'framerate'))
        if smpte and 1 < declared < 200:
            fps = declared
    except (TypeError, ValueError):
        pass

    def time(value):
        return _from_timecode(value, fps) if smpte else common.rounded(int(value) / 1000.0)

    out = []
    for subtitle in _path(root, 'subtitlelist', 'subtitle'):
        region = _kid(subtitle, 'hregion')
        lines = []
        for line in _kids(region, 'line'):
            spans = _kids(line, 'span')
            if not spans:
                lines.append(_inner(line).strip())
                continue
            joined = ''
            for span in spans:
                words = _inner(span)
                for name, tag in (('italic', 'i'), ('bold', 'b'), ('underline', 'u')):
                    if _attr(span, name) == 'on':
                        words = f'<{tag}>{words}</{tag}>'
                color = _attr(span, 'textcolor')
                if color in _ESUB_COLORS and color != 'white':
                    words = f'<font color="#{_ESUB_COLORS[color]}">{words}</font>'
                # Spans are words apart, unless their own spaces say so.
                if joined and not joined[-1:].isspace() and not words[:1].isspace():
                    joined += ' '
                joined += words
            lines.append(joined.strip())
        try:
            segment = {'start': time(_attr(subtitle, 'display')), 'end': time(_attr(subtitle, 'clear')),
                       'text': _text('\n'.join(lines))}
        except (TypeError, ValueError):
            continue
        if _attr(region, 'vposition') == 'top':
            segment['text'] = _with_keypad(segment['text'], 8)
        out.append(segment)
    return _segments(out)


def _esub_color(value):
    """The nearest of the eight colours ESUB-XF allows."""
    if value in _ESUB_COLORS:
        return value
    try:
        wanted = markup.color_hex(value)
    except Exception:       # noqa: BLE001 - a colour it cannot read is none
        wanted = None
    if not wanted:
        return ''
    red, green, blue = (int(wanted[index:index + 2], 16) for index in (1, 3, 5))
    return min(_ESUB_COLORS, key=lambda name: abs(int(_ESUB_COLORS[name][0:2], 16) - red)
               + abs(int(_ESUB_COLORS[name][2:4], 16) - green) + abs(int(_ESUB_COLORS[name][4:6], 16) - blue))


def _esub_spans(line, state):
    """The spans of one line with <i>, <b>, <u> and <font color> in it.
    `state` carries the styles still open into the next line."""
    spans, buffer, index = [], [], 0

    def flush():
        if buffer:
            attrs = {}
            if state['color']:
                attrs['textcolor'] = _esub_color(state['color'])
            for name in ('italic', 'bold', 'underline'):
                if state[name]:
                    attrs[name] = 'on'
            spans.append(_E('span', attrs, text=''.join(buffer)))
            buffer.clear()

    tags = {'<i>': ('italic', True), '</i>': ('italic', False), '<b>': ('bold', True), '</b>': ('bold', False),
            '<u>': ('underline', True), '</u>': ('underline', False)}
    while index < len(line):
        lower = line[index:].lower()
        tag = next((tag for tag in tags if lower.startswith(tag)), None)
        if tag:
            flush()
            state[tags[tag][0]] = tags[tag][1]
            index += len(tag)
        elif lower.startswith('<font '):
            flush()
            state['color'] = ''
            end = line.find('>', index)
            if end < 0:
                break
            found = re.search(r'\scolor=["\']?([^"\'\s>]+)', line[index:end + 1], re.I)
            state['color'] = found.group(1) if found else ''
            index = end + 1
        elif lower.startswith('</font>'):
            flush()
            state['color'] = ''
            index += 7
        else:
            buffer.append(line[index])
            index += 1
    flush()
    return spans


def _write_esub(segments, fps):
    listing = _E('subtitlelist', {'language': 'eng', 'langname': 'English', 'type': 'translation'})
    for segment in segments:
        region = _E('hregion', {'vposition': 'top'} if _keypad(segment) in (7, 8, 9) else None)
        text = re.sub(r'\{\\[^}]*\}', '', _raw(segment))
        styled = any(tag in text.lower() for tag in ('<i>', '<b>', '<font'))
        state = {'italic': False, 'bold': False, 'underline': False, 'color': ''}
        for line in text.split('\n'):
            region.add(_E('line', children=_esub_spans(line, state)) if styled else _E('line', text=line))
        listing.add(_E('subtitle', {'display': _timecode(segment['start'], fps), 'clear': _timecode(segment['end'], fps)},
                       [region]))
    root = _E('esub-xf', {'xmlns': _ESUB_NAMESPACE, 'framerate': _net_number(fps), 'timebase': 'smpte'}, [listing])
    return _document(root)


_layout(id='ESUBXF', name='ESUB-XF', extensions=('xml',), sniff=_sniff_esub, read=_read_esub, write=_write_esub,
        se_class=('ESubXf',), frames=True)


# ------------------------------------------------------------ Film Edit XML
# <filmeditxml> with the frame rate in <fps>, then <subtitle> elements:
# <text> ("\N" between lines), <in> and <out> time codes, <dur> "SS:FF".

def _sniff_filmedit(text, _extension):
    return _root_is(text, 'filmeditxml') and bool(_kids(_parse(text), 'subtitle'))


def _read_filmedit(text, fps):
    root = _parse(text)
    try:
        fps = float(_inner(_kid(root, 'fps'))) or fps
    except ValueError:
        pass
    out = []
    for subtitle in _kids(root, 'subtitle'):
        try:
            start = _from_timecode(_inner(_kid(subtitle, 'in')), fps)
            end = _from_timecode(_inner(_kid(subtitle, 'out')), fps)
        except ValueError:
            continue
        words = _text(_inner(_kid(subtitle, 'text')).replace('\\N', '\n'))
        if end > 0 and words:
            out.append({'start': start, 'end': end, 'text': words})
    return _segments(out)


def _write_filmedit(segments, fps):
    root = _E('filmeditxml', children=[
        _E('font', text='Arial'), _E('points', text='22'), _E('width', text='720'), _E('height', text='576'),
        _E('virtualwidth', text='586'), _E('virtualheight', text='330'), _E('par', text='1420'),
        _E('fps', text=_net_number(fps)), _E('dropped', text='False')])
    for number, segment in enumerate(segments):
        duration = _timecode_clamped(_ms(segment['end']) / 1000.0 - _ms(segment['start']) / 1000.0, fps)[6:]
        root.add(_E('subtitle', children=[
            _E('num', text=str(number)), _E('dur', text=duration), _E('text', text=_plain(segment, '\\N')),
            _E('in', text=_timecode_clamped(segment['start'], fps)),
            _E('out', text=_timecode_clamped(segment['end'], fps)),
            _E('align', text='C'), _E('posx', text='0'), _E('posy', text='308'), _E('memo')]))
    return _document(root)


_layout(id='FILMEDITXML', name='Film Edit XML', extensions=('xml',), sniff=_sniff_filmedit, read=_read_filmedit,
        write=_write_filmedit, se_class=('FilmEditXml',), frames=True)


# ------------------------------------------------- Flash cue points (FLVCore)
# <FLVCoreCuePoints><CuePoint><Time>1000</Time><Type>event</Type>
# <Name>text</Name><Parameters> with a "duration" one, in milliseconds.
# Subtitle Edit's NkhCuePoints writes this same file.

def _sniff_flvcore(text, _extension):
    return _root_is(text, 'FLVCoreCuePoints') and bool(_kids(_parse(text), 'CuePoint'))


def _read_flvcore(text, _fps):
    out = []
    for cue in _kids(_parse(text), 'CuePoint'):
        try:
            start = int(_inner(_kid(cue, 'Time')).strip()) / 1000.0
        except ValueError:
            continue
        words = _inner(_kid(cue, 'Name'))
        duration = None
        for parameter in _path(cue, 'Parameters', 'Parameter'):
            if _inner(_kid(parameter, 'Name')).strip() == 'duration':
                try:
                    duration = int(_inner(_kid(parameter, 'Value')).strip()) / 1000.0
                except ValueError:
                    pass
        if not duration:
            duration = _optimal(words)
        out.append({'start': common.rounded(start), 'end': common.rounded(start + duration), 'text': _text(words)})
    return _segments(_until_next(out))


def _write_flvcore(segments, _fps):
    root = _E('FLVCoreCuePoints', {'Version': '1'})
    for segment in segments:
        parameters = _E('Parameters')
        for name, value in (('source', 'transcription'), ('duration', str(_ms(segment['end']) - _ms(segment['start']))),
                            ('confidence', '50')):
            parameters.add(_E('Parameter', children=[_E('Name', text=name), _E('Value', text=value)]))
        root.add(_E('CuePoint', children=[_E('Time', text=str(_ms(segment['start']))), _E('Type', text='event'),
                                          _E('Name', text=_raw(segment)), parameters]))
    return _document(root)


_layout(id='FLVCUEPOINTS', name='Flash video cue points XML (FLVCore)', extensions=('xml',), sniff=_sniff_flvcore,
        read=_read_flvcore, write=_write_flvcore, se_class=('FLVCoreCuePoints', 'NkhCuePoints'))


# ----------------------------------------------------------- NKH cue points
# <cuepoints><cuepoint time="1.5"><subtitle>text</subtitle></cuepoint>
# <cuepoint time="3.5"/>: seconds; a cue point with no subtitle after one
# with a subtitle is where that one ends.

def _sniff_nkh(text, _extension):
    return _root_is(text, 'cuepoints') and any(
        _attr(cue, 'time') is not None and _kid(cue, 'subtitle') is not None for cue in _kids(_parse(text), 'cuepoint'))


def _read_nkh(text, _fps):
    out, open_ = [], False
    for cue in _kids(_parse(text), 'cuepoint'):
        try:
            time = common.rounded(_number(_attr(cue, 'time')))
        except (TypeError, ValueError):
            open_ = False
            continue
        if _kid(cue, 'subtitle') is not None:
            out.append({'start': time, 'end': common.rounded(time + 2.0), 'text': _text(_inner(cue))})
            open_ = True
        elif open_:
            out[-1]['end'] = time
    return _segments(out)


_layout(id='NKHCUEPOINTS', name='NKH cue points XML', extensions=('xml',), sniff=_sniff_nkh, read=_read_nkh,
        se_class=('NkhCuePoints',))


# ---------------------------------------------------------- UT subtitle XML
# <uts><ut secOut="3.52" secIn="1.0"><![CDATA[text<br>line]]></ut>.

def _sniff_uts(text, _extension):
    return _root_is(text, 'uts') and any(_attr(ut, 'secIn') is not None for ut in _kids(_parse(text), 'ut'))


def _read_uts(text, _fps):
    out = []
    for ut in _descendants(_parse(text), 'ut'):
        try:
            start, end = _number(_attr(ut, 'secIn')), _number(_attr(ut, 'secOut'))
        except (TypeError, ValueError):
            continue
        words = re.sub(r'<br\s*/?>', '\n', _inner(ut), flags=re.I)
        out.append({'start': common.rounded(start), 'end': common.rounded(end), 'text': _text(words)})
    return _segments(out)


def _write_uts(segments, _fps):
    root = _E('uts')
    for segment in segments:
        words = _raw(segment).replace('\n', '<br>')
        # A CDATA section cannot hold "]]>": then the text, escaped.
        root.add(_E('ut', {'secOut': _seconds_text(segment['end']), 'secIn': _seconds_text(segment['start'])},
                    [words if ']]>' in words else _CData(words)]))
    return _document(root)


_layout(id='UTSUBTITLEXML', name='UT subtitle XML', extensions=('xml',), sniff=_sniff_uts, read=_read_uts,
        write=_write_uts, se_class=('UTSubtitleXml',))


# ------------------------------------------------------ YouTube annotations
# <document><annotations><annotation style="speech"><TEXT>...</TEXT>
# <segment><movingRegion><anchoredRegion t="0:00:01.0"/> twice: when it
# appears and when it goes; the fraction is whole milliseconds.

def _sniff_annotations(text, _extension):
    return _root_is(text, 'document') and '</TEXT>' in text and bool(_read_annotations_found(_parse(text)))


def _annotation_time(value):
    parts = [int(part) for part in re.split(r'[.:]', value.strip()) if part != '']
    if len(parts) == 3:
        parts = [0] + parts
    hours, minutes, secs, millis = parts
    return common.rounded(hours * 3600 + minutes * 60 + secs + millis / 1000.0)


def _read_annotations_found(root):
    out = []
    for annotation in _descendants(root, 'annotation'):
        words = _kid(annotation, 'TEXT')
        regions = _path(annotation, 'segment', 'movingRegion', 'anchoredRegion')
        if len(regions) != 2:
            regions = _path(annotation, 'segment', 'movingRegion', 'rectRegion')
        if _attr(annotation, 'style') is None or words is None or len(regions) != 2:
            continue
        try:
            out.append({'start': _annotation_time(_attr(regions[0], 't')), 'end': _annotation_time(_attr(regions[1], 't')),
                        'text': _text(_inner(words))})
        except (TypeError, ValueError):
            continue
    return out


def _read_annotations(text, _fps):
    return _segments(sorted(_read_annotations_found(_parse(text)), key=lambda segment: segment['start']))


def _annotation_text(seconds):
    hours, minutes, secs, millis = _hmsm(seconds)
    return f'{hours}:{minutes:02d}:{secs:02d}.{millis}'


def _write_annotations(segments, _fps):
    annotations = _E('annotations')
    for number, segment in enumerate(segments, 1):
        moving = _E('movingRegion', {'type': 'anchored'}, [
            _E('anchoredRegion', {'t': _annotation_text(segment['start']), 'd': '0'}),
            _E('anchoredRegion', {'t': _annotation_text(segment['end']), 'd': '0'})])
        annotations.add(_E('annotation', {'id': f'annotation_{number}', 'author': 'Subtitld', 'type': 'text',
                                          'style': 'speech'},
                           [_E('TEXT', text=_raw(segment)), _E('segment', children=[moving])]))
    return _document(_E('document', children=[_E('requestheader', {'video_id': 'X'}), annotations]))


_layout(id='YOUTUBEANNOTATIONS', name='YouTube annotations XML', extensions=('xml',), sniff=_sniff_annotations,
        read=_read_annotations, write=_write_annotations, se_class=('YouTubeAnnotations',))


# ---------------------------------------------------------- TMPGEnc subtitles
# TMPGEnc's .xsubtitle: ten layouts (where a subtitle sits, the last one
# italic), then <Subtitle><SubtitleItem layoutindex="7" starttime=
# "00:00:01,000" endtime="..."><Text><![CDATA[line\nline]]></Text>: "\n"
# as two characters between lines. TMPGEnc Authoring Works 5 ends every
# text with one more "\n"; TMPGEnc Video Mastering Works does not.

_TMPGENC_LAYOUTS = (
    # (name, position, horizontal, vertical, text alignment, italic)
    ('Picture Top Left layout', 0, 0, 0, 0, 0), ('Picture Top Center layout', 1, 1, 0, 1, 0),
    ('Picture Top Right layout', 2, 2, 0, 2, 0), ('Picture Middle Left layout', 3, 0, 1, 0, 0),
    ('Picture Middle Center layout', 4, 1, 1, 1, 0), ('Picture Middle Right layout', 5, 2, 1, 2, 0),
    ('Picture Bottom Left layout', 6, 0, 2, 0, 0), ('Picture Bottom Center layout', 7, 1, 2, 1, 0),
    ('Picture Bottom Right layout', 8, 2, 2, 2, 0), ('Picture Bottom Center Italic layout', 7, 1, 2, 1, 1))
# A layout's position (0 top left ... 8 bottom right) as a keypad number.
_TMPGENC_KEYPAD = {0: 7, 1: 8, 2: 9, 3: 4, 4: 5, 5: 6, 6: 1, 7: 2, 8: 3}


def _tmpgenc_head():
    items = []
    for index, (name, position, horizontal, vertical, align, italic) in enumerate(_TMPGENC_LAYOUTS):
        # The first layout's line has two spaces after it in TMPGEnc's own
        # file, and so in Subtitle Edit's.
        items.append(f"""        <LayoutItem index='{index}'>
            <Name>
                <![CDATA[{name}]]>
            </Name>
            <Position>{position}</Position>
            <HorizonAlign>{horizontal}</HorizonAlign>{'  ' if index == 0 else ''}
            <VerticalAlign>{vertical}</VerticalAlign>
            <OffsetX>0.001</OffsetX>
            <OffsetY>0.001</OffsetY>
            <FontName>
                <![CDATA[Tahoma]]>
            </FontName>
            <FontHeight>0.067</FontHeight>
            <FontColor>17588159451135</FontColor>
            <FontBold>0</FontBold>
            <FontItalic>{italic}</FontItalic>
            <FontUnderline>0</FontUnderline>
            <FontStrikeOut>0</FontStrikeOut>
            <DirectionVertical>0</DirectionVertical>
            <BorderActive>1</BorderActive>
            <BorderSize>0.005</BorderSize>
            <BorderColor>0</BorderColor>
            <BorderOpacity>1</BorderOpacity>
            <BackgroundActive>0</BackgroundActive>
            <BackgroundSize>0.005</BackgroundSize>
            <BackgroundColor>0</BackgroundColor>
            <BackgroundOpacity>1</BackgroundOpacity>
            <FadeInActive>0</FadeInActive>
            <FadeInTime>1000</FadeInTime>
            <FadeOutActive>0</FadeOutActive>
            <FadeOutTime>1000</FadeOutTime>
            <ScrollDirectionIndex>0</ScrollDirectionIndex>
            <TextAlign>{align}</TextAlign>
            <DirectionRightToLeft>0</DirectionRightToLeft>
        </LayoutItem>
""")
    return "<?xml version='1.0' encoding='UTF-8'?>\n<TMPGEncVMESubtitleTextFormat>\n    <Layout>\n" + ''.join(items) + '    </Layout>\n'


def _tmpgenc_items(root):
    """[(item, its text as written: "\\n" still two characters)]."""
    out = []
    for item in _path(root, 'Subtitle', 'SubtitleItem'):
        holder = _kid(item, 'Text')
        if holder is None:
            continue
        parts = [(holder.text or '').strip()]
        for child in holder:
            parts.append('\n' if _local(child.tag) == 'br' else _inner(child).strip())
            parts.append((child.tail or '').strip())
        out.append((item, ''.join(parts)))
    return out


def _sniff_tmpgenc(text, _extension, authoring_works):
    if not _root_is(text, 'TMPGEncVMESubtitleTextFormat') or '<Subtitle' not in text:
        return False
    items = _tmpgenc_items(_parse(text))
    ending = [words.endswith('\\n') for _item, words in items]
    return bool(items) and (all(ending) if authoring_works else not all(ending))


def _tmpgenc_time(value):
    value = value.strip()
    if value.endswith('s'):
        return common.rounded(float(value[:-1]))
    return _clock_parts(value)


def _read_tmpgenc(text, _fps):
    root = _parse(text)
    layouts = [(_inner(_kid(item, 'FontItalic')).strip() == '1', _inner(_kid(item, 'Position')).strip())
               for item in _path(root, 'Layout', 'LayoutItem')]
    out, previous_end = [], 0.0
    for item, words in _tmpgenc_items(root):
        start = _tmpgenc_time(_attr(item, 'starttime')) if _attr(item, 'starttime') else previous_end
        end = _tmpgenc_time(_attr(item, 'endtime')) if _attr(item, 'endtime') else common.rounded(start + 3.0)
        previous_end = end
        words = _text(words.replace('\\n', '\n'))
        try:
            italic, position = layouts[int(_attr(item, 'layoutindex'))]
        except (TypeError, ValueError, IndexError):
            italic, position = False, '7'
        if italic and words:
            words = f'<i>{words}</i>'
        keypad = _TMPGENC_KEYPAD.get(int(position) if position.isdigit() else 7, 2)
        out.append({'start': start, 'end': end, 'text': _with_keypad(words, keypad)})
    return _segments(out)


def _tmpgenc_index(segment):
    keypad = _keypad(segment)
    if keypad != 2:
        return {7: 0, 8: 1, 9: 2, 4: 3, 5: 4, 6: 5, 1: 6, 3: 8}[keypad]
    return 9 if common.italic(segment) else 7


def _write_tmpgenc(segments, authoring_works):
    items = []
    for segment in segments:
        words = _plain(segment, '\\n') + ('\\n' if authoring_works else '')
        holder = _E('Text', text=words) if ']]>' in words else _E('Text', children=[_CData(words)])
        item = _E('SubtitleItem', {'layoutindex': str(_tmpgenc_index(segment)), 'enable': '1',
                                   'starttime': common.clock(segment['start']), 'endtime': common.clock(segment['end'])},
                  [holder])
        items.append(_node(item, 2))
    # Subtitle Edit pastes its XML writer's items where the layout file
    # has "@", eight spaces in: the first item keeps those, the others
    # the writer's four.
    body = '\n'.join(items).strip()
    return _tmpgenc_head() + '    <Subtitle>\n        ' + body + '\n    </Subtitle>\n</TMPGEncVMESubtitleTextFormat>'


_layout(id='TMPGENCVME', name='TMPGEnc Video Mastering Works subtitles', extensions=('xsubtitle',),
        sniff=lambda text, extension: _sniff_tmpgenc(text, extension, False), read=_read_tmpgenc,
        write=lambda segments, _fps: _write_tmpgenc(segments, False), se_class=('TmpegEncXml',))
_layout(id='TMPGENCAW5', name='TMPGEnc Authoring Works 5 subtitles', extensions=('xsubtitle',),
        sniff=lambda text, extension: _sniff_tmpgenc(text, extension, True), read=_read_tmpgenc,
        write=lambda segments, _fps: _write_tmpgenc(segments, True), se_class=('TmpegEncAW5',))


# ----------------------------------------------------- Apple property list
# A .caption plist: <plist><array><dict> with <key>in</key><real>1.0</real>,
# <key>out</key>, <key>text</key><string>, <key>text2</key>... a line each.

def _sniff_plist(text, _extension):
    return _root_is(text, 'plist') and '<dict' in text and bool(_path(_parse(text), 'array', 'dict'))


def _read_plist(text, _fps):
    out = []
    for entry in _path(_parse(text), 'array', 'dict'):
        key, segment, lines = '', {}, []
        for child in entry:
            if _local(child.tag) == 'key':
                key = _inner(child)
            elif key in ('in', 'out'):
                try:
                    segment['start' if key == 'in' else 'end'] = common.rounded(_number(_inner(child)))
                except ValueError:
                    pass
            elif key.startswith('text'):
                lines.append(_inner(child))
        segment['text'] = _text('\n'.join(lines))
        if segment['text'] and segment.get('end', 0) > 0:
            segment.setdefault('start', 0.0)
            out.append(segment)
    return _segments(out)


def _write_plist(segments, _fps):
    array = _E('array')
    for segment in segments:
        entry = array.add(_E('dict', children=[_E('key', text='in'), _E('real', text=_seconds_text(segment['start'])),
                                               _E('key', text='out'), _E('real', text=_seconds_text(segment['end']))]))
        for number, line in enumerate(_raw(segment).split('\n'), 1):
            entry.add(_E('key', text='text' if number == 1 else f'text{number}'))
            entry.add(_E('string', text=line))
    return _document(_E('plist', children=[array])).replace(
        '<plist>', '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                   '<plist version="1.0">', 1)


_layout(id='PLISTCAPTION', name='Apple property list captions', extensions=('caption',), sniff=_sniff_plist,
        read=_read_plist, write=_write_plist, se_class=('PListCaption',))


# ------------------------------------------------------------------ ATS ISS
# ATS's ISS project (.ats): a track's <StItem TC="ms"> rows, each with
# three <StText>: the text, a second line, and the time code. A row with
# text starts a subtitle, the next row (an empty one) ends it. The time
# codes count frames at 29.97 when the track says Use2997DropFrame.

def _sniff_iss(text, _extension):
    return _root_is(text, 'ISS') and '<StTextList' in text and bool(_descendants(_parse(text), 'StItem'))


def _read_iss(text, fps):
    root = _parse(text)
    property_ = next(iter(_path(root, 'TrackList', 'Track', 'FcpProperty')), None)
    if _attr(property_, 'Use2997DropFrame') == '1':
        fps = 29.97
    rows = []
    for item in _descendants(root, 'StItem'):
        try:
            start = int(_attr(item, 'TC')) / 1000.0
        except (TypeError, ValueError):
            continue
        texts = _path(item, 'StTextList', 'StText')
        if len(texts) == 3 and re.fullmatch(r'\d\d:\d\d:\d\d:\d\d', _inner(texts[2])):
            start = _from_timecode(_inner(texts[2]), fps)
        words = _text('\n'.join(_inner(node) for node in texts[:2]))
        rows.append({'start': common.rounded(start), 'text': words})
    out = []
    for index, row in enumerate(rows):
        if row['text']:
            following = rows[index + 1]['start'] if index + 1 < len(rows) else row['start'] + _optimal(row['text'])
            out.append({'start': row['start'], 'end': common.rounded(following), 'text': row['text']})
    return _segments(out)


_ISS_ROW = '''        <StItem Memo="" TC="{tc}" Row="{row}">
          <StTextList>
    <StText StyleName="해설자" Mark="0">{text}</StText>
    <StText StyleName="해설자" Mark="0" />
    <StText StyleName="해설자" Mark="0">{code}</StText>
</StTextList>
        </StItem>
'''


def _write_iss(segments, _fps):
    rows, number = [], 1
    for segment in segments:
        # The template's track counts frames at 29.97 (Use2997DropFrame),
        # so the time codes are written at that rate too.
        rows.append(_ISS_ROW.format(tc=_ms(segment['start']), row=number, text=_escape_text(_raw(segment)),
                                    code=_timecode(segment['start'], 29.97)))
        rows.append(_ISS_ROW.format(tc=_ms(segment['end']), row=number + 1, text='',
                                    code=common.clock(segment['end'])))
        number += 2
    return _ISS_HEAD + ''.join(rows) + _ISS_TAIL


_layout(id='ATSISS', name='ATS ISS project', extensions=('ats',), sniff=_sniff_iss, read=_read_iss, write=_write_iss,
        se_class=('IssXml',))


# ------------------------------------------------------------- Caraoke XML
# .crk: <caraoke><paragraph><item tc1="1000" tc2="3520">text</item>.

def _sniff_caraoke(text, _extension):
    return _root_is(text, 'caraoke') and bool(_descendants(_parse(text.replace('< /', '</')), 'item'))


def _read_caraoke(text, _fps):
    out = []
    for item in _descendants(_parse(text.replace('< /', '</')), 'item'):
        try:
            out.append({'start': common.rounded(_number(_attr(item, 'tc1')) / 1000.0),
                        'end': common.rounded(_number(_attr(item, 'tc2')) / 1000.0), 'text': _text(_inner(item))})
        except (TypeError, ValueError):
            continue
    return _segments(out)


def _write_caraoke(segments, _fps):
    paragraph = _E('paragraph', {'attr': ''})
    for segment in segments:
        paragraph.add(_E('item', {'tc1': str(_ms(segment['start'])), 'tc2': str(_ms(segment['end'])), 'attr': ''},
                         text=_raw(segment)))
    return _document(_E('caraoke', {'name': '', 'filename': ''}, [paragraph]))


_layout(id='CARAOKEXML', name='Caraoke XML', extensions=('crk',), sniff=_sniff_caraoke, read=_read_caraoke,
        write=_write_caraoke, se_class=('CaraokeXml',))


# ------------------------------------------------------------------ F4 XML
# f4transkript's XML: the whole transcript in one attribute, <content
# content="...">, each utterance followed by the time it ends, "#00:00:03-5#"
# (hours, minutes, seconds and tenths).

_F4_STAMP = re.compile(r'^\d\d:\d\d:\d\d-\d$')


def _f4_time(stamp):
    hours, minutes, secs, tenths = (int(part) for part in re.split(r'[:-]', stamp))
    return common.rounded(hours * 3600 + minutes * 60 + secs + min(999, tenths * 100) / 1000.0)


def f4_segments(text):
    """The utterances of f4's transcript `text` (also its .txt export)."""
    out, current, words = [], None, []
    for part in [part for part in text.strip().split('#') if part]:
        if _F4_STAMP.match(part):
            said = _text('\n'.join(words))
            if current is None and said:
                # Before the first stamp: an utterance from the start.
                out.append({'start': 0.0, 'end': _f4_time(part), 'text': said})
                words = []
                continue
            if current is None:
                current = {'start': 0.0}
            if current['start'] < 0.00001 or not said:
                current['start'] = _f4_time(part)
            else:
                out.append({'start': current['start'], 'end': _f4_time(part), 'text': said})
                current, words = None, []
        else:
            if current is None and out:
                current = {'start': out[-1]['end']}
            words.append(part.strip())
    said = _text('\n'.join(words))
    if said and out:
        start = current['start'] if current else 0.0
        out.append({'start': start, 'end': common.rounded(start + 3.0), 'text': said})
    return out


def f4_text(segments):
    """`segments` as f4's transcript: each one's words, then its end."""
    parts = []
    for segment in segments:
        hours, minutes, secs, millis = _hmsm(segment['end'])
        parts.append(f"{_plain(segment)} #{hours:02d}:{minutes:02d}:{secs:02d}-{min(9, round(millis / 100.0))}# ")
    return ''.join(parts).strip()


def _sniff_f4xml(text, _extension):
    return _root_is(text, 'transcript') and _attr(_kid(_parse(text), 'content'), 'content') is not None


def _read_f4xml(text, _fps):
    return _segments(f4_segments(_attr(_kid(_parse(text), 'content'), 'content') or ''))


def _write_f4xml(segments, _fps):
    root = _E('transcript', children=[_E('head', {'mediafile': ''}), _E('content', {'content': f4_text(segments)}),
                                      _E('style', text='')])
    return _document(root, standalone='no')


_layout(id='F4XML', name='f4transkript XML', extensions=('xml',), sniff=_sniff_f4xml, read=_read_f4xml,
        write=_write_f4xml, se_class=('F4Xml',), kind='transcript')


# ------------------------------------------------------------------ OpenDVT
# A deposition video transcript: <OpenDVT><Lines><Line><TimeMs>1000</TimeMs>
# <Text>...</Text>: a start a line, each line up until the words are said.

def _sniff_opendvt(text, _extension):
    return _root_is(text, 'OpenDVT') and bool(_path(_parse(text), 'Lines', 'Line'))


def _read_opendvt(text, _fps):
    out = []
    for line in _path(_parse(text), 'Lines', 'Line'):
        holder = _kid(line, 'Text')
        words = ''
        if holder is not None:
            words = (holder.text or '') + ''.join(
                ('\n' if _local(child.tag) == 'br' else _inner(child)) + (child.tail or '') for child in holder)
        try:
            start = int(_inner(_kid(line, 'TimeMs')).strip()) / 1000.0
        except ValueError:
            start = 0.0
        words = _text(words)
        out.append({'start': common.rounded(start), 'end': common.rounded(start + _optimal(words)), 'text': words})
    return _segments(_until_next(out, 0.0))


def _write_opendvt(segments, _fps):
    lines = []
    for number, segment in enumerate(segments):
        lines.append(_E('Line', {'ID': str(number)}, [
            _E('Stream', text='0'), _E('TimeMs', text=str(_ms(segment['start']))), _E('PageNo', text='1'),
            _E('LineNo', text='1'), _E('QA', text='-'), _E('Text', text=_plain(segment))]))
    return (_OPENDVT_HEAD.replace('[TITLE]', 'Subtitle') + f'<Lines Count="{len(segments)}">\n' + _nodes(lines, 2)
            + _OPENDVT_TAIL)


_layout(id='OPENDVT', name='OpenDVT deposition transcript', extensions=('xml',), sniff=_sniff_opendvt,
        read=_read_opendvt, write=_write_opendvt, se_class=('OpenDvt',), kind='transcript')


# ----------------------------------------------------------- Vocapia split
# Vocapia's speech recognition XML: <AudioDoc><SegmentList><SpeechSegment
# stime="1.0" etime="3.52" spkid="...">, the words inside, "<s/>" written
# between lines.

def _sniff_vocapia(text, _extension):
    return _root_is(text, 'AudioDoc') and bool(_path(_parse(text), 'SegmentList', 'SpeechSegment'))


def _read_vocapia(text, _fps):
    out = []
    for speech in _path(_parse(text), 'SegmentList', 'SpeechSegment'):
        try:
            start, end = _number(_attr(speech, 'stime')), _number(_attr(speech, 'etime'))
        except (TypeError, ValueError):
            continue
        words = re.sub(r'<s\s*/>', '\n', _inner(speech))
        segment = {'start': common.rounded(start), 'end': common.rounded(end),
                   'text': _text(re.sub(r'[ \t]+', ' ', words))}
        if _attr(speech, 'spkid'):
            segment['speaker'] = _attr(speech, 'spkid')
        out.append(segment)
    return _segments(out)


def _write_vocapia(segments, _fps):
    listing = _E('SegmentList')
    for segment in segments:
        listing.add(_E('SpeechSegment', {'stime': _seconds_text(segment['start']), 'etime': _seconds_text(segment['end'])},
                       text=_plain(segment, '<s/>')))
    return _document(_E('AudioDoc', {'name': 'Subtitle'}, [_E('SpeakerList'), listing]))


_layout(id='VOCAPIASPLIT', name='Vocapia speech segments XML', extensions=('xml',), sniff=_sniff_vocapia,
        read=_read_vocapia, write=_write_vocapia, se_class=('VocapiaSplit',), kind='transcript')


# ------------------------------------------------ Oresme Word XML document
# A WordprocessingML document.xml whose table has a row a time: the time
# code in the first cell, the words in the second (none: where the one
# before ends). A subtitle lasts until the next row.

_WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_IS_TIMECODE = re.compile(r'^\d\d:\d\d:\d\d[:;]\d\d$')


def _oresme_rows(root):
    rows = []
    for row in root.iter(f'{_WORD}tr'):
        first = row.find(f'{_WORD}tc/{_WORD}p/{_WORD}r/{_WORD}t')
        if first is None:
            continue
        pieces = []
        for run in row.findall(f'{_WORD}tc/{_WORD}p/{_WORD}r'):
            for child in run:
                if child.tag == f'{_WORD}t':
                    words = _inner(child)
                    if not (len(words) == 11 and len(words.replace(':', '')) == 8):
                        pieces.append(words)
                elif child.tag == f'{_WORD}br':
                    pieces.append('\n')
        rows.append((_inner(first).strip(), ''.join(pieces)))
    return rows


def _sniff_oresme(text, _extension):
    if not _root_is(text, 'document') or '<w:tc>' not in text:
        return False
    rows = _oresme_rows(_parse(text))
    return bool(rows) and all(_IS_TIMECODE.match(time) for time, _words in rows)


def _read_oresme(text, fps):
    rows = [(_from_timecode(time, fps), _text(words)) for time, words in _oresme_rows(_parse(text))]
    out = []
    for index, (start, words) in enumerate(rows):
        end = rows[index + 1][0] if index + 1 < len(rows) else common.rounded(start + 2.5)
        if words:
            out.append({'start': start, 'end': end, 'text': words})
    for segment, following in zip(out, out[1:]):
        if abs(segment['end'] - following['start']) < 0.00001:
            segment['end'] = common.rounded(following['start'] - 0.001)
    return _segments(out)


def _oresme_row(time, lines):
    def paragraph(style, runs):
        return _E('w:p', {'w:rsidR': '00D56C9E', 'w:rsidRDefault': '00D56C9E'},
                  [_E('w:pPr', children=[_E('w:pStyle', {'w:val': style})])] + runs)
    runs = []
    for number, line in enumerate(lines):
        runs.append(_E('w:r', children=([_E('w:br')] if number else []) + [_E('w:t', text=line)]))
    return _E('w:tr', children=[
        _E('w:tc', children=[_E('w:tcPr', children=[_E('w:tcW', {'w:w': '1240', 'w:type': 'dxa'})]),
                             paragraph('TimeCode', [_E('w:r', children=[_E('w:t', text=time)])])]),
        _E('w:tc', children=[_E('w:tcPr', children=[_E('w:tcW', {'w:w': '5560', 'w:type': 'dxa'}),
                                                    _E('w:vAlign', {'w:val': 'bottom'})]),
                             paragraph('PopOn', runs)])])


def _write_oresme(segments, fps):
    rows = []
    for index, segment in enumerate(segments):
        rows.append(_oresme_row(_timecode(segment['start'], fps), _plain(segment).split('\n')))
        # A row with no words where the subtitle ends, unless the next one
        # starts there.
        if index + 1 < len(segments) and abs(_ms(segment['end']) - _ms(segments[index + 1]['start'])) > 100:
            rows.append(_oresme_row(_timecode(segment['end'], fps), ['']))
    return _ORESME_HEAD + _nodes(rows, 3) + _ORESME_TAIL


_layout(id='ORESMEDOCX', name='Oresme Word XML document', extensions=('xml',), sniff=_sniff_oresme,
        read=_read_oresme, write=_write_oresme, se_class=('OresmeDocXDocument',), frames=True)


# ------------------------------------------- Microsoft Office XML workbook
# SpreadsheetML (Excel 2003 XML): a heading row, then a row a subtitle:
# start and end time codes, text, description, comment, good, marked,
# position ("HCenter VBottom"), line shift, actor.

_SPREADSHEET = '{urn:schemas-microsoft-com:office:spreadsheet}'
_WORKBOOK_ALIGN = {('HLeft', 'VTop'): 7, ('HLeft', 'VCenter'): 4, ('HLeft', 'VBottom'): 1,
                   ('HRight', 'VTop'): 9, ('HRight', 'VCenter'): 6, ('HRight', 'VBottom'): 3,
                   ('HCenter', 'VTop'): 8, ('HCenter', 'VCenter'): 5, ('HCenter', 'VBottom'): 2}


def _workbook_rows(root):
    rows = []
    for row in root.iter(f'{_SPREADSHEET}Row'):
        cells = [_inner(cell.find(f'{_SPREADSHEET}Data')) if cell.find(f'{_SPREADSHEET}Data') is not None else None
                 for cell in row.findall(f'{_SPREADSHEET}Cell')]
        if len(cells) >= 9 and cells[0] and cells[0].lstrip()[:1].isdigit():
            rows.append(cells)
    return rows


def _sniff_workbook(text, _extension):
    return (_root_is(text, 'Workbook') and 'urn:schemas-microsoft-com:office:excel' in text
            and bool(_workbook_rows(_parse(text))))


def _read_workbook(text, fps):
    out = []
    for cells in _workbook_rows(_parse(text)):
        ten = len(cells) >= 10
        try:
            start, end = _from_timecode(cells[0], fps), _from_timecode(cells[1] or '', fps)
        except ValueError:
            continue
        keypad = _WORKBOOK_ALIGN.get(tuple((cells[7 if ten else 6] or '').split()), 2)
        segment = {'start': start, 'end': end, 'text': _with_keypad(_text(cells[2]), keypad)}
        actor = (cells[9 if ten else 8] or '').strip()
        if actor:
            segment['speaker'] = actor
        out.append(segment)
    return _segments(out)


def _write_workbook(segments, fps):
    rows = []
    for segment in segments:
        keypad = _keypad(segment)
        position = (('HLeft' if keypad in (7, 4, 1) else 'HRight' if keypad in (9, 6, 3) else 'HCenter') + ' '
                    + ('VTop' if keypad in (7, 8, 9) else 'VCenter' if keypad in (4, 5, 6) else 'VBottom'))
        values = (_timecode(segment['start'], fps), _timecode(segment['end'], fps), _plain(segment), '', '', '0', '0',
                  position, 'None', '')
        rows.append(_E('Row', {'ss:Height': '30'}, [
            _E('Cell', {'ss:StyleID': 's0'}, [_E('Data', {'ss:Type': 'String'}, text=value)]) for value in values]))
    return _WORKBOOK_HEAD + _nodes(rows, 3) + _WORKBOOK_TAIL


_layout(id='MSOFFICEWORKBOOK', name='Microsoft Office XML workbook (SpreadsheetML)', extensions=('xml',),
        sniff=_sniff_workbook, read=_read_workbook, write=_write_workbook, se_class=('MsOfficeWorkbook',),
        frames=True, kind='spreadsheet')


# ------------------------------------------------- Subtitle Editor project
# GNOME Subtitle Editor's project: <SubtitleEditorProject><subtitles>
# <subtitle start="1000" duration="2520" end="3520" text="..."/>.

def _sniff_seproject(text, _extension):
    return _root_is(text, 'SubtitleEditorProject') and bool(_path(_parse(text), 'subtitles', 'subtitle'))


def _read_seproject(text, _fps):
    out = []
    for subtitle in _path(_parse(text), 'subtitles', 'subtitle'):
        try:
            start = int(_attr(subtitle, 'start')) / 1000.0
            duration = int(_attr(subtitle, 'duration')) / 1000.0
        except (TypeError, ValueError):
            continue
        out.append({'start': common.rounded(start), 'end': common.rounded(start + duration),
                    'text': _text(_attr(subtitle, 'text'))})
    return _segments(out)


def _write_seproject(segments, _fps):
    listing = _E('subtitles', {'timing_mode': 'TIME', 'edit_timing_mode': 'TIME', 'framerate': '25'})
    for segment in segments:
        start, end = _ms(segment['start']), _ms(segment['end'])
        listing.add(_E('subtitle', [('duration', end - start), ('effect', ''), ('end', end), ('layer', '0'),
                                    ('margin-l', '0'), ('margin-r', '0'), ('margin-v', '0'), ('name', ''),
                                    ('note', ''), ('path', '0'), ('start', start), ('style', 'Default'),
                                    ('text', markup.plain(_raw(segment))), ('translation', '')]))
    root = _E('SubtitleEditorProject', {'version': '1.0'},
              [_E('player'), _E('waveform'), _E('styles'), listing, _E('subtitles-selection')])
    return _document(root)


_layout(id='SUBTITLEEDITORPROJECT', name='Subtitle Editor project', extensions=('xml',), sniff=_sniff_seproject,
        read=_read_seproject, write=_write_seproject, se_class=('SubtitleEditorProject',), kind='project')


# -------------------------------------------------------- MediaTransData
# A MediaTrans project (.imtpro): a track's <Data1>, <Data2>... each with
# <In> and <Out> time codes and the text in <Fields><Field1><Data>, "|"
# between lines.

def _sniff_mediatrans(text, _extension):
    return _root_is(text, 'MediaTransData') and '<Type>Text</Type>' in text and bool(_read_mediatrans_found(text, 25.0))


def _read_mediatrans_found(text, fps):
    root = _parse(text)
    parents = {child: parent for parent in root.iter() for child in parent}
    out = []
    for field in _descendants(root, 'Field1'):
        fields = parents.get(field)
        if fields is None or _local(fields.tag) != 'Fields' or _inner(_kid(field, 'Type')).strip() != 'Text':
            continue
        data = parents.get(fields)
        try:
            out.append({'start': _from_timecode(_inner(_kid(data, 'In')), fps),
                        'end': _from_timecode(_inner(_kid(data, 'Out')), fps),
                        'text': _text(_inner(_kid(field, 'Data')).replace('|', '\n'))})
        except ValueError:
            continue
    return out


def _read_mediatrans(text, fps):
    return _segments(_read_mediatrans_found(text, fps))


_MEDIATRANS_ROW = '''        <Data{number}>
<In>{start}</In>
<Out>{end}</Out>
<Style></Style>
<StyleEx></StyleEx>
<Comment></Comment>
<Fields Version="2">
    <Field1>
        <Type>Text</Type>
        <Data>{text}</Data>
    </Field1>
</Fields></Data{number}>
'''


def _write_mediatrans(segments, fps):
    rows = ''.join(_MEDIATRANS_ROW.format(number=number, start=_timecode(segment['start'], fps),
                                          end=_timecode(segment['end'], fps),
                                          text=_escape_text(_raw(segment).replace('\n', '|')))
                   for number, segment in enumerate(segments, 1))
    return _MEDIATRANS_HEAD + f'        <Count>{len(segments)}</Count>\n' + rows + _MEDIATRANS_TAIL


_layout(id='MEDIATRANSDATA', name='MediaTrans project', extensions=('imtpro',), sniff=_sniff_mediatrans,
        read=_read_mediatrans, write=_write_mediatrans, se_class=('MediaTransData',), frames=True, kind='project')


# --------------------------------------------------------------- XMP markers
# Adobe's XMP (.xmp sidecar): <x:xmpmeta><rdf:RDF>... a track's
# <xmpDM:markers><rdf:Seq><rdf:li> each with <xmpDM:comment>,
# <xmpDM:startTime> and <xmpDM:duration> as elements, counted at the
# track's xmpDM:frameRate ("f25", "f30000s1001"). (XMP with these as
# attributes of rdf:Description is xml_dialects' 'rdf1'.)

_RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'
_XMP_DM = '{http://ns.adobe.com/xmp/1.0/DynamicMedia/}'


def _xmp_rate(value):
    """(numerator, denominator) of "f25" or "f30000s1001", else None."""
    match = re.fullmatch(r'f(\d+)(?:s(\d+))?', (value or '').strip())
    if not match or int(match.group(1)) <= 0 or (match.group(2) and int(match.group(2)) <= 0):
        return None
    return int(match.group(1)), int(match.group(2) or 1)


def _xmp_markers(root):
    return [item for item in root.iter(f'{_RDF}li')
            if item.find(f'{_XMP_DM}startTime') is not None and item.find(f'{_XMP_DM}duration') is not None
            and item.find(f'{_XMP_DM}comment') is not None]


def _sniff_xmp(text, _extension):
    return _root_is(text, 'xmpmeta') and '<xmpDM:startTime>' in text and bool(_xmp_markers(_parse(text)))


def _read_xmp(text, fps):
    root = _parse(text)
    parents = {child: parent for parent in root.iter() for child in parent}
    out = []
    for item in _xmp_markers(root):
        try:
            start = _number(_inner(item.find(f'{_XMP_DM}startTime')))
            duration = _number(_inner(item.find(f'{_XMP_DM}duration')))
        except ValueError:
            continue
        # The track around the markers says what they count in.
        rate, at = None, parents.get(item)
        while at is not None and rate is None:
            if at.tag == f'{_RDF}li':
                rate = _xmp_rate(_inner(at.find(f'{_XMP_DM}frameRate')) if at.find(f'{_XMP_DM}frameRate') is not None else '')
            at = parents.get(at)
        numerator, denominator = rate or (fps, 1)
        out.append({'start': common.rounded(start * denominator / numerator),
                    'end': common.rounded((start + duration) * denominator / numerator),
                    'text': _text(_inner(item.find(f'{_XMP_DM}comment')))})
    return _segments(out)


def _xmp_rate_text(fps):
    for rate, text in ((23.976, 'f24000s1001'), (29.97, 'f30000s1001'), (59.94, 'f60000s1001')):
        if abs(fps - rate) < 0.01:
            return text
    return f'f{_away(fps)}'


def _write_xmp(segments, fps):
    numerator, denominator = _xmp_rate(_xmp_rate_text(fps))
    per_second = numerator / denominator
    sequence = _E('rdf:Seq')
    for segment in segments:
        start, end = _ms(segment['start']), _ms(segment['end'])
        sequence.add(_E('rdf:li', {'rdf:parseType': 'Resource'}, [
            _E('xmpDM:comment', text=_raw(segment)),
            _E('xmpDM:duration', text=str(_away((end - start) / (1000.0 / per_second)))),
            _E('xmpDM:startTime', text=str(_away(start / (1000.0 / per_second))))]))
    track = _E('rdf:li', {'rdf:parseType': 'Resource'}, [
        _E('xmpDM:frameRate', text=_xmp_rate_text(fps)), _E('xmpDM:markers', children=[sequence]),
        _E('xmpDM:trackName', text='Comment'), _E('xmpDM:trackType', text='Comment')])
    description = _E('rdf:Description', {'xmlns:xmpDM': 'http://ns.adobe.com/xmp/1.0/DynamicMedia/'},
                     [_E('xmpDM:Tracks', children=[_E('rdf:Bag', children=[track])])])
    root = _E('x:xmpmeta', {'xmlns:x': 'adobe:ns:meta/'}, [
        _E('rdf:RDF', {'xmlns:rdf': 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'}, [description])])
    return _document(root)


_layout(id='XMPMARKERS', name='Adobe XMP comment markers', extensions=('xmp', 'xml'), sniff=_sniff_xmp,
        read=_read_xmp, write=_write_xmp, se_class=('Xmp',), frames=True, kind='markers')


# ---------------------------------------------------- Matroska chapters XML
# mkvmerge's chapter file: <Chapters><EditionEntry><ChapterAtom>
# <ChapterTimeStart>00:00:01.000000000</ChapterTimeStart><ChapterDisplay>
# <ChapterString>title</ChapterString>: a chapter lasts until the next
# (the last, four seconds). Subtitld writes chapters itself as marks
# (modules.chapters); this reads a chapter file as subtitles.

def _sniff_mkvchapters(text, _extension):
    return _root_is(text, 'Chapters') and '<ChapterAtom' in text and bool(_read_mkvchapters_found(text))


def _mkv_time(value):
    parts = [part for part in re.split(r'[:.,]', value.strip()) if part]
    if len(parts) < 3:
        raise ValueError(f'not a chapter time: {value!r}')
    millis = int((parts[3][:3]).ljust(3, '0')) if len(parts) > 3 else 0
    return common.rounded(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]) + millis / 1000.0)


def _read_mkvchapters_found(text):
    chapters = []
    for atom in _descendants(_parse(text), 'ChapterAtom'):
        start = _inner(_kid(atom, 'ChapterTimeStart'))
        if not start.strip():
            continue
        try:
            time = _mkv_time(start)
        except ValueError:
            continue
        title = next(iter(_path(atom, 'ChapterDisplay', 'ChapterString')), None)
        chapters.append((time, _inner(title).strip()))
    return sorted(chapters, key=lambda chapter: chapter[0])


def _read_mkvchapters(text, _fps):
    chapters = _read_mkvchapters_found(text)
    return _segments([{'start': start, 'end': chapters[index + 1][0] if index + 1 < len(chapters) else common.rounded(start + 4.0),
                       'text': title} for index, (start, title) in enumerate(chapters)])


_layout(id='MATROSKACHAPTERS', name='Matroska chapters XML', extensions=('xml',), sniff=_sniff_mkvchapters,
        read=_read_mkvchapters, se_class=('MatroskaChaptersXml',), kind='chapters')


# ---------------------------------------------------------------- HTML pages
# Web players' transcripts, read as Subtitle Edit reads them: by the
# attributes on a line, not as XML (HTML is rarely well-formed).

_HTML = ('html', 'htm')


def _html_words(text):
    """An HTML fragment's words: <br> a line break, entities decoded,
    <i> <b> <u> <font> kept, other tags gone."""
    import html
    text = re.sub(r'\s*<\s*br\s*/?\s*>\s*', '\n', text, flags=re.I)
    text = re.sub(r'<(?!/?(?:[ibu]|font)\b)[^>]*>', '', text, flags=re.I)
    return _text(html.unescape(text))


# Kanopy: <a href='#' begin="1.000" end="3.520"><span class='ts'>00:01</span>
# text</a>, a subtitle a line.
_KANOPY = re.compile(r'''<a\b[^>]*\sbegin=["']?([\d.]+)["']?[^>]*\send=["']?([\d.]+)["']?[^>]*>\s*'''
                     r'''<span[^>]*>[^<]*</span>(.*?)(?:</a>|$)''', re.I)


def _sniff_kanopy(text, _extension):
    return ("class='ts'" in text or 'class="ts"' in text) and 'http://www.w3.org/ns/ttml' not in text and bool(
        [line for line in text.split('\n') if _KANOPY.search(line)])


def _read_kanopy(text, _fps):
    out = []
    for line in text.split('\n'):
        match = _KANOPY.search(line)
        if match:
            words = _html_words(match.group(3))
            if words:
                out.append({'start': common.rounded(float(match.group(1))), 'end': common.rounded(float(match.group(2))),
                            'text': words})
    return _segments(out)


def _write_kanopy(segments, _fps):
    rows = []
    for segment in segments:
        hours, minutes, secs, _millis = _hmsm(segment['start'])
        shown = f'{hours:02d}:{minutes:02d}:{secs:02d}' if hours else f'{minutes:02d}:{secs:02d}'
        rows.append(f"""      <a href='#' begin="{_ms(segment['start']) / 1000.0:.3f}" end="{_ms(segment['end']) / 1000.0:.3f}">"""
                    f"""<span class='ts'>{shown}</span> {_raw(segment).replace(chr(10), ' <br />')}</a>""")
    return '<html>\n<body>\n<div>\n' + '\n'.join(rows) + '\n</div>\n</body>\n</html>'


_layout(id='KANOPYHTML', name='Kanopy transcript HTML', extensions=_HTML, sniff=_sniff_kanopy, read=_read_kanopy,
        write=_write_kanopy, se_class=('KanopyHtml',))


# SMIL Timesheets (an HTML5 page timed with data-begin and data-end):
# <p data-begin="0:01.00" data-end="0:03.52">text</p>, minutes, seconds and
# hundredths, with hours before them past the hour.
_SMIL_P = re.compile(r'<p\s([^>]*)>(.*?)</p>', re.I | re.S)


def _smil_time(value):
    parts = [int(part) for part in re.split(r'[.:]', value) if part]
    if len(parts) == 3:
        parts = [0] + parts
    if len(parts) != 4:
        raise ValueError(f'not a time: {value!r}')
    hours, minutes, secs, hundredths = parts
    return common.rounded(hours * 3600 + minutes * 60 + secs + hundredths / 100.0)


def _sniff_smil(text, _extension):
    return ' data-begin=' in text and any('data-begin=' in match.group(1) for match in _SMIL_P.finditer(text))


def _read_smil(text, _fps):
    out = []
    for match in _SMIL_P.finditer(text):
        attributes = match.group(1)
        begin = re.search(r'data-begin=["\']?([\d:.]+)', attributes)
        if not begin:
            continue
        end = re.search(r'data-end=["\']?([\d:.]+)', attributes)
        try:
            segment = {'start': _smil_time(begin.group(1)), 'end': _smil_time(end.group(1)) if end else None,
                       'text': _html_words(match.group(2).replace('\t', ' '))}
        except ValueError:
            continue
        out.append(segment)
    for index, segment in enumerate(out):
        if segment['end'] is None or segment['end'] < 0.05:
            segment['end'] = (common.rounded(out[index + 1]['start'] - 0.001) if index + 1 < len(out)
                              else common.rounded(segment['start'] + _optimal(segment['text'])))
        if segment['end'] - segment['start'] > 8.0:
            segment['end'] = common.rounded(segment['start'] + _optimal(segment['text']))
    return _segments(out)


def _smil_time_text(seconds):
    hours, minutes, secs, millis = _hmsm(seconds)
    if hours:
        return f'{hours:02d}:{minutes:02d}:{secs:02d}.{millis // 10:02d}'
    if minutes > 9:
        return f'{minutes:02d}:{secs:02d}.{millis // 10:02d}'
    return f'{minutes}:{secs:02d}.{millis // 10:02d}'


def _write_smil(segments, _fps):
    title = 'Subtitle'
    out = ['<!DOCTYPE html>\n<html>\n<head>\n\t<meta charset="utf-8">\n\t<title>SMIL Timesheet</title>\n</head>\n<body>\n'
           '\t<div id="media" data-timecontainer="excl" data-timeaction="display">\n'
           '\t\t<video data-syncmaster="true" data-timeaction="none" controls="true" preload="auto">\n'
           f'\t\t\t<source type="video/webm" src="{title}.webm"/>\n'
           f'\t\t\t<source type="video/ogg"  src="{title}.ogv" />\n'
           f'\t\t\t<source type="video/mp4"  src="{title}.mp4" />\n'
           '\t\t\tYour browser does not support the HTML5 &lt;video&gt; tag\n\t\t</video>\n']
    for index, segment in enumerate(segments):
        following = segments[index + 1] if index + 1 < len(segments) else None
        # A subtitle the next one follows at once needs no end: the
        # timesheet shows one paragraph at a time.
        if following is not None and abs(_ms(following['start']) - _ms(segment['end'])) < 100:
            out.append(f'\t\t<p data-begin="{_smil_time_text(segment["start"])}">\n{_raw(segment)}\n</p>\n')
        else:
            out.append(f'\t\t<p data-begin="{_smil_time_text(segment["start"])}" '
                       f'data-end="{_smil_time_text(segment["end"])}">\n{_raw(segment)}\n</p>\n')
    out.append('\t</div>\n</body>\n</html>')
    return out[0] + '\n' + ''.join(out[1:])


_layout(id='SMILTIMESHEET', name='SMIL Timesheet HTML', extensions=_HTML, sniff=_sniff_smil, read=_read_smil,
        write=_write_smil, se_class=('SmilTimesheetData',))


# A transcript panel's caption links: <a class="caption" starttime="1000"
# duration="2520">text<br />line</a>, milliseconds (Subtitle Edit's
# Unknown 9).
_CAPTION_LINK = re.compile(r'''<a\b[^>]*class=["']caption["'][^>]*>''', re.I)


def _caption_link_number(tag, name):
    match = re.search(rf'\b{name}=["\']?([\d.,]+)', tag)
    return int(match.group(1).replace(',', '').split('.')[0]) if match else None


def _sniff_caption_links(text, _extension):
    return 'class="caption"' in text and any(
        _caption_link_number(match.group(0), 'starttime') is not None for match in _CAPTION_LINK.finditer(text))


def _read_caption_links(text, _fps):
    out = []
    for line in text.split('\n'):
        match = _CAPTION_LINK.search(line)
        if not match:
            continue
        start, duration = _caption_link_number(match.group(0), 'starttime'), _caption_link_number(match.group(0), 'duration')
        words = line[match.end():]
        words = words[:words.find('</', 1)] if words.find('</', 1) > 0 else words
        words = _text(re.sub(r'<br\s*/?>', '\n', words, flags=re.I))
        if words and start is not None and duration is not None:
            out.append({'start': start / 1000.0, 'end': (start + duration) / 1000.0, 'text': words})
    return _segments(out)


def _write_caption_links(segments, _fps):
    rows = [f'      <a class="caption" starttime="{_ms(segment["start"])}" '
            f'duration="{_ms(segment["end"]) - _ms(segment["start"])}">{_plain(segment, "<br />")}</a>'
            for segment in segments]
    return ('<div id="transcript">\n  <div name="transcriptText" id="transcriptText">\n    <div id="transcriptPanel">\n'
            + ''.join(row + '\n' for row in rows) + '    </div>\n  </div>\n</div>')


_layout(id='CAPTIONLINKSHTML', name='Transcript panel caption links HTML', extensions=_HTML,
        sniff=_sniff_caption_links, read=_read_caption_links, write=_write_caption_links,
        se_class=('UnknownSubtitle9',))


# A chain of waits, "[WAIT&nbsp;2.52sec]<br>": the text before a wait is
# shown for it; an empty one (after "<br>") is a pause. Times add up from
# zero (Subtitle Edit's Unknown 105).
_WAIT = re.compile(r'^\[WAIT&nbsp;([\d.]*)\s*sec\]', re.I)


def _sniff_waits(text, _extension):
    return '[WAIT&nbsp;' in text and any(_WAIT.match(line.strip()) for line in text.split('\n'))


def _read_waits(text, _fps):
    out, words, clock = [], [], 0.0
    for line in text.split('\n'):
        line = line.strip()
        match = _WAIT.match(line)
        if match:
            try:
                wait = float(match.group(1))
            except ValueError:
                wait = 0.0
            said = _text('\n'.join(words).replace('<br>', '\n'))
            if said:
                out.append({'start': common.rounded(clock), 'end': common.rounded(clock + wait), 'text': said})
            clock += wait
            words = []
        else:
            words.append(line)
    said = _text('\n'.join(words).replace('<br>', '\n'))
    if said:
        out.append({'start': common.rounded(clock), 'end': common.rounded(clock + 3.0), 'text': said})
    return _segments(out)


def _wait(milliseconds):
    return f'[WAIT&nbsp;{_net_number(milliseconds / 1000.0)}sec]<br>'


def _write_waits(segments, _fps):
    out = []
    if segments and _ms(segments[0]['start']) > 100:
        out += ['<br>', _wait(_ms(segments[0]['start']))]
    for index, segment in enumerate(segments):
        start, end = _ms(segment['start']), _ms(segment['end'])
        out += [_raw(segment), _wait(end - start)]
        if index + 1 < len(segments) and _ms(segments[index + 1]['start']) - end > 100:
            out += ['<br>', _wait(_ms(segments[index + 1]['start']) - end)]
    return '\n'.join(out) + '\n\n'


_layout(id='WAITCHAINHTML', name='Chain of waits HTML ([WAIT&nbsp;n sec])', extensions=_HTML, sniff=_sniff_waits,
        read=_read_waits, write=_write_waits, se_class=('UnknownSubtitle105',))


# A definition list whose spans say when they are spoken, <dl><dd><span
# data-time="1000">words</span>: milliseconds, each until the next.

def _sniff_dldd(text, _extension):
    return _root_is(text, 'dl') and ' data-time' in text and bool(_path(_parse(text), 'dd', 'span'))


def _read_dldd(text, _fps):
    out = []
    for span in _path(_parse(text), 'dd', 'span'):
        try:
            start = _number(_attr(span, 'data-time')) / 1000.0
        except (TypeError, ValueError):
            continue
        words = _text(_inner(span))
        out.append({'start': common.rounded(start), 'end': common.rounded(start + _optimal(words)), 'text': words})
    return _segments(_until_next(out, 0.001))


_layout(id='DLDDHTML', name='Definition list with spoken times HTML (dl/dd data-time)', extensions=_HTML,
        sniff=_sniff_dldd, read=_read_dldd, se_class=('DlDd',))


# ---------------------------------------------- the XML Subtitle Edit names
# "Unknown": one file each from some program, named here for their roots.

# <subtitle><config .../><entry timeIn="00:00:01,000" timeOut="..." id="1">
# with the text as "<![CDATA[...]]" written escaped (Unknown 13).

def _sniff_entries(text, _extension):
    return _root_is(text, 'subtitle') and 'timeIn=' in text and any(
        _attr(entry, 'timeIn') is not None for entry in _kids(_parse(text), 'entry'))


def _read_entries(text, _fps):
    out = []
    for entry in _kids(_parse(text), 'entry'):
        words = _inner(entry)
        for opening in ('<![CDATA[', '![CDATA['):
            if words.startswith(opening):
                words = words[len(opening):]
        if words.endswith(']]'):
            words = words[:-2]
        try:
            out.append({'start': _clock_parts(_attr(entry, 'timeIn') or ''), 'end': _clock_parts(_attr(entry, 'timeOut') or ''),
                        'text': _text(words)})
        except ValueError:
            continue
    return _segments(out)


def _write_entries(segments, _fps):
    root = _E('subtitle', children=[_E('config', {'bgAlpha': '0.5', 'bgColor': '0x000000', 'defaultColor': '0xCCffff',
                                                  'fontSize': '16'})])
    for number, segment in enumerate(segments, 1):
        root.add(_E('entry', {'timeOut': common.clock(segment['end']), 'timeIn': common.clock(segment['start']),
                              'id': str(number)}, text=f'<![CDATA[{_raw(segment)}]]'))
    return _document(root)


_layout(id='ENTRYXML', name='Entries with timeIn and timeOut XML', extensions=('xml',), sniff=_sniff_entries,
        read=_read_entries, write=_write_entries, se_class=('UnknownSubtitle13',))


# <Subtitle><Phrase TimeStart="1000" TimeEnd="3520"><Text>line\nline</Text>
# (milliseconds; "\n" as two characters between lines; Unknown 14).

def _sniff_phrases(text, _extension):
    return _root_is(text, 'Subtitle') and 'TimeStart=' in text and any(
        _attr(phrase, 'TimeStart') is not None for phrase in _kids(_parse(text), 'Phrase'))


def _read_phrases(text, _fps):
    out = []
    for phrase in _kids(_parse(text), 'Phrase'):
        try:
            out.append({'start': int(_attr(phrase, 'TimeStart')) / 1000.0, 'end': int(_attr(phrase, 'TimeEnd')) / 1000.0,
                        'text': _text(_inner(_kid(phrase, 'Text')).replace('\\n', '\n'))})
        except (TypeError, ValueError):
            continue
    return _segments(out)


def _write_phrases(segments, _fps):
    root = _E('Subtitle', {'xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
                           'xmlns:xsd': 'http://www.w3.org/2001/XMLSchema'})
    for segment in segments:
        root.add(_E('Phrase', {'TimeStart': str(_ms(segment['start'])), 'TimeEnd': str(_ms(segment['end']))},
                    [_E('Text', text=markup.plain(_raw(segment)).replace('\n', '\\n'))]))
    return _document(root)


_layout(id='PHRASEXML', name='Phrases with TimeStart and TimeEnd XML', extensions=('xml',), sniff=_sniff_phrases,
        read=_read_phrases, write=_write_phrases, se_class=('UnknownSubtitle14',))


# <page><video><cuepoint><name>text</name><startTime>00:00:01:00</startTime>
# <endTime>: the last field hundredths, the text on one line (Unknown 15).

def _sniff_page_cues(text, _extension):
    return _root_is(text, 'page') and bool(_path(_parse(text), 'video', 'cuepoint'))


def _hundredths_time(value):
    parts = [int(part) for part in re.split(r'[;:]', value.strip()) if part != '']
    if len(parts) != 4:
        raise ValueError(f'not a time: {value!r}')
    return common.rounded(parts[0] * 3600 + parts[1] * 60 + parts[2] + parts[3] / 100.0)


def _read_page_cues(text, _fps):
    out = []
    for cue in _path(_parse(text), 'video', 'cuepoint'):
        try:
            out.append({'start': _hundredths_time(_inner(_kid(cue, 'startTime'))),
                        'end': _hundredths_time(_inner(_kid(cue, 'endTime'))), 'text': _text(_inner(_kid(cue, 'name')))})
        except ValueError:
            continue
    return _segments(out)


def _hundredths_text(seconds):
    hours, minutes, secs, millis = _hmsm(int(round(_ms(seconds) / 10.0)) * 10 / 1000.0)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}:{millis // 10:02d}'


def _write_page_cues(segments, _fps):
    video = _E('video')
    for segment in segments:
        video.add(_E('cuepoint', children=[_E('name', text=re.sub('  ', ' ', _plain(segment, ' '))),
                                           _E('startTime', text=_hundredths_text(segment['start'])),
                                           _E('endTime', text=_hundredths_text(segment['end']))]))
    return _document(_E('page', children=[video]))


_layout(id='PAGECUEPOINTSXML', name='Page video cue points XML', extensions=('xml',), sniff=_sniff_page_cues,
        read=_read_page_cues, write=_write_page_cues, se_class=('UnknownSubtitle15',))


# <Subtitle version="1.0" timeline="ee_disc1" ...><Clip start="1.0"
# end="3.5" text="..."/>: seconds to a tenth (Unknown 19).

def _sniff_clips(text, _extension):
    return _root_is(text, 'Subtitle') and '<Clip ' in text and any(
        _attr(clip, 'start') is not None and _attr(clip, 'text') is not None for clip in _kids(_parse(text), 'Clip'))


def _read_clips(text, _fps):
    out = []
    for clip in _kids(_parse(text), 'Clip'):
        try:
            out.append({'start': common.rounded(_number(_attr(clip, 'start'))), 'end': common.rounded(_number(_attr(clip, 'end'))),
                        'text': _text(_attr(clip, 'text'))})
        except (TypeError, ValueError):
            continue
    return _segments(out)


def _write_clips(segments, _fps):
    root = _E('Subtitle', {'version': '1.0', 'timeline': 'ee_disc1', 'name': 'Subtitle 1:', 'language': 'English',
                           'type': 'text'})
    for segment in segments:
        root.add(_E('Clip', {'start': _seconds_text(segment['start'], 1, 1), 'end': _seconds_text(segment['end'], 1, 1),
                             'text': markup.plain(_raw(segment))}))
    return _document(root)


_layout(id='CLIPXML', name='Clips with start, end and text XML', extensions=('xml',), sniff=_sniff_clips,
        read=_read_clips, write=_write_clips, se_class=('UnknownSubtitle19',))


# <titles><title id="1"><time start="00:00:01,00" end="00:00:03,520"/>
# <text1>line</text1><text2>: the last field whole milliseconds, written
# with two digits at least (Unknown 28).

def _sniff_titles(text, _extension):
    return _root_is(text, 'titles') and '<text1>' in text and any(
        _kid(title, 'time') is not None for title in _kids(_parse(text), 'title'))


def _read_titles(text, _fps):
    out = []
    for title in _kids(_parse(text), 'title'):
        time = _kid(title, 'time')
        lines = [_inner(_kid(title, f'text{number}')) for number in range(1, 10) if _kid(title, f'text{number}') is not None]
        try:
            out.append({'start': _clock_parts(_attr(time, 'start') or ''), 'end': _clock_parts(_attr(time, 'end') or ''),
                        'text': _text('\n'.join(lines))})
        except ValueError:
            continue
    return _segments(out)


def _write_titles(segments, _fps):
    root = _E('titles')
    for number, segment in enumerate(segments, 1):
        def time(seconds):
            hours, minutes, secs, millis = _hmsm(seconds)
            return f'{hours:02d}:{minutes:02d}:{secs:02d},{millis:02d}'
        title = root.add(_E('title', {'id': str(number)}, [_E('time', {'start': time(segment['start']), 'end': time(segment['end'])})]))
        for line_number, line in enumerate(_raw(segment).split('\n'), 1):
            title.add(_E(f'text{line_number}', text=line))
    return _document(root)


_layout(id='TITLESXML', name='Titles with numbered text lines XML', extensions=('xml',), sniff=_sniff_titles,
        read=_read_titles, write=_write_titles, se_class=('UnknownSubtitle28',))


# <parfums><subtitle start="0:01" end="0:03">line<br/>line</subtitle>:
# minutes and whole seconds (Unknown 43).

def _sniff_parfums(text, _extension):
    return _root_is(text, 'parfums') and bool(_kids(_parse(text), 'subtitle'))


def _whole_seconds(value):
    parts = [int(part) for part in value.split(':')]
    while len(parts) < 3:
        parts.insert(0, 0)
    return float(parts[0] * 3600 + parts[1] * 60 + parts[2])


def _read_parfums(text, _fps):
    out = []

    def words_of(node):
        pieces = [node.text or '']
        for child in node:
            pieces.append('\n' if _local(child.tag) == 'br' else words_of(child))
            pieces.append(child.tail or '')
        return ''.join(pieces)

    for subtitle in _kids(_parse(text), 'subtitle'):
        try:
            out.append({'start': _whole_seconds(_attr(subtitle, 'start')), 'end': _whole_seconds(_attr(subtitle, 'end')),
                        'text': _text(re.sub(' {2,}', ' ', words_of(subtitle)))})
        except (TypeError, ValueError):
            continue
    return _segments(out)


def _write_parfums(segments, _fps):
    def time(seconds):
        whole = int(_ms(seconds) / 1000)
        return f'{whole // 60}:{whole % 60:02d}'
    root = _E('parfums')
    for segment in segments:
        children = []
        for number, line in enumerate(_raw(segment).split('\n')):
            if number:
                children.append(_E('br'))
            children.append(line)
        root.add(_E('subtitle', {'end': time(segment['end']), 'start': time(segment['start'])}, children))
    return _document(root)


_layout(id='PARFUMSXML', name='Parfums subtitles XML (whole seconds)', extensions=('xml',), sniff=_sniff_parfums,
        read=_read_parfums, write=_write_parfums, se_class=('UnknownSubtitle43',))


# <Data autoStart="true"><Cue value="1000" lineBreakBefore="true">text</Cue>:
# when each starts, in milliseconds (Unknown 67).

def _sniff_cue_values(text, _extension):
    return _root_is(text, 'Data') and '<Cue' in text and any(
        _attr(cue, 'value') is not None for cue in _kids(_parse(text), 'Cue'))


def _read_cue_values(text, _fps):
    out = []
    for cue in _kids(_parse(text), 'Cue'):
        try:
            start = _number(_attr(cue, 'value')) / 1000.0
        except (TypeError, ValueError):
            continue
        words = _text(_inner(cue))
        out.append({'start': common.rounded(start), 'end': common.rounded(start + _optimal(words)), 'text': words})
    return _segments(_until_next(out))


def _write_cue_values(segments, _fps):
    root = _E('Data', {'autoStart': 'true', 'contentPath': ''})
    for segment in segments:
        root.add(_E('Cue', {'value': str(_ms(segment['start'])), 'lineBreakBefore': 'true'}, text=_raw(segment)))
    return _document(root)


_layout(id='CUEVALUESXML', name='Cue start values XML', extensions=('xml',), sniff=_sniff_cue_values,
        read=_read_cue_values, write=_write_cue_values, se_class=('UnknownSubtitle67',))


# <timedtext><text t="1000" d="2520">text</text>: start and duration in
# milliseconds (Unknown 76). YouTube's srv3 <timedtext> has <p> instead.

def _sniff_timedtext(text, _extension):
    return _root_is(text, 'timedtext') and any(
        _attr(node, 't') is not None and _attr(node, 'd') is not None for node in _kids(_parse(text), 'text'))


def _read_timedtext(text, _fps):
    out = []
    for node in _kids(_parse(text), 'text'):
        try:
            start, duration = _number(_attr(node, 't')) / 1000.0, _number(_attr(node, 'd')) / 1000.0
        except (TypeError, ValueError):
            continue
        out.append({'start': common.rounded(start), 'end': common.rounded(start + duration),
                    'text': _text(re.sub(' {2,}', ' ', _inner(node)))})
    return _segments(out)


def _write_timedtext(segments, _fps):
    root = _E('timedtext')
    for segment in segments:
        root.add(_E('text', {'d': str(_ms(segment['end']) - _ms(segment['start'])), 't': str(_ms(segment['start']))},
                    text=_raw(segment)))
    return _document(root)


_layout(id='TIMEDTEXTMS', name='Timed text with t and d in milliseconds XML', extensions=('xml',),
        sniff=_sniff_timedtext, read=_read_timedtext, write=_write_timedtext, se_class=('UnknownSubtitle76',))


# Jetsen's CCTV subtitle sequence: <Document><FileInfo> (FileID "CCTV
# Subtitle Sequence File"), <TextSection><TextScreen> with <TimeCodeIn>,
# <TimeCodeOut> and two <TextBlock><String> (Unknown 78).

def _sniff_cctv(text, _extension):
    return _root_is(text, 'Document') and '<TextSection>' in text and bool(_path(_parse(text), 'TextSection', 'TextScreen'))


def _read_cctv(text, fps):
    out = []
    for screen in _path(_parse(text), 'TextSection', 'TextScreen'):
        try:
            out.append({'start': _from_timecode(_inner(_kid(screen, 'TimeCodeIn')), fps),
                        'end': _from_timecode(_inner(_kid(screen, 'TimeCodeOut')), fps),
                        'text': _text('\n'.join(_inner(block) for block in _kids(screen, 'TextBlock')))})
        except ValueError:
            continue
    return _segments(out)


_CCTV_SCREEN = '''    <TextScreen>
      <TimeCodeIn>{start}</TimeCodeIn>
      <TimeCodeOut>{end}</TimeCodeOut>
      <TextBlock>
        <String>{text}</String>
      </TextBlock>
      <TextBlock>
        <String></String>
      </TextBlock>
      <ActionIn>
        <TCIn>0</TCIn>
        <TCOut>0</TCOut>
        <Type>0</Type>
      </ActionIn>
      <ActionStay>
        <TCIn>0</TCIn>
        <TCOut>29</TCOut>
        <Type>0</Type>
      </ActionStay>
      <ActionOut>
        <TCIn>29</TCIn>
        <TCOut>30</TCOut>
        <Type>0</Type>
      </ActionOut></TextScreen>
'''


def _write_cctv(segments, fps):
    import datetime
    first = _timecode(segments[0]['start'], fps) if segments else '00:00:00:00'
    last = _timecode(segments[-1]['start'], fps) if segments else '00:00:00:00'
    head = (_CCTV_HEAD.replace('[DATE]', datetime.date.today().isoformat())
            .replace('[FIRST]', first).replace('[LAST]', last))
    screens = ''.join(_CCTV_SCREEN.format(start=_timecode(segment['start'], fps), end=_timecode(segment['end'], fps),
                                          text=_escape_text(_raw(segment))) for segment in segments)
    return head + screens + _CCTV_TAIL


_layout(id='CCTVSEQUENCE', name='CCTV subtitle sequence XML (Jetsen)', extensions=('xml',), sniff=_sniff_cctv,
        read=_read_cctv, write=_write_cctv, se_class=('UnknownSubtitle78',), frames=True)


# <captions><caption time_in="1" time_out="3.52"><![CDATA[text]]></caption>:
# seconds (Unknown 91).

def _sniff_captions(text, _extension):
    return _root_is(text, 'captions') and any(
        _attr(caption, 'time_in') is not None for caption in _kids(_parse(text), 'caption'))


def _read_captions(text, _fps):
    out = []
    for caption in _kids(_parse(text), 'caption'):
        try:
            out.append({'start': common.rounded(_number(_attr(caption, 'time_in'))),
                        'end': common.rounded(_number(_attr(caption, 'time_out'))), 'text': _text(_inner(caption))})
        except (TypeError, ValueError):
            continue
    return _segments(out)


def _write_captions(segments, _fps):
    root = _E('captions')
    for segment in segments:
        root.add(_E('caption', {'time_in': _net_number(_ms(segment['start']) / 1000.0),
                                'time_out': _net_number(_ms(segment['end']) / 1000.0)},
                    [_CData(markup.plain(_raw(segment)))]))
    return _document(root)


_layout(id='CAPTIONSTIMEINXML', name='Captions with time_in and time_out XML', extensions=('xml',),
        sniff=_sniff_captions, read=_read_captions, write=_write_captions, se_class=('UnknownSubtitle91',))


# <xml><dia><sub><![CDATA[text]]></sub><st>1000</st><et>3520</et></dia>:
# milliseconds (Unknown 92).

def _sniff_dia(text, _extension):
    return _root_is(text, 'xml') and '</dia>' in text and bool(
        [dia for dia in _kids(_parse(text), 'dia') if _kid(dia, 'sub') is not None and _kid(dia, 'st') is not None])


def _read_dia(text, _fps):
    out = []
    for dia in _kids(_parse(text), 'dia'):
        try:
            out.append({'start': int(_inner(_kid(dia, 'st')).strip()) / 1000.0,
                        'end': int(_inner(_kid(dia, 'et')).strip()) / 1000.0, 'text': _text(_inner(_kid(dia, 'sub')))})
        except ValueError:
            continue
    return _segments(out)


def _write_dia(segments, _fps):
    root = _E('xml')
    for segment in segments:
        root.add(_E('dia', children=[_E('sub', children=[_CData(markup.plain(_raw(segment)))]),
                                     _E('st', text=str(_ms(segment['start']))), _E('et', text=str(_ms(segment['end'])))]))
    return _document(root)


_layout(id='DIAXML', name='Dialogue lines with st and et XML', extensions=('xml',), sniff=_sniff_dia, read=_read_dia,
        write=_write_dia, se_class=('UnknownSubtitle92',))
