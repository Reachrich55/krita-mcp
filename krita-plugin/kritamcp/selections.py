"""Canvas-bounded Krita selections. Build a new selection before changing the document."""

from krita import Selection
from PyQt5.QtCore import QPointF, QRect, QRectF, Qt
from PyQt5.QtGui import QImage, QPainter, QPolygonF

from . import layers


def canvas(doc):
    return QRect(0, 0, doc.width(), doc.height())


def tiles(rect):
    """Limit temporary buffers to about a megapixel."""
    if rect.isEmpty():
        return
    rows = max(1, 1024 * 1024 // rect.width())
    for y in range(rect.y(), rect.bottom() + 1, rows):
        yield (rect.x(), y, rect.width(), min(rows, rect.bottom() + 1 - y))


def bounds(sel):
    return QRect(sel.x(), sel.y(), sel.width(), sel.height())


def require(doc):
    sel = doc.selection()
    if not sel or bounds(sel).isEmpty():
        raise ValueError("Create a selection first")
    return sel


def coverage(doc, sel):
    return canvas(doc).intersected(bounds(sel)) if sel else canvas(doc)


def get_selection(doc, x=None, y=None):
    sel = doc.selection()
    info = {"active": bool(sel), "bounds": list(bounds(sel).getRect()) if sel else None}
    if x is not None or y is not None:
        if x is None or y is None or not canvas(doc).contains(x, y):
            raise ValueError("Provide x and y inside the canvas")
        info["value"] = bytes(sel.pixelData(x, y, 1, 1))[0] if sel else None
    return info


def full(doc, value=255):
    sel = Selection()
    sel.select(0, 0, doc.width(), doc.height(), value)
    return sel


def combine(doc, sel, mode):
    if mode == "replace":
        return sel
    operations = {"add": "add", "subtract": "subtract", "intersect": "intersect",
                  "xor": "symmetricdifference"}
    if mode not in operations:
        raise ValueError("Unknown selection mode")
    previous = doc.selection()
    if not previous:
        if mode in ("add", "xor"):
            return sel
        raise ValueError("No existing selection to combine with")
    result = previous.duplicate()
    getattr(result, operations[mode])(sel)
    return result


def install(doc, sel, mode="replace"):
    result = combine(doc, sel, mode)
    if not canvas(doc).contains(bounds(result)):
        result.intersect(full(doc))
    if bounds(result).isEmpty():
        raise ValueError("Empty result. The previous selection is unchanged.")
    doc.setSelection(result)
    doc.waitForDone()
    return get_selection(doc)


def _alpha(doc, layer):
    if layer.colorModel() not in ("RGBA", "GRAYA") or layer.colorDepth() not in ("U8", "U16"):
        raise ValueError("Alpha selection requires an 8- or 16-bit RGB or grayscale layer")
    stride = (4 if layer.colorModel() == "RGBA" else 2) * (1 if layer.colorDepth() == "U8" else 2)
    sel = Selection()
    for rect in tiles(canvas(doc)):
        raw = bytes(layer.projectionPixelData(*rect))
        if len(raw) != rect[2] * rect[3] * stride:
            raise RuntimeError("Unexpected projection pixel format")
        sel.setPixelData(raw[stride - 1::stride], *rect)
    return sel


def points_to_polygon(points, minimum=1):
    if not isinstance(points, list) or not minimum <= len(points) <= 50000:
        raise ValueError(f"Provide {minimum} to 50000 coordinate pairs")
    result = QPolygonF()
    for p in points:
        if (not isinstance(p, list) or len(p) != 2 or
                any(type(v) not in (int, float) or not -1000000 <= v <= 1000000 for v in p)):
            raise ValueError("Use finite [x, y] coordinate pairs")
        result.append(QPointF(*p))
    return result


def _geometry(doc, shape, x, y, width, height, points):
    if shape == "polygon":
        outline = points_to_polygon(points, 3)
        box = outline.boundingRect().toAlignedRect()
    else:
        if width <= 0 or height <= 0:
            raise ValueError("Provide positive width and height")
        box = QRect(x, y, width, height)
    clipped = canvas(doc).intersected(box)
    if clipped.isEmpty():
        raise ValueError("Selection outside the canvas")
    sel = Selection()
    if shape == "rectangle":
        sel.select(*clipped.getRect(), 255)
        return sel
    for left, top, w, h in tiles(clipped):
        image = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        painter.translate(-left, -top)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.white)
        if shape == "ellipse":
            painter.drawEllipse(QRectF(box))
        else:
            painter.drawPolygon(outline)
        painter.end()
        alpha = image.constBits().asstring(w * h * 4)[3::4]
        sel.setPixelData(alpha, left, top, w, h)
    return sel


def select(doc, shape, x=0, y=0, width=0, height=0, points=None, layer_id=None,
           mode="replace", feather=0):
    if not 0 <= feather <= 512:
        raise ValueError("Feather radius must be 0 to 512 pixels")
    if shape == "all":
        sel = full(doc)
    elif shape == "alpha":
        sel = _alpha(doc, layers.get_layer(doc, layer_id))
    elif shape in ("rectangle", "ellipse", "polygon"):
        sel = _geometry(doc, shape, x, y, width, height, points)
    else:
        raise ValueError("Unknown selection shape")
    if feather and not bounds(sel).isEmpty():
        sel.feather(feather)
    return install(doc, sel, mode)


def modify_selection(doc, operation, radius=1, dx=0, dy=0):
    if operation == "clear":
        doc.setSelection(None)
        doc.waitForDone()
        return get_selection(doc)

    old = require(doc)
    sel = old.duplicate()
    if not 1 <= radius <= 512:
        raise ValueError("Radius must be 1 to 512 pixels")
    if operation == "invert":
        sel = full(doc)
        sel.subtract(old)
    elif operation == "move":
        sel = Selection()
        target = bounds(old).translated(dx, dy).intersected(canvas(doc))
        for x, y, w, h in tiles(target):
            sel.setPixelData(old.pixelData(x - dx, y - dy, w, h), x, y, w, h)
    elif operation == "feather":
        sel.feather(radius)
    elif operation == "grow":
        sel.grow(radius, radius)
    elif operation == "shrink":
        sel.shrink(radius, radius, False)
    elif operation == "border":
        sel.border(radius, radius)
    elif operation == "smooth":
        sel.smooth()
    else:
        raise ValueError("Unknown selection operation")
    return install(doc, sel)
