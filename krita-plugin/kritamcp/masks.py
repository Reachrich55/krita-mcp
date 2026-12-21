"""Native layer masks. A document's internal selection mask is never a target."""

from krita import Krita, Selection
from PyQt5.QtCore import QUuid
from PyQt5.QtGui import QColor, QImage, QPainter

from . import layers, raster, selections, transforms

PIXEL_MASKS = ("transparencymask", "selectionmask", "filtermask")
SUPPORTED = PIXEL_MASKS + ("transformmask",)
FILTERS = {"blur": "gaussian blur", "invert": "invert", "desaturate": "desaturate",
           "hsl": "hsvadjustment"}
INVERT = bytes(reversed(range(256)))


def resolve(doc, mask_id, *, editing=False):
    if not isinstance(mask_id, str) or not mask_id:
        raise ValueError("Provide a mask ID from krita_list_masks")
    mask = doc.nodeByUniqueID(QUuid(mask_id))
    if (not mask or mask.type() not in SUPPORTED or not mask.parentNode()
            or mask.parentNode() == doc.rootNode()):
        raise ValueError("Choose a supported mask attached to a layer")
    if editing:
        layers._editable(mask)
    return mask


def _pixels(mask, rect):
    if mask.type() not in PIXEL_MASKS or (mask.colorModel(), mask.colorDepth()) != ("A", "U8"):
        raise ValueError("Choose a grayscale transparency, selection or filter mask")
    raw = bytes(mask.pixelData(*rect))
    if len(raw) != rect[2] * rect[3]:
        raise RuntimeError("Unexpected mask pixel format")
    return raw


def _filter(effect, settings):
    if effect not in FILTERS or FILTERS[effect] not in Krita.instance().filters():
        raise ValueError("Use an available filter: blur, invert, desaturate or hsl")
    options = {
        "blur": {"radius": (0.1, 250)},
        "hsl": {"hue": (-180, 180), "saturation": (-100, 100), "lightness": (-100, 100)},
    }.get(effect, {})
    if not isinstance(settings, dict) or settings.keys() - options.keys():
        raise ValueError(f"Invalid filter settings. Allowed keys: {sorted(options)}")
    for key, value in settings.items():
        low, high = options[key]
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}")
    f = Krita.instance().filter(FILTERS[effect])
    config = f.configuration()
    if effect == "blur":
        radius = float(settings.get("radius", 5))
        config.setProperty("horizRadius", radius)
        config.setProperty("vertRadius", radius)
    if effect == "hsl":
        for key, param in (("hue", "h"), ("saturation", "s"), ("lightness", "v")):
            config.setProperty(param, round(settings.get(key, 0)))
    f.setConfiguration(config)
    return f


def describe(mask):
    info = {
        "id": layers._layer_id(mask), "name": mask.name(), "type": mask.type(),
        "layer_id": layers._layer_id(mask.parentNode()),
        "visible": mask.visible(), "locked": mask.locked(),
    }
    if mask.type() == "transformmask":
        info.update(transforms.info(mask))
    elif mask.type() == "filtermask":
        f = mask.filter()
        info["effect"] = next((k for k, v in FILTERS.items() if v == f.name()), f.name())
        if info["effect"] in ("blur", "hsl"):
            values = f.configuration().properties()
            if info["effect"] == "blur":
                info["settings"] = {"radius": values.get("horizRadius")}
            else:
                info["settings"] = {"hue": values.get("h"), "saturation": values.get("s"),
                                    "lightness": values.get("v")}
    return info


def list_masks(doc, layer_id=None):
    layer = layers.get_layer(doc, layer_id)
    return {"layer_id": layers._layer_id(layer), "masks": [
        describe(n) for n in reversed(layer.childNodes()) if n.type() in SUPPORTED
    ]}


def get_mask(doc, mask_id, x=None, y=None):
    mask = resolve(doc, mask_id)
    info = describe(mask)
    if x is not None or y is not None:
        if x is None or y is None or not selections.canvas(doc).contains(x, y):
            raise ValueError("Provide x and y inside the canvas")
        info["value"] = _pixels(mask, (x, y, 1, 1))[0]
    return info


def attach(doc, layer, mask):
    active = doc.activeNode()
    if not mask or not layer.addChildNode(mask, None) or mask.parentNode() != layer:
        raise RuntimeError("Krita could not attach a mask to this layer")
    doc.setActiveNode(active or layer)


def create_mask(doc, kind="transparency", layer_id=None, name=None, source="white",
                effect=None, settings=None):
    layer = layers.get_layer(doc, layer_id, editing=True)
    label = layers._name(name) if name is not None else kind.capitalize() + " mask"
    if source == "selection":
        sel = selections.require(doc).duplicate()
    elif source == "alpha":
        sel = selections._alpha(doc, layer)
    elif source in ("black", "white"):
        sel = selections.full(doc, 255 if source == "white" else 0)
    else:
        raise ValueError("Mask source must be white, black, selection or alpha")
    if kind == "filter":
        f = _filter(effect, {} if settings is None else settings)
        mask = doc.createFilterMask(label, f, sel)
    elif kind in ("transparency", "selection"):
        if effect is not None or settings is not None:
            raise ValueError("Only filter masks take an effect")
        factory = doc.createSelectionMask if kind == "selection" else doc.createTransparencyMask
        mask = factory(label)
        # Initialize the native selection before attaching or saving the mask.
        mask.setSelection(sel)
    else:
        raise ValueError("Use transparency, selection, filter or the transform_layer tool")
    attach(doc, layer, mask)
    doc.refreshProjection()
    return describe(mask)


