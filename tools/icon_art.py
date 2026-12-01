#!/usr/bin/env python3
"""GRETA's icon, drawn in code: the reviewer's list, and a leaf.

Four lines of a list that has been gone through. Two are ticked in green, one is half filled in
amber, one is crossed in dark red: covered, partly covered and missing, the three statuses of a
finding. The leaf says what the list is about.

Both builds draw their icon from here (tools/build_mac.py, tools/build_windows.py), unless there is
a picture of one's own in tools/icon.png. Each gives the square the icon stands in: a Mac icon
keeps an empty edge, a Windows icon fills its square. The smallest sizes get a simpler drawing
(`small`): at 16 and 32 pixels a tick or a dashed line cannot be seen, three dots of colour can.

    python tools/icon_art.py [folder]     the icon as PNG files, to look at or to use elsewhere
                                          (default: build/icon; nothing in the repository is written)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen  # noqa: E402

from greta import theme  # noqa: E402

SMALL_UP_TO = 32                    # pixels: up to this size the simpler drawing is used
MAC_TILE = (100, 100, 824)          # left, top and side of the square on a canvas of 1024: an empty edge
WINDOWS_TILE = (32, 32, 960)        # … and one that fills it
AMBER, RED, LEAF = "#F2B01E", "#9B2226", "#8FD3B4"      # partly covered, missing; the leaf

# Everything below is drawn in the measures of the Mac tile and moved to the tile asked for.
_LEFT, _TOP, _SIDE, _CORNER = 100, 100, 824, 185


def _pen(color, width, cap=Qt.RoundCap) -> QPen:
    return QPen(QColor(color), width, Qt.SolidLine, cap, Qt.RoundJoin)


def _bar(p, x, y, w, h, color):
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
    p.fillPath(path, QColor(color))


def _slot(p, x, y, w, h, color, width=14):
    """An empty place where something was expected: a dashed outline."""
    pen = _pen(color, width, Qt.FlatCap)
    pen.setStyle(Qt.CustomDashLine)
    pen.setDashPattern([2.2, 1.6])
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)


def _dot(p, x, y, r, color):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(x, y), r, r)


def _covered(p, x, y, r):
    _dot(p, x, y, r, theme.PRIMARY)
    p.setPen(_pen("white", r * 0.34))
    p.setBrush(Qt.NoBrush)
    tick = QPainterPath(QPointF(x - r * 0.48, y + r * 0.02))
    tick.lineTo(x - r * 0.12, y + r * 0.38)
    tick.lineTo(x + r * 0.52, y - r * 0.34)
    p.drawPath(tick)


def _partial(p, x, y, r):
    """Half of the circle filled: part of it is there."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(AMBER))
    p.drawPie(QRectF(x - r, y - r, 2 * r, 2 * r), 90 * 16, 180 * 16)
    p.setPen(_pen(AMBER, r * 0.36))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(x, y), r * 0.82, r * 0.82)


def _missing(p, x, y, r):
    _dot(p, x, y, r, RED)
    p.setPen(_pen("white", r * 0.34))
    d = r * 0.36
    p.drawLine(QPointF(x - d, y - d), QPointF(x + d, y + d))
    p.drawLine(QPointF(x - d, y + d), QPointF(x + d, y - d))


def _leaf(p, cx, cy, size, angle, ribs: bool):
    """A leaf with its tip up before it is turned by `angle` degrees."""
    p.save()
    p.translate(cx, cy)
    p.rotate(angle)
    s = size
    shape = QPainterPath(QPointF(0, s * 0.52))
    shape.cubicTo(-s * 0.46, s * 0.20, -s * 0.38, -s * 0.30, 0, -s * 0.52)
    shape.cubicTo(s * 0.38, -s * 0.30, s * 0.46, s * 0.20, 0, s * 0.52)
    p.fillPath(shape, QColor(LEAF))
    if ribs:
        p.setPen(_pen(theme.PRIMARY_DARK, s * 0.045))
        p.drawLine(QPointF(0, s * 0.62), QPointF(0, -s * 0.30))
        for t, side in ((0.22, -1), (0.22, 1), (-0.02, -1), (-0.02, 1)):
            p.drawLine(QPointF(0, s * t), QPointF(side * s * 0.20, s * (t - 0.15)))
    p.restore()


