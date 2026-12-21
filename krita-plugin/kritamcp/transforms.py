"""Build static Krita transform parameters from validated geometry, never caller XML."""

import math
import xml.etree.ElementTree as ET

from krita import Krita
from PyQt5.QtCore import QPointF
from PyQt5.QtGui import QPolygonF, QTransform

from . import selections

# Native ToolTransformArgs modes. Both use the free_transform element.
FREE = "0"
PERSPECTIVE = "4"
COMPONENTS = ("m11", "m12", "m13", "m21", "m22", "m23", "m31", "m32", "m33")


def _corners(rect):
    x, y, w, h = rect.getRect()
    return QPolygonF([QPointF(x, y), QPointF(x + w, y),
                      QPointF(x + w, y + h), QPointF(x, y + h)])


def _perspective(src, points):
    dst = selections.points_to_polygon(points, 4)
    if len(dst) != 4:
        raise ValueError("Provide exactly four destination corners")
    edges = [dst[(i + 1) % 4] - dst[i] for i in range(4)]
    turns = [a.x() * b.y() - a.y() * b.x() for a, b in zip(edges, edges[1:] + edges[:1])]
    if not (min(turns) > 0 or max(turns) < 0):
        raise ValueError("Provide a convex quadrilateral in perimeter order")
    transform = QTransform()
    if not QTransform.quadToQuad(src, dst, transform) or not transform.isInvertible():
        raise ValueError("Degenerate perspective transform")
    return transform


def _check_size(outline):
    box = outline.boundingRect()
    if (box.width() < 0.5 or box.height() < 0.5 or
            max(box.width(), box.height()) > 65536 or box.width() * box.height() > 134217728):
        raise ValueError("Transformed area must be 0.5..65536 pixels per side and at most 128 Mi pixels")
    if any(max(abs(p.x()), abs(p.y())) > 1000000 for p in outline):
        raise ValueError("Transformed coordinates are too large")


def _parse(mask):
    tree = ET.fromstring(mask.toXML())
    data = tree.find("data")
    free = tree.find("data/free_transform")
    if data is None or free is None or data.get("mode") not in (FREE, PERSPECTIVE):
        raise ValueError("Only native free and four-point perspective transforms are supported")
    return tree, data, free


def _value(free, name):
    return float(free.find(name).get("value"))


def check_editable(mask):
    if mask.type() != "transformmask" or mask.animated():
        raise ValueError("Choose a static transform mask")
    _, _, free = _parse(mask)
    if any(_value(free, key) != 0 for key in ("aX", "aY", "boundsRotation")):
        raise ValueError("Cannot replace 3D or rotated-bounds transforms")


def info(mask):
    result = {"animated": mask.animated(), "bounds": list(mask.bounds().getRect())}
    try:
        _, data, free = _parse(mask)
        t = mask.finalAffineTransform()
        # Row-major matrix acting on a column vector [x, y, 1].
        result["matrix"] = [[t.m11(), t.m21(), t.m31()], [t.m12(), t.m22(), t.m32()],
                            [t.m13(), t.m23(), t.m33()]]
        params = {"interpolation": free.find("filterId").get("value")}
        if data.get("mode") == PERSPECTIVE:
            source = _corners(mask.parentNode().bounds())
            params["corners"] = [[p.x(), p.y()] for p in t.map(source)]
        else:
            for axis in ("x", "y"):
                pivot = float(free.find("originalCenter").get(axis))
                params["pivot_" + axis] = pivot
                params["d" + axis] = float(free.find("transformedCenter").get(axis)) - pivot
                params["scale_" + axis] = _value(free, "scale" + axis.upper())
                params["shear_" + axis] = _value(free, "shear" + axis.upper())
            params["rotation"] = math.degrees(_value(free, "aZ"))
        check_editable(mask)
        result["parameters"] = params
    except (ValueError, AttributeError, TypeError, ET.ParseError):
        # Existing artwork can include other mask types such as mesh or liquify.
        result["parameters"] = None
    return result


def build(template, bounds, dx=0, dy=0, scale_x=1, scale_y=1, rotation=0,
          shear_x=0, shear_y=0, pivot_x=None, pivot_y=None, corners=None,
          interpolation="Bicubic"):
    if bounds.isEmpty():
        raise ValueError("The layer has no content to transform")
    if interpolation not in Krita.instance().filterStrategies():
        raise ValueError("Unavailable resampling filter")
    if (pivot_x is None) != (pivot_y is None):
        raise ValueError("Provide both pivot coordinates or neither")
    values = (dx, dy, scale_x, scale_y, rotation, shear_x, shear_y, pivot_x, pivot_y)
    if any(type(v) not in (int, float) or not -1000000 <= v <= 1000000
           for v in values if v is not None):
        raise ValueError("Use finite numeric transform parameters")
    if not all(0.001 <= abs(s) <= 100 for s in (scale_x, scale_y)):
        raise ValueError("Scale magnitudes must be between 0.001 and 100")
    if max(abs(shear_x), abs(shear_y)) > 10:
        raise ValueError("Shear factors must be between -10 and 10")

    tree, data, free = _parse(template)
    free.find("filterId").set("value", interpolation)
    source = _corners(bounds)
    if corners is not None:
        if values != (0, 0, 1, 1, 0, 0, 0, None, None):
            raise ValueError("Use corners alone for a four-point perspective transform")
        data.set("mode", PERSPECTIVE)
        t = _perspective(source, corners)
        perspective = free.find("flattenedPerspectiveTransform")
        for key in COMPONENTS:
            perspective.set(key, str(getattr(t, key)()))
    else:
        data.set("mode", FREE)
        if pivot_x is None:
            pivot_x = bounds.x() + bounds.width() / 2
            pivot_y = bounds.y() + bounds.height() / 2
        x, y = pivot_x, pivot_y
        free.find("originalCenter").attrib.update(x=str(x), y=str(y))
        free.find("transformedCenter").attrib.update(x=str(x + dx), y=str(y + dy))
        angle = math.remainder(rotation, 360)
        for key, value in (("scaleX", scale_x), ("scaleY", scale_y),
                           ("shearX", shear_x), ("shearY", shear_y), ("aZ", math.radians(angle))):
            free.find(key).set("value", str(value))
        t = QTransform.fromTranslate(-x, -y) * QTransform.fromScale(scale_x, scale_y)
        t *= QTransform().shear(0, shear_y).shear(shear_x, 0)
        t *= QTransform().rotate(angle) * QTransform.fromTranslate(x + dx, y + dy)
    _check_size(t.map(source))
    return ET.tostring(tree, encoding="unicode")