def update_mask(doc, mask_id, name=None, visible=None, locked=None, effect=None, settings=None):
    mask = resolve(doc, mask_id)
    layers._editable(mask.parentNode())
    if name is not None:
        layers._name(name)
    if any(v is not None and type(v) is not bool for v in (visible, locked)):
        raise ValueError("Mask flags must be booleans")
    if mask.locked() and locked is not False and (effect is not None or name is not None):
        raise ValueError("Unlock the mask before editing")
    if settings is not None and effect is None:
        raise ValueError("Specify the filter effect together with its settings")
    if effect is not None and mask.type() != "filtermask":
        raise ValueError("Only filter masks take an effect")
    f = _filter(effect, {} if settings is None else settings) if effect is not None else None
    if locked is False:
        mask.setLocked(False)
    if name is not None:
        mask.setName(name)
    if f:
        mask.setFilter(f)
    if visible is not None:
        mask.setVisible(visible)
    if locked:
        mask.setLocked(True)
    doc.setModified(True)
    doc.refreshProjection()
    return describe(mask)


def delete_mask(doc, mask_id):
    mask = resolve(doc, mask_id, editing=True)
    parent = mask.parentNode()
    if doc.activeNode() == mask:
        doc.setActiveNode(parent)
    if not mask.remove():
        raise RuntimeError("Krita could not remove this mask")
    doc.refreshProjection()
    return {"removed": mask_id, "layer_id": layers._layer_id(parent)}


def mask_to_selection(doc, mask_id, mode="replace", invert=False):
    mask = resolve(doc, mask_id)
    sel = Selection()
    for rect in selections.tiles(selections.canvas(doc)):
        data = _pixels(mask, rect)
        sel.setPixelData(data.translate(INVERT) if invert else data, *rect)
    return selections.install(doc, sel, mode)


def _composite(raw, ink, rect, opacity):
    w, h = rect[2:]
    dest = QImage(raw, w, h, w, QImage.Format_Grayscale8).convertToFormat(QImage.Format_ARGB32)
    painter = QPainter(dest)
    painter.setOpacity(opacity)
    painter.drawImage(0, 0, ink)
    painter.end()
    return raster.bgra(dest)[::4]


def edit_mask(doc, mask_id, operation, value=255, points=None, size=20, hardness=0.5,
              opacity=1.0, respect_selection=True):
    mask = resolve(doc, mask_id, editing=True)
    if type(value) is not int or not 0 <= value <= 255 or not 0 <= opacity <= 1:
        raise ValueError("Use a gray value from 0 to 255 and opacity from 0 to 1")
    sel = doc.selection() if respect_selection else None
    area = selections.coverage(doc, sel)
    if operation == "replace_from_selection":
        source = selections.require(doc)
        area = selections.canvas(doc)
        sel = None
    elif operation == "brush":
        box, render = raster.brush(points, QColor(value, value, value), size, hardness)
        area = area.intersected(box)
    elif operation not in ("fill", "invert"):
        raise ValueError("Use fill, invert, brush or replace_from_selection")
    if area.isEmpty():
        raise ValueError("The edit would be outside the canvas or selection")

    written = False
    try:
        for rect in selections.tiles(area):
            raw = _pixels(mask, rect)
            if operation == "brush":
                ink = raster.render_tile(rect, render, sel)
                result = _composite(raw, ink, rect, opacity)
            else:
                if operation == "replace_from_selection":
                    result = bytes(source.pixelData(*rect))
                elif operation == "invert":
                    result = raw.translate(INVERT)
                else:
                    result = bytes([value]) * len(raw)
                if sel or opacity != 1:
                    w, h = rect[2:]
                    image = QImage(result, w, h, w, QImage.Format_Grayscale8)
                    ink = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                    raster.clip(ink, sel, rect)
                    result = _composite(raw, ink, rect, opacity)
            if not mask.setPixelData(result, *rect):
                raise RuntimeError("Krita could not write mask data")
            written = True
    finally:
        if written:
            doc.setModified(True)
            doc.refreshProjection()
    return {"id": layers._layer_id(mask), "bounds": list(area.getRect())}


def transform_layer(doc, layer_id=None, mask_id=None, name=None, **parameters):
    """Create a transform mask or replace an existing static mask's parameters."""
    if mask_id is not None:
        mask = resolve(doc, mask_id, editing=True)
        transforms.check_editable(mask)
        layer = mask.parentNode()
        if layer_id is not None and layer != layers.get_layer(doc, layer_id):
            raise ValueError("The transform mask belongs to another layer")
    else:
        layer = layers.get_layer(doc, layer_id, editing=True)
    label = layers._name(name) if name is not None else "Transform"
    template = doc.createTransformMask(label)
    if not template or not hasattr(template, "fromXML"):
        raise RuntimeError("This Krita version does not support editable transform masks")
    xml = transforms.build(template, layer.bounds(), **parameters)
    if mask_id is None:
        mask = template
        attach(doc, layer, mask)
    try:
        if not mask.fromXML(xml):
            raise RuntimeError("Krita rejected the transform parameters")
        doc.waitForDone()
        if name is not None:
            mask.setName(name)
        doc.setModified(True)
        doc.refreshProjection()
        doc.waitForDone()
    except Exception:
        if mask_id is None:
            mask.remove()
            doc.refreshProjection()
        raise
    return describe(mask)
