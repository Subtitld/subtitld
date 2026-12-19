"""A preset drawn: what its rules look like, at a glance.

Three parts, from the preset's rules alone (nothing is uploaded or
rendered elsewhere, so subtitld.cc can draw the same from the same JSON):

  - a 16:9 picture with the longest lines the preset allows, in its
    language's script: 42 Latin letters are wide, 16 Chinese ones are not;
  - a strip of time around a shot change: two subtitles the shortest gap
    apart, the windows a subtitle is moved onto the cut from shaded;
  - its limits in figures: reading speed, durations, gap.
"""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from subtitld.interface import theme
from subtitld.interface.translation import _

# A sentence of each script, repeated to the length of a line.
_SAMPLES = {
    'ja': 'あなたが来るのを待っていました', 'zh': '我们明天早上在火车站见面吧', 'ko': '내일 아침에 기차역에서 만나요',
    'ar': 'سنلتقي غدا صباحا في محطة القطار', 'hi': 'हम कल सुबह स्टेशन पर मिलेंगे', 'ru': 'Встретимся завтра утром на вокзале',
    'uk': 'Зустрінемося завтра вранці на вокзалі', 'pt': 'A gente se vê amanhã cedo na estação',
    'es': 'Nos vemos mañana temprano en la estación', 'fr': 'On se retrouve demain matin à la gare',
    'de': 'Wir treffen uns morgen früh am Bahnhof', 'it': 'Ci vediamo domani mattina alla stazione',
}
_DEFAULT_SAMPLE = 'We will meet tomorrow morning at the station'


def sample_line(language, length, half_width=False):
    """A line of `language` as long as `length` counts."""
    base = str(language or '').lower().split('-')[0].split('_')[0]
    text = _SAMPLES.get(base, _DEFAULT_SAMPLE)
    from subtitld.modules.quality_check import textfit
    source = ' '.join([text] * 20)
    out = ''
    for character in source:
        if textfit.length(out + character, half_width) > length:
            break
        out += character
    return out.rstrip()


def _seconds(value, fps=24.0):
    if not value:
        return 0.0
    if 'frames' in value:
        return value['frames'] / fps
    return float(value.get('seconds') or 0)


def _figure(value):
    return f'{value:g}' if isinstance(value, float) else str(value)


