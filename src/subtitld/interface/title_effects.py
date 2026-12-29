"""What the Design side of the title editor (interface/title_design.py) says of
a layer beyond its place and its box: the gradient it is filled with, its
filters, its mask, the way it moves along and, of a drawing, its line and its
points. The rows of the properties for them, and the bar a gradient's colours
are held on.
"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QColorDialog, QHBoxLayout, QMenu, QPushButton, QToolButton, QWidget

from subtitld.interface import theme
from subtitld.interface.subtitle_style_panel import paint_color
from subtitld.interface.translation import _
from subtitld.modules import theme_design, theme_drawing, theme_effects, theme_motion, theme_path
from subtitld.modules.theme_effects import FADES, LINEAR, RADIAL

MOST_STOPS = 8
# What a filter just added is.
BEGIN = {'blur': 8, 'brightness': 1.3, 'contrast': 1.3, 'saturate': 1.6, 'hue-rotate': 90, 'grayscale': 1, 'sepia': 1, 'invert': 1,
         'drop-shadow': ((0.0, 0.0, 18.0), '#ffe5a823')}
SHAPES = (theme_effects.ELLIPSE, theme_effects.ROUNDED, theme_effects.DIAMOND, theme_effects.STAR)


class GradientBar(QWidget):
    """A gradient's colours along it: drag one, click between them for one
    more, drag one away or press Delete to take it out, double-click one for
    another colour."""

    changed = Signal(object, bool)      # the stops, and whether the mouse was let go
    chosen = Signal(int)
    opened = Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName('title_design_gradient')
        self.setAccessibleName(_('title_effects.colors'))
        self.setToolTip(_('title_effects.colors_tip'))
        self.setFixedHeight(38)
        self.setMinimumWidth(120)
        self.setFocusPolicy(Qt.StrongFocus)
        self.gradient = theme_effects.Gradient(stops=(('#ffffff', 0.0), ('#000000', 1.0)))
        self.shown = self.gradient      # with colours that can be painted, where the file has settings
        self.index = 0
        self.held = None

    def set_gradient(self, gradient, shown):
        self.gradient, self.shown = gradient, shown
        self.index = max(0, min(self.index, len(gradient.stops) - 1))
        self.update()

    def _spot(self, share):
        return 8 + share * (self.width() - 16)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(8, 2, self.width() - 16, 18)
        painter.setClipRect(bar)
        for i in range(int(bar.width() / 6) + 1):       # what is seen through shows
            for k in range(3):
                painter.fillRect(QRectF(bar.x() + i * 6, bar.y() + k * 6, 6, 6), QColor('#8a8f96' if (i + k) % 2 else '#6b7078'))
        fill = QLinearGradient(bar.topLeft(), bar.topRight())
        for color, at in self.shown.stops:
            fill.setColorAt(at, QColor(theme_design.hex_color(color) or '#808080'))
        painter.fillRect(bar, fill)
        painter.setClipping(False)
        for i, (color, at) in enumerate(self.shown.stops):
            x = self._spot(at)
            mine = i == self.index
            painter.setPen(QPen(theme.color('#4aa3ff') if mine else theme.ink('#9fb3c4'), 2 if mine else 1.2))
            painter.setBrush(QColor(theme_design.hex_color(color) or '#808080'))
            painter.drawPolygon([QPointF(x, 19), QPointF(x + 6, 26), QPointF(x + 6, 35), QPointF(x - 6, 35), QPointF(x - 6, 26)])

    def _at(self, position):
        """The stop under the mouse, -1: none; the one chosen before others."""
        near = [(abs(self._spot(at) - position.x()), i != self.index, i) for i, (_color, at) in enumerate(self.gradient.stops)]
        near = [one for one in near if one[0] <= 8]
        return min(near)[2] if near else -1

    def choose(self, index):
        self.index = index
        self.chosen.emit(index)
        self.update()

    def _put(self, stops, done):
        one = stops[self.index] if 0 <= self.index < len(stops) else None
        self.gradient = theme_effects.with_stops(self.gradient, stops)
        self.shown = self.gradient if not self.held else self.shown
        self.index = next((i for i, stop in enumerate(self.gradient.stops) if stop is one or stop == one), 0) if one else \
            max(0, min(self.index, len(stops) - 1))
        self.changed.emit(self.gradient, done)
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        index = self._at(event.position())
        if index < 0 and len(self.gradient.stops) < MOST_STOPS and event.position().y() <= 26:
            share = max(0.0, min(1.0, (event.position().x() - 8) / max(1, self.width() - 16)))
            color = theme_design.css_color(theme_effects.color_at(self.shown, share))
            index = sum(at <= share for _color, at in self.gradient.stops)
            self.index = index
            stops = list(self.gradient.stops)
            stops.insert(index, (color, share))
            self._put(stops, True)
            self.chosen.emit(self.index)
        elif index >= 0:
            self.choose(index)
        if index >= 0:
            self.held = {'stops': self.gradient.stops, 'shown': self.shown.stops, 'index': self.index, 'moved': False}

    def mouseMoveEvent(self, event):
        held = self.held
        if held is None:
            return
        spot = self._spot(held['stops'][held['index']][1])
        if not held['moved'] and abs(event.position().x() - spot) < 3:
            return
        held['moved'] = True
        share = max(0.0, min(1.0, (event.position().x() - 8) / max(1, self.width() - 16)))
        away = event.position().y() > self.height() + 24 and len(held['stops']) > 2
        order = [(at if i != held['index'] else share, i) for i, (_color, at) in enumerate(held['stops'])
                 if not (away and i == held['index'])]
        order.sort()
        self.gradient = theme_effects.replace(self.gradient, stops=tuple((held['stops'][i][0], round(at, 3)) for at, i in order))
        self.shown = theme_effects.replace(self.gradient, stops=tuple((held['shown'][i][0], round(at, 3)) for at, i in order))
        self.index = next((k for k, (_at, i) in enumerate(order) if i == held['index']), 0)
        self.changed.emit(self.gradient, False)
        self.update()

    def mouseReleaseEvent(self, _event):
        held, self.held = self.held, None
        if held and held['moved']:
            self.changed.emit(self.gradient, True)
            self.chosen.emit(self.index)

    def mouseDoubleClickEvent(self, event):
        index = self._at(event.position())
        if index >= 0:
            self.held = None
            self.choose(index)
            self.opened.emit(index)

    def keyPressEvent(self, event):
        stops = list(self.gradient.stops)
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            if len(stops) > 2:
                stops.pop(self.index)
                self._put(stops, True)
                self.chosen.emit(self.index)
        elif event.key() in (Qt.Key_Left, Qt.Key_Right):
            by = (0.1 if event.modifiers() & Qt.ShiftModifier else 0.01) * (1 if event.key() == Qt.Key_Right else -1)
            low = stops[self.index - 1][1] if self.index else 0.0
            high = stops[self.index + 1][1] if self.index + 1 < len(stops) else 1.0
            stops[self.index] = (stops[self.index][0], round(max(low, min(high, stops[self.index][1] + by)), 3))
            self._put(stops, True)
        elif event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.choose((self.index + (1 if event.key() == Qt.Key_Up else -1)) % len(stops))
        else:
            super().keyPressEvent(event)


class EffectRows:
    """Of the DesignPanel: `editor`, `canvas`, `controls`, `grid` and the
    makers of controls are its."""

    def effects_of(self, design, layer, box):
        """What the rows depend on, for them to be made again when it changes."""
        n, base = layer.n, box['base']
        found = theme_effects.filters(base.get('filter'))
        way = theme_drawing.way_of(design, n)
        mask = self._mask(design, n, box)
        fills = tuple((one.kind if one else '') for one in (self._gradient(design, layer, kind) for kind in self._fills(layer)))
        drawn = theme_drawing.path(design, n) if layer.kind == theme_design.DRAWING else None
        return (fills, None if found is None else tuple(name for name, _amount in found), mask.kind if mask else base.get('mask-image') != 'none',
                way is not None, bool(drawn), drawn.closed if drawn else False)

    def _wide(self, *widgets):
        """Controls on a line of their own."""
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        for widget in widgets:
            line.addWidget(widget)
        line.addStretch(1)
        self.grid.addWidget(holder, self.row, 0, 1, 4)
        self.row += 1

    @staticmethod
    def _push(word, does, name=''):
        button = QPushButton(_(word))
        button.setAutoDefault(False)
        button.setObjectName(name)
        button.clicked.connect(lambda _on=False: does())
        return button

    # --- gradients -------------------------------------------------------------
    def _fills(self, layer):
        """What a layer can have a gradient in: 'letters', its box, or a
        drawing's surface."""
        if layer.kind == theme_design.DRAWING:
            return (theme_design.DRAWING,) if theme_drawing.path_number(self.editor.design(), layer.n) >= 0 else ()
        letters = ('letters',) if layer.kind == theme_design.TEXT and self.editor.kind == 'title' else ()
        # The gradient of letters is the background of a text that is not cut.
        box = () if layer.kind in (theme_design.IMAGE, theme_design.TEXT) else ('box',)
        return letters + box

    def _gradient(self, design, layer, kind):
        return theme_drawing.gradient(design, layer.n, kind, (self.canvas.boxes.get(layer.n) or {}).get('base'))

    def _plain(self, color):
        """A gradient's colour as it can be painted: a setting's is what the
        setting has."""
        match = theme_design._VAR.fullmatch(color or '')
        if match:
            key = match.group(1).replace('-', '_')
            found = next((f for f in self.editor.design().fields() if f['key'] == key), None)
            value = self.editor.settings.get(key, found['default']) if found else None
            return theme_design.css_color(value) if isinstance(value, str) and len(value) == 9 else '#808080'
        return color if theme_design.hex_color(color) else QColor(color).name() if QColor(color).isValid() else '#808080'

    def _gradient_rows(self, layer, kind, color_row):
        """How a layer, or its letters, are filled: with a colour, by
        `color_row()`, or a gradient."""
        n = layer.n
        now = self._gradient(self.editor.design(), layer, kind)
        options = [('', _('units.color')), (LINEAR, _('title_effects.linear')), (RADIAL, _('title_effects.radial'))]

        def write(value, design):
            one = self._gradient(design, layer, kind)
            if value and one is None:
                base = self.canvas.boxes[n]['base']
                color = {'letters': base.get('color'), theme_design.DRAWING: base.get('fill')}.get(kind, base.get('background-color'))
                one = theme_drawing.first_gradient(theme_design.hex_color(color))
            theme_drawing.set_gradient(design, n, kind, theme_effects.replace(one, kind=value) if value else None)
        combo = self._choice(_('title_effects.filled_with'), options,
                             lambda design, _box: getattr(self._gradient(design, layer, kind), 'kind', ''), write, layer)
        combo.setObjectName('title_design_fill_kind')
        if now is None:
            color_row()
            return
        bar = GradientBar()
        button = QPushButton()
        button.setProperty('class', 'color_pick_button')
        button.setFixedWidth(80)
        button.setAutoDefault(False)

        def apply(one, done):
            css = theme_effects.css_gradient(one)
            changes = [] if kind == theme_design.DRAWING else [(n, '--fill' if kind == 'letters' else 'background-image', css)]
            self.editor.attempt(changes, (n, 'gradient', kind), lambda design: theme_drawing.set_gradient(design, n, kind, one))
            if done:
                self.editor.flush()

        def shown(index=None):
            stop = bar.shown.stops[max(0, min(bar.index if index is None else index, len(bar.shown.stops) - 1))]
            value = theme_design.hex_color(stop[0]) or '#ff808080'
            button.setProperty('color_value', value)
            paint_color(button, value)

        def pick(*_args):
            found = QColorDialog.getColor(QColor(button.property('color_value')), self, options=QColorDialog.ShowAlphaChannel)
            if found.isValid():
                stops = list(bar.gradient.stops)
                stops[bar.index] = (theme_design.css_color(found.name(QColor.HexArgb)), stops[bar.index][1])
                bar._put(stops, True)
                shown()

        def fill(one):
            if one is not None and bar.held is None:
                bar.set_gradient(one, theme_effects.replace(one, stops=tuple((self._plain(color), at) for color, at in one.stops)))
                shown()
        bar.changed.connect(apply)
        bar.chosen.connect(shown)
        bar.opened.connect(pick)
        button.clicked.connect(pick)
        self.controls[bar] = (lambda design, _box: self._gradient(design, layer, kind), fill)
        self._row(_('title_effects.colors'), bar)
        self._row(_('title_effects.this_color'), button)
        if now.kind == LINEAR:
            def turned(value):
                one = self._gradient(self.editor.design(), layer, kind)
                apply(theme_effects.replace(one, angle=value % 360), False)
                return None
            spin = self._number(_('title_effects.angle'), lambda _base, _box: 0, turned, 0, 360, 15, '°', 0, layer=layer)
            self.controls[spin] = (lambda design, _box: getattr(self._gradient(design, layer, kind), 'angle', 0), spin.setValue)
            spin.setWrapping(True)

    # --- filters -----------------------------------------------------------------
    def _effect_rows(self, layer):
        n = layer.n
        self._heading(_('title_effects.effects'))
        found = theme_effects.filters(self.canvas.boxes[n]['base'].get('filter'))
        if found is None:
            self._note(_('title_effects.by_hand'))
            return

        def now():
            return theme_effects.filters(self.editor.seen(n)['base']['filter']) or []

        def with_(name, amount):
            there = now()
            there = [(one, amount if one == name else was) for one, was in there] if name in dict(there) else [*there, (name, amount)]
            return [(n, 'filter', theme_effects.css_filters(there))]

        def without(name):
            def does(design):
                there = theme_effects.filters(self.canvas.boxes[n]['base']['filter']) or []
                left = [one for one in there if one[0] != name]
                theme_motion.Motion(design).apply([(n, 'filter', theme_effects.css_filters(left))])
            self.editor.change(does)
        for name, _amount in found:
            label = _(f'title_effects.{name.replace("-", "_")}')
            if name == 'drop-shadow':
                self._shadow_rows(layer, label, now, with_)
            else:
                usual, low, high, unit = theme_effects.FILTERS[name]
                by = 100 if unit == '%' else 1
                self._number(label, lambda base, _box, name=name, by=by, usual=usual:
                             dict(theme_effects.filters(base['filter']) or []).get(name, usual) * by,
                             lambda value, name=name, by=by: with_(name, value / by), low * by, high * by, 5 if unit == '%' else 1,
                             '°' if unit == 'deg' else unit, 1 if unit == 'px' else 0, layer=layer, moves='filter')
            drop = QToolButton()
            drop.setObjectName('title_design_drop')
            drop.setIcon(theme.icon('addon_card_remove.svg'))
            drop.setToolTip(_('title_effects.drop'))
            drop.setAccessibleName(f'{_("title_effects.drop")}: {label}')
            drop.clicked.connect(lambda _on=False, name=name: without(name))
            self.grid.addWidget(drop, self.row - (3 if name == 'drop-shadow' else 1), 2)
        left = [name for name in theme_effects.FILTERS if name not in dict(found)]
        if left:
            button = QPushButton(_('title_effects.add'))
            button.setObjectName('title_design_add_effect')
            button.setAutoDefault(False)
            menu = QMenu(button)
            for name in left:
                menu.addAction(_(f'title_effects.{name.replace("-", "_")}'), lambda name=name: self.add_effect(n, name))
            button.setMenu(menu)
            self._wide(button)

    def add_effect(self, n, name):
        there = theme_effects.filters(self.canvas.boxes[n]['base']['filter']) or []
        value = theme_effects.css_filters([*there, (name, BEGIN[name])])
        self.editor.change(lambda design: theme_motion.Motion(design).apply([(n, 'filter', value)]))

    def _shadow_rows(self, layer, label, now, with_):
        """A glow or a shadow: its colour, how soft it is and how far off."""
        def read(base):
            return dict(theme_effects.filters(base['filter']) or []).get('drop-shadow', theme_effects.NO_SHADOW)
        button = QPushButton()
        button.setProperty('class', 'color_pick_button')
        button.setFixedWidth(80)
        button.setAutoDefault(False)

        def fill(value):
            button.setProperty('color_value', value)
            paint_color(button, value)

        def pick():
            found = QColorDialog.getColor(QColor(button.property('color_value')), self, options=QColorDialog.ShowAlphaChannel)
            if found.isValid():
                value = found.name(QColor.HexArgb)
                fill(value)
                lengths = dict(now()).get('drop-shadow', theme_effects.NO_SHADOW)[0]
                self.editor.attempt(with_('drop-shadow', (lengths, value)), (layer.n, label))
        button.clicked.connect(pick)
        self.controls[button] = (lambda _design, box: read(box['base'])[1] if box else '#00000000', fill)
        self._row(label, button, layer=layer, moves='filter')

        def part(index):
            def write(value):
                lengths, color = dict(now()).get('drop-shadow', theme_effects.NO_SHADOW)
                return with_('drop-shadow', ((*lengths[:index], value, *lengths[index + 1:]), color))
            return write
        self._number(_('title_effects.softness'), lambda base, _box: read(base)[0][2], part(2), 0, 200, layer=layer)
        self._number(_('title_effects.shadow_x'), lambda base, _box: read(base)[0][0], part(0), -400, 400, layer=layer)
        self._number(_('title_effects.shadow_y'), lambda base, _box: read(base)[0][1], part(1), -400, 400, layer=layer)
        self._beside()

    # --- masks ---------------------------------------------------------------------
    @staticmethod
    def _mask(design, n, box):
        return theme_effects.mask(design.declared(n, 'mask-image')) or theme_effects.mask(box['base'].get('mask-image'))

    def _mask_rows(self, layer):
        n = layer.n

        def size():
            home = self.canvas.boxes[n]['home']
            return max(1.0, home['w']), max(1.0, home['h'])
        self._heading(_('title_effects.mask'))
        mask = self._mask(self.editor.design(), n, self.canvas.boxes[n])
        by_hand = mask is None and self.canvas.boxes[n]['base'].get('mask-image', 'none') != 'none'
        kinds = [('', _('title_effects.mask_none'))] + [(kind, _(f'title_effects.mask_{kind}')) for kind in SHAPES] + \
            [(theme_effects.DRAWN, _('title_effects.mask_drawn'))] + [(side, _(f'title_effects.fade_{side}')) for side in FADES] + \
            ([('hand', _('title_effects.from_code'))] if by_hand else [])

        def write(kind, design):
            if kind == 'hand':
                return
            now = self._mask(design, n, self.canvas.boxes[n])
            if kind == theme_effects.DRAWN:
                if now is None or now.path is None:
                    self.editor.after_change(lambda: self.editor.draw('mask', n))
                    self.signature = None
                    return
                one = theme_effects.replace(now, kind=kind)
            elif kind in FADES:
                one = theme_effects.Mask(kind, soft=now.soft if now and now.kind in FADES else 0.4)
            elif kind:
                soft = now.soft if now and now.kind not in FADES else 0.0
                one = theme_effects.Mask(kind, theme_effects.shape(kind, *size(), soft), *size(), soft, bool(now and now.out))
            else:
                one = None
            theme_drawing.set_mask(design, n, one)
        combo = self._choice(_('title_effects.shape'), kinds, lambda design, box: 'hand' if by_hand else
                             getattr(self._mask(design, n, box), 'kind', ''), write, layer)
        combo.setObjectName('title_design_mask')
        if mask is None:
            return

        def changed(**more):
            one = theme_effects.replace(self._mask(self.editor.design(), n, self.canvas.boxes[n]), **more)
            if one.kind not in FADES:
                one = theme_effects.fitted(one, *size())
            return [(n, 'mask-image', theme_effects.css_mask(one))]
        fade = mask.kind in FADES
        spin = self._number(_('title_effects.fade_length' if fade else 'title_effects.softness'), lambda _base, _box: 0,
                            lambda value: changed(soft=value / 100 if fade else value), 0, 100 if fade else 200, 5 if fade else 1,
                            '%' if fade else 'px', 0, layer=layer)
        self.controls[spin] = (lambda design, box: self._mask(design, n, box).soft * (100 if fade else 1)
                               if box and self._mask(design, n, box) else 0, spin.setValue)
        if fade:
            return
        self._check(_('title_effects.mask_out'), lambda design, box: bool(box and getattr(self._mask(design, n, box), 'out', False)),
                    lambda design, on: theme_drawing.set_mask(design, n, theme_effects.replace(
                        self._mask(design, n, self.canvas.boxes[n]), out=on)))
        self._wide(self._push('title_effects.edit_points', lambda: self.editor.edit_points('mask', n), 'title_design_mask_points'),
                   self._push('title_effects.draw_again', lambda: self.editor.draw('mask', n)))

    # --- ways ------------------------------------------------------------------------
    def _way_rows(self, layer):
        n, design = layer.n, self.editor.design()
        self._heading(_('title_effects.way'))
        if theme_drawing.way_of(design, n) is None:
            if self.canvas.boxes[n]['base'].get('offset-path', 'none') != 'none':
                self._note(_('title_effects.by_hand'))
                return
            self._note(_('title_effects.way_none'))
            self._wide(self._push('title_effects.way_add', lambda: self._start_way(n), 'title_design_way_add'),
                       self._push('title_effects.way_draw', lambda: self.editor.draw('way', n), 'title_design_way_draw'))
            return
        if not any(t.n == n and 'offset-distance' in t.names for t in self.editor.motion().tracks()):
            self._note(_('title_effects.way_still'))

        def turning(design, on):
            design.apply(theme_drawing.way_changes(design, n, self.canvas.boxes[n], theme_drawing.way_of(design, n), on))
        self._check(_('title_effects.way_turns'), lambda design, _box: theme_drawing.turns(design, n), turning)
        self._wide(self._push('title_effects.edit_points', lambda: self.editor.edit_points('way', n), 'title_design_way_points'),
                   self._push('title_effects.draw_again', lambda: self.editor.draw('way', n)),
                   self._push('playercontrols.remove', lambda: self.editor.change(lambda design: self._drop_way(design, n)),
                              'title_design_way_drop'))

    def _start_way(self, n):
        """A path that ends on the picture, where its points can be held:
        the usual one, or that turned over, whichever ends nearest the middle."""
        out, _back = self.editor._in_box(n)
        width, height = self.canvas.stage()
        ways = [theme_path.changed(theme_drawing.WAY, lambda at, x=x, y=y: (at[0] * x, at[1] * y)) for x in (1, -1) for y in (1, -1)]
        way = min(ways, key=lambda one: math.dist(out(one.nodes[-1].at), (width / 2, height / 2)))
        self.editor.change(lambda design: theme_drawing.start_way(design, n, way))
        self.editor.edit_points('way', n)

    @staticmethod
    def _drop_way(design, n):
        """The way gone, and what moved along it."""
        motion = theme_motion.Motion(design)
        while True:
            found = [t for t in motion.of(n, name='offset-distance') if not t.locked and t.names == ('offset-distance',)]
            if not found:
                break
            motion.remove(found[0])
        theme_drawing.drop_way(design, n)

    # --- a drawing ---------------------------------------------------------------------
    def _drawing_rows(self, design, layer):
        n = layer.n
        drawn = theme_drawing.path(design, n)
        if drawn is None:
            return
        self._heading(_('title_design.look'))
        self._wide(self._push('title_effects.edit_points', lambda: self.editor.edit_points('shape', n), 'title_design_points'))
        self._check(_('title_effects.closed'), lambda design, _box: getattr(theme_drawing.path(design, n), 'closed', False),
                    lambda design, on: design.set(theme_drawing.path_number(design, n), 'd', theme_path.css(
                        theme_effects.replace(theme_drawing.path(design, n), closed=on))))
        self._gradient_rows(layer, theme_design.DRAWING, lambda: self._color(_('title_design.fill'), 'fill', layer))
        self._color(_('title_effects.line_color'), 'stroke', layer)
        self._number(_('title_effects.line_width'), lambda base, _box: theme_design.as_px(base['stroke-width']) or 0,
                     lambda value: [(n, 'stroke-width', theme_design.px(value))], 0, 200, name='stroke-width', layer=layer,
                     moves='stroke-width')
        if not drawn.closed:
            self._choice(_('title_effects.ends'), [('round', _('title_effects.ends_round')), ('butt', _('title_effects.ends_flat'))],
                         lambda _design, box: box['base']['stroke-linecap'],
                         lambda value, design: design.set(n, 'stroke-linecap', value), layer)
        child = theme_drawing.path_number(design, n)
        if design.elements[child].attrs.get('pathlength') == '1' and design.declared(n, 'stroke-dasharray') == '1':
            self._number(_('title_effects.drawn'), lambda base, _box: 100 * (1 - self._share(base['stroke-dashoffset'])),
                         lambda value: [(n, 'stroke-dashoffset', f'{round(1 - value / 100, 3):g}')], 0, 100, 5, '%', 0, layer=layer,
                         tip=_('title_effects.drawn_tip'), moves='stroke-dashoffset')

    @staticmethod
    def _share(text):
        try:
            value = float(text.removesuffix('px'))
        except ValueError:
            return 0.0
        return value if math.isfinite(value) else 0.0
