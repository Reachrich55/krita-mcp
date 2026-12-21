"""RGBA/U8 painting and selection-aware compositing in bounded strips."""

import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPen

from . import layers, selections


def color_for(value):
    color = QColor(value)
    if not color.isValid():
        raise ValueError("Expected a valid color such as #ff8000")
    return color


def bgra(image):
    result = image.convertToFormat(QImage.Format_ARGB32)
    return result.constBits().asstring(result.width() * result.height() * 4)


def image_for(layer, rect, *, projected=False):
    x, y, w, h = rect
    read = layer.projectionPixelData if projected else layer.pixelData
    raw = bytes(read(x, y, w, h))
    if len(raw) != w * h * 4:
        raise RuntimeError("Unexpected RGBA/U8 pixel data")
    return QImage(raw, w, h, w * 4, QImage.Format_ARGB32).copy()


def clip(image, sel, rect):
    if sel:
        w, h = rect[2:]
        data = bytes(sel.pixelData(*rect))
        if len(data) != w * h:
            raise RuntimeError("Unexpected selection data")
        image.setAlphaChannel(QImage(data, w, h, w, QImage.Format_Grayscale8))


def render_tile(tile, render, sel):
    x, y, w, h = tile
    ink = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    ink.fill(0)
    painter = QPainter(ink)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(-x, -y)
        render(painter)
    finally:
        painter.end()
    clip(ink, sel, tile)
    return ink


def _write(doc, layer, rect, render, opacity=1.0, erase=False, selection=None):
    if not 0 <= opacity <= 1:
        raise ValueError("Opacity must be between 0 and 1")
    if erase and layer.alphaLocked():
        raise ValueError("Unlock pixel alpha before erasing")
    sel = selection if selection is not None else doc.selection()
    target = rect.intersected(selections.coverage(doc, sel))
    if target.isEmpty():
        raise ValueError("Nothing to paint inside the canvas and selection")
    written = False
    try:
        for tile in selections.tiles(target):
            ink = render_tile(tile, render, sel)
            destination = image_for(layer, tile)
            painter = QPainter(destination)
            if erase:
                painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            elif layer.alphaLocked():
                painter.setCompositionMode(QPainter.CompositionMode_SourceAtop)
            painter.setOpacity(opacity)
            painter.drawImage(0, 0, ink)
            painter.end()
            if not layer.setPixelData(bgra(destination), *tile):
                raise RuntimeError("Krita could not write paint pixels")
            written = True
    finally:
        if written:
            doc.setModified(True)
            doc.refreshProjection()
    return {"status": "ok", "id": layers._layer_id(layer), "bounds": list(target.getRect())}


def fill_selection(doc, color="#000000", layer_id=None, opacity=1.0, erase=False):
    selections.require(doc)
    return solid(doc, color, layer_id, opacity, erase)


def solid(doc, color, layer_id=None, opacity=1.0, erase=False):
    layer = layers.get_layer(doc, layer_id, editing=True, paint=True)
    color = color_for("#ffffff" if erase else color)
    area = selections.canvas(doc)
    return _write(doc, layer, area, lambda p: p.fillRect(area, color), opacity, erase)


def selection_to_layer(doc, layer_id=None, name=None, cut=False, projected=False):
    """Extract selected pixels without touching the desktop clipboard."""
    if cut and projected:
        raise ValueError("Projected copies can include masks and group children. Disable cut.")
    sel = selections.require(doc).duplicate()
    source = layers.get_layer(doc, layer_id, paint=not projected, editing=cut)
    if ((source.colorModel(), source.colorDepth()) != ("RGBA", "U8")
            or (doc.colorModel(), doc.colorDepth()) != ("RGBA", "U8")):
        raise ValueError("Extracting pixels requires an RGBA 8-bit layer and document")
    if cut and source.alphaLocked():
        raise ValueError("Unlock pixel alpha before cutting")
    parent = source.parentNode()
    layers._editable(parent)
    area = selections.coverage(doc, sel)
    if not projected:
        area = area.intersected(source.bounds())
    if area.isEmpty():
        raise ValueError("The selection does not overlap this layer")
    label = layers._name(name) if name is not None else source.name() + " selection"
    layer = doc.createNode(label, "paintlayer")
    for rect in selections.tiles(area):
        part = image_for(source, rect, projected=projected)
        clip(part, sel, rect)
        if not layer.setPixelData(bgra(part), *rect):
            raise RuntimeError("Could not copy selected pixels")
    if layer.bounds().isEmpty():
        raise ValueError("Only transparent pixels were selected")
    result = layers._insert(doc, parent, layer, source, True)
    if cut:
        # Changing the active node can change the active local selection. Cut only the copy.
        _write(doc, source, area, lambda p: p.fillRect(area, Qt.white), erase=True, selection=sel)
    return result


def pen(color, width):
    if not 0 < width <= 4096:
        raise ValueError("Line width must be positive and at most 4096")
    return QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def draw_shape(doc, color, shape, x, y, width=100, height=100, fill=True, stroke=False,
               x2=None, y2=None, line_width=2, layer_id=None, opacity=1.0):
    layer = layers.get_layer(doc, layer_id, editing=True, paint=True)
    ink = color_for(color)
    line_pen = pen(ink, line_width)
    if shape == "line":
        a, b = QPointF(x, y), QPointF(x + width if x2 is None else x2, y + height if y2 is None else y2)
        box = QRectF(a, b).normalized()
    elif shape in ("rectangle", "ellipse") and (fill or stroke) and width > 0 and height > 0:
        box = QRectF(x, y, width, height)
    else:
        raise ValueError("Use a line or a positive-size rectangle/ellipse with fill or stroke")

    def render(painter):
        painter.setPen(line_pen if stroke or shape == "line" else Qt.NoPen)
        painter.setBrush(ink if fill else Qt.NoBrush)
        if shape == "line":
            painter.drawLine(a, b)
        elif shape == "rectangle":
            painter.drawRect(box)
        else:
            painter.drawEllipse(box)

    pad = math.ceil(line_width / 2) + 1 if stroke or shape == "line" else 0
    area = box.adjusted(-pad, -pad, pad, pad).toAlignedRect()
    return _write(doc, layer, area, render, opacity)


def brush(points, color, size, hardness, pressure=1.0):
    if not 0 < pressure <= 1 or not 0 <= hardness <= 1 or not 0 < size <= 4096:
        raise ValueError("Use positive size up to 4096 and pressure and hardness in [0, 1]")
    path = selections.points_to_polygon(points)
    ink = color_for(color)
    radius = max(0.5, size * pressure / 2)
    pad = math.ceil(radius) + 1
    area = path.boundingRect().adjusted(-pad, -pad, pad, pad).toAlignedRect()
    line_pen = pen(ink, radius * 2)

    # Concentric paths keep brush falloff independent of the number of input points.
    def render(painter):
        painter.setBrush(Qt.NoBrush)
        steps = min(24, max(1, math.ceil(radius * (1 - hardness))))
        for i in range(steps, 0, -1):
            line_pen.setWidthF(2 * radius * (hardness + (1 - hardness) * i / steps))
            painter.setOpacity(1 / i)
            painter.setPen(line_pen)
            if len(path) == 1:
                painter.drawPoint(path[0])
            else:
                painter.drawPolyline(path)

    return area, render


def stroke(doc, color, points, size=20, hardness=0.5, pressure=1.0, opacity=1.0, layer_id=None):
    layer = layers.get_layer(doc, layer_id, editing=True, paint=True)
    area, render = brush(points, color, size, hardness, pressure)
    return _write(doc, layer, area, render, opacity * pressure)