class PresetCard(QWidget):
    """Draws the rules of a preset (with its variants applied)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rules = {}
        self.language = 'en'
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_rules(self, rules, language):
        self.rules, self.language = rules or {}, language
        self.update()

    def sizeHint(self):
        return self.minimumSizeHint().expandedTo(self.minimumSize())

    # -- drawing ----------------------------------------------------------- #
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width = self.width()
        frame_width = min(width * 0.62, 260)
        frame = QRectF(0, 0, frame_width, frame_width * 9 / 16)
        self._picture(painter, frame)
        self._figures(painter, QRectF(frame.right() + 12, 0, width - frame.right() - 12, frame.height()))
        self._strip(painter, QRectF(0, frame.bottom() + 14, width, self.height() - frame.bottom() - 16))
        painter.end()

    def _picture(self, painter, frame):
        # A picture is dark in either theme: the subtitles are white on it.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#ff1c242c'))
        painter.drawRoundedRect(frame, 3, 3)
        length_rule = self.rules.get('line_length') or {}
        lines = int((self.rules.get('lines') or {}).get('maximum') or 2)
        characters = int(length_rule.get('characters') or 0)
        width_percent = float(length_rule.get('width_percent') or 0)
        half = bool(length_rule.get('half_width'))
        if not characters and not width_percent:
            characters = 0
        font = QFont()
        # Larger than a subtitle on such a small picture would be, to be read.
        font.setPixelSize(max(8, int(frame.height() * 0.07)))
        metrics = QFontMetricsF(font)
        if characters:
            text = sample_line(self.language, characters, half)
        else:
            text = sample_line(self.language, 200, half)
            limit = frame.width() * (width_percent or 68) / 100
            while text and metrics.horizontalAdvance(text) > limit:
                text = text[:-1]
        # Where the lines may reach, when the preset counts width.
        if width_percent:
            band = frame.width() * width_percent / 100
            painter.setPen(QPen(theme.color(QColor('#5592b4d4')), 1, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(frame.center().x() - band / 2, frame.top() + 4, band, frame.height() - 8))
        shown = max(1, min(lines, 3))
        line_height = metrics.height() * 1.1
        painter.setFont(font)
        for index in range(shown):
            y = frame.bottom() - 6 - (shown - index) * line_height
            rect = QRectF(frame.left(), y, frame.width(), line_height)
            painter.setPen(QColor('#ffffffff'))
            painter.drawText(rect, Qt.AlignHCenter | Qt.AlignVCenter, text)
        painter.setPen(QColor('#99ffffff'))
        small = QFont()
        small.setPixelSize(10)
        painter.setFont(small)
        label = (_('quality_check.card.characters').format(value=characters) if characters
                 else _('quality_check.card.width').format(value=_figure(width_percent)) if width_percent
                 else _('quality_check.card.no_line_limit'))
        painter.drawText(QRectF(frame.left() + 6, frame.top() + 4, frame.width() - 12, 14), Qt.AlignLeft, label)

    def _figures(self, painter, area):
        lines = []
        speed = self.rules.get('reading_speed') or {}
        if speed.get('cps'):
            lines.append(_('quality_check.card.cps').format(value=_figure(speed['cps'])))
        if speed.get('wpm'):
            lines.append(_('quality_check.card.wpm').format(value=_figure(speed['wpm'])))
        duration = self.rules.get('duration') or {}
        if duration:
            lines.append(_('quality_check.card.duration').format(
                minimum=_time_text(duration.get('minimum')), maximum=_time_text(duration.get('maximum'))))
        gap = self.rules.get('gap') or {}
        if gap:
            lines.append(_('quality_check.card.gap').format(value=_time_text(gap.get('minimum'))))
        if 'lines' in self.rules:
            lines.append(_('quality_check.card.lines').format(value=self.rules['lines'].get('maximum')))
        font = QFont()
        painter.setPen(theme.color(QColor('#ffcfd8e0')))
        # Wrapped: a figure is longer in some languages than the room beside
        # the picture; and smaller where, wrapped, they would not all fit
        # beside it (Indonesian's last one was cut off).
        for size in (11, 10, 9):
            font.setPixelSize(size)
            painter.setFont(font)
            needed = sum(painter.boundingRect(QRectF(0, 0, area.width(), 1000), Qt.AlignLeft | Qt.TextWordWrap,
                                              text).height() + 3 for text in lines)
            if needed <= area.height() + 3:
                break
        y = area.top()
        for text in lines:
            room = QRectF(area.left(), y, area.width(), area.bottom() - y)
            if room.height() < 12:
                break
            used = painter.boundingRect(room, Qt.AlignLeft | Qt.TextWordWrap, text)
            painter.drawText(room, Qt.AlignLeft | Qt.TextWordWrap, text)
            y += used.height() + 3

    def _strip(self, painter, area):
        """Two subtitles around a cut at the middle: the first ends the
        shot-change gap before it, the second starts on it; the windows
        are shaded."""
        if area.height() < 20:
            return
        span = 3.0      # seconds shown
        middle = area.center().x()

        def x_of(seconds):
            return middle + seconds / span * area.width()

        bar = QRectF(area.left(), area.top() + 10, area.width(), area.height() - 22)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color(QColor('#ff1c242c')))
        painter.drawRoundedRect(bar, 3, 3)
        shots = self.rules.get('shot_changes')
        gap = _seconds((self.rules.get('gap') or {}).get('minimum'))
        end_gap = _seconds((shots or {}).get('end_gap')) if shots is not None else gap
        if shots is not None:
            painter.setBrush(theme.color(QColor('#40f0b429')))
            before = max(_seconds(shots.get('end_before')), _seconds(shots.get('start_before')))
            after = max(_seconds(shots.get('start_after')), _seconds(shots.get('end_after')))
            if before or after:
                painter.drawRect(QRectF(x_of(-before), bar.top(), x_of(after) - x_of(-before), bar.height()))
        box = theme.color(QColor('#ff627f97'))
        painter.setBrush(box)
        painter.drawRoundedRect(QRectF(x_of(-1.3), bar.top() + 5, x_of(-max(end_gap, gap)) - x_of(-1.3), bar.height() - 10), 3, 3)
        painter.drawRoundedRect(QRectF(x_of(0), bar.top() + 5, x_of(1.3) - x_of(0), bar.height() - 10), 3, 3)
        painter.setPen(QPen(theme.color(QColor('#fff0b429')), 2))
        painter.drawLine(x_of(0), area.top() + 4, x_of(0), bar.bottom() + 2)
        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(theme.color(QColor('#ffcfd8e0')))
        label = _('quality_check.card.shot_change') if shots is not None else _('quality_check.card.no_shot_rules')
        painter.drawText(QRectF(area.left(), bar.bottom() + 1, area.width(), 12), Qt.AlignHCenter, label)


def _time_text(value):
    if not value:
        return '–'
    if 'frames' in value:
        return _('quality_check.card.frames').format(value=value['frames'])
    return _('quality_check.card.seconds').format(value=_figure(round(float(value.get('seconds') or 0), 2)))