def _page(p, rect: QRectF, corner):
    path = QPainterPath()
    path.addRoundedRect(rect, corner, corner)
    p.fillPath(path, QColor("white"))


def _full(p):
    _page(p, QRectF(238, 196, 480, 632), 40)
    x, r, left, width, h = 332, 48, 404, 250, 40
    for i, status in enumerate(("covered", "partial", "missing", "covered")):
        y = 300 + i * 132
        if status == "covered":
            _covered(p, x, y + h / 2, r)
            _bar(p, left, y, width, h, theme.PRIMARY)
        elif status == "partial":
            _partial(p, x, y + h / 2, r)
            _bar(p, left, y, width * 0.42, h, theme.PRIMARY)            # what is there …
            _slot(p, left + width * 0.48, y, width * 0.52, h, AMBER)    # … and what is not
        else:
            _missing(p, x, y + h / 2, r)
            _slot(p, left, y, width, h, RED)
    _leaf(p, 742, 706, 330, 36, ribs=True)


def _small(p):
    """Three lines, three lights, a plain leaf. Nothing finer than a dot survives at 16 pixels."""
    _page(p, QRectF(200, 180, 520, 664), 56)
    for y, color, width in ((276, theme.PRIMARY, 250), (452, AMBER, 170), (628, RED, 110)):
        _dot(p, 318, y + 44, 70, color)
        _bar(p, 424, y + 8, width, 72, theme.PRIMARY)
    _leaf(p, 760, 716, 380, 36, ribs=False)


def draw(tile: tuple[float, float, float] = MAC_TILE, small: bool = False) -> "QImage":
    """The icon on a canvas of 1024 pixels, in the square `tile` (left, top, side). A QGuiApplication
    must exist."""
    left, top, side = tile
    img = QImage(1024, 1024, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    p.translate(left, top)                              # the Mac tile's measures, moved to this tile
    p.scale(side / _SIDE, side / _SIDE)
    p.translate(-_LEFT, -_TOP)
    square = QRectF(_LEFT, _TOP, _SIDE, _SIDE)
    shade = QLinearGradient(square.topLeft(), square.bottomLeft())
    shade.setColorAt(0, QColor(theme.PRIMARY).lighter(125))
    shade.setColorAt(1, QColor(theme.PRIMARY_DARK))
    shape = QPainterPath()
    shape.addRoundedRect(square, _CORNER, _CORNER)
    p.fillPath(shape, shade)
    p.setClipPath(shape)                                # the leaf reaches the edge of the tile and stops there
    (_small if small else _full)(p)
    p.end()
    return img


def at(pixels: int, tile: tuple[float, float, float] = MAC_TILE) -> "QImage":
    """The icon as it is shown at `pixels`: the simpler drawing for the smallest sizes."""
    return draw(tile, small=pixels <= SMALL_UP_TO).scaled(pixels, pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def main(argv=None) -> int:
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(["icon"])
    args = (argv if argv is not None else sys.argv[1:])
    out = Path(args[0]) if args else Path(__file__).resolve().parent.parent / "build" / "icon"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for name, tile in (("mac", MAC_TILE), ("windows", WINDOWS_TILE)):
        for kind, small in (("", False), ("-small", True)):
            draw(tile, small).save(str(out / f"greta-icon-{name}{kind}.png"))
            made.append(f"greta-icon-{name}{kind}.png")
        for pixels in (256, 64, 32, 16):
            at(pixels, tile).save(str(out / f"greta-icon-{name}-{pixels}.png"))
    print(f"wrote {', '.join(made)} and the sizes 256, 64, 32 and 16 of each in {out}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
