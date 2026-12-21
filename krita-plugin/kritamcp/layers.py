"""Layer operations on the active document, run on Krita's main thread."""

from pathlib import Path

from krita import Krita
from PyQt5.QtCore import QUuid


def _layer_id(node):
    return node.uniqueId().toString().strip("{}")


def _is_layer(node):
    # Masks and Krita's internal reference images stay in their existing slots.
    kind = node.type()
    return kind.endswith("layer") and kind != "referenceimageslayer"


def _parent(doc, group_id, *, editing=False):
    if not doc:
        raise ValueError("No active document")
    if group_id is None:
        return doc.rootNode()

    group = doc.nodeByUniqueID(QUuid(group_id))
    if not group or group.type() != "grouplayer":
        raise ValueError("Group not found. Use krita_list_layers to get a group ID.")
    if editing:
        node = group
        while node:
            if node.locked():
                raise ValueError("Cannot edit a locked group")
            node = node.parentNode()
    return group


BLEND_MODES = frozenset((
    "normal", "multiply", "screen", "overlay", "soft_light", "hard_light",
    "darken", "lighten", "add", "subtract", "divide", "diff", "exclusion",
    "burn", "dodge", "linear_burn", "linear_dodge", "hue", "saturation",
    "color", "luminize", "erase", "behind", "grain_merge", "grain_extract",
))


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Name must be a non-empty string")
    return value


def _editable(node):
    while node:
        if node.locked():
            raise ValueError(f"Locked layer or group: {node.name()}")
        node = node.parentNode()


def get_layer(doc, layer_id=None, *, editing=False, paint=False):
    layer = doc.activeNode() if layer_id is None else doc.nodeByUniqueID(QUuid(layer_id))
    if not layer or not _is_layer(layer) or layer == doc.rootNode():
        raise ValueError("Choose a layer ID from krita_list_layers")
    if editing:
        _editable(layer)
    if paint:
        if layer.type() != "paintlayer":
            raise ValueError("This operation requires a paint layer")
        if (layer.colorModel(), layer.colorDepth()) != ("RGBA", "U8"):
            raise ValueError("Pixel painting requires an RGBA 8-bit layer")
    return layer


def _required(doc, layer_id, *, editing=False):
    if not isinstance(layer_id, str) or not layer_id:
        raise ValueError("An explicit layer ID is required")
    return get_layer(doc, layer_id, editing=editing)


def _describe(node, active):
    info = {
        "id": _layer_id(node), "name": node.name(), "type": node.type(),
        "active": node == active, "visible": node.visible(), "locked": node.locked(),
        "opacity": round(node.opacity() / 255, 4), "blend_mode": node.blendingMode(),
        "inherit_alpha": node.inheritAlpha(), "bounds": list(node.bounds().getRect()),
    }
    if node.type() == "paintlayer":
        info["alpha_locked"] = node.alphaLocked()
    return info


def list_layers(doc, group_id=None, recursive=False):
    """List direct children in the same order as the Layers docker."""
    parent = _parent(doc, group_id)
    active = doc.activeNode()

    def children(group):
        result = []
        for node in reversed(group.childNodes()):
            if not _is_layer(node):
                continue
            info = _describe(node, active)
            if recursive and node.type() == "grouplayer":
                info["children"] = children(node)
            result.append(info)
        return result

    return {"status": "ok", "layers": children(parent)}


def document_info(doc):
    active = doc.activeNode()
    return {
        "name": doc.name(), "path": doc.fileName(), "width": doc.width(),
        "height": doc.height(), "resolution": doc.resolution(),
        "color_model": doc.colorModel(), "depth": doc.colorDepth(), "profile": doc.colorProfile(),
        "modified": doc.modified(), "active_id": _layer_id(active) if active else None,
        "active_type": active.type() if active else None,
        "blend_modes": sorted(BLEND_MODES),
    }


def _insert(doc, parent, layer, above, activate):
    active = doc.activeNode()
    if not layer or not parent.addChildNode(layer, above):
        raise RuntimeError("Krita could not insert the layer")
    if activate:
        doc.setActiveNode(layer)
    elif active:
        doc.setActiveNode(active)
    doc.refreshProjection()
    return _describe(layer, doc.activeNode())


def create_layer(doc, name, kind="paint", group_id=None, activate=True):
    parent = _parent(doc, group_id, editing=True)
    name = _name(name)
    if kind == "paint":
        layer = doc.createNode(name, "paintlayer")
    elif kind == "group":
        layer = doc.createGroupLayer(name)
    elif kind == "vector":
        layer = doc.createVectorLayer(name)
    else:
        raise ValueError("kind must be paint, group or vector")
    return _insert(doc, parent, layer, None, activate)


def set_active_layer(doc, layer_id):
    layer = _required(doc, layer_id)
    doc.setActiveNode(layer)
    if doc.activeNode() != layer:
        raise RuntimeError("Krita could not activate the requested layer")
    return _describe(layer, layer)


def update_layer(doc, layer_id, name=None, visible=None, opacity=None, blend_mode=None,
                 locked=None, alpha_locked=None, inherit_alpha=None):
    layer = _required(doc, layer_id)
    _editable(layer.parentNode())
    if name is not None:
        _name(name)
    if opacity is not None and (type(opacity) not in (int, float) or not 0 <= opacity <= 1):
        raise ValueError("Opacity must be between 0 and 1")
    if blend_mode is not None and blend_mode not in BLEND_MODES:
        raise ValueError("Unsupported blend mode. Use krita_document_info for supported IDs.")
    if alpha_locked is not None and layer.type() != "paintlayer":
        raise ValueError("Only paint layers support alpha locking")
    for flag in (visible, locked, alpha_locked, inherit_alpha):
        if flag is not None and type(flag) is not bool:
            raise ValueError("Layer flags must be booleans")
    if layer.locked() and locked is not False and any(
            v is not None for v in (name, opacity, blend_mode, alpha_locked, inherit_alpha)):
        raise ValueError("Unlock the layer before editing its properties")
    if locked is False:
        layer.setLocked(False)
    if name is not None:
        layer.setName(name)
    if opacity is not None:
        layer.setOpacity(round(opacity * 255))
    if visible is not None:
        layer.setVisible(visible)
    if blend_mode is not None:
        layer.setBlendingMode(blend_mode)
    if alpha_locked is not None:
        layer.setAlphaLocked(alpha_locked)
    if inherit_alpha is not None:
        layer.setInheritAlpha(inherit_alpha)
    if locked:
        layer.setLocked(True)
    doc.setModified(True)
    doc.refreshProjection()
    return _describe(layer, doc.activeNode())


def duplicate_layer(doc, layer_id, name=None, activate=True):
    layer = _required(doc, layer_id)
    parent = layer.parentNode()
    _editable(parent)
    duplicate = layer.duplicate()
    if not duplicate:
        raise RuntimeError("Could not duplicate layer")
    duplicate.setName(_name(name) if name is not None else layer.name() + " copy")
    return _insert(doc, parent, duplicate, layer, activate)


def delete_layer(doc, layer_id):
    layer = _required(doc, layer_id, editing=True)
    parent = layer.parentNode()
    if parent == doc.rootNode() and sum(map(_is_layer, parent.childNodes())) < 2:
        raise ValueError("Keep at least one top-level layer")
    name = layer.name()
    if not layer.remove():
        raise RuntimeError("Krita could not remove the layer")
    doc.refreshProjection()
    return {"removed": layer_id, "name": name}


def merge_down(doc, layer_id):
    layer = _required(doc, layer_id, editing=True)
    parent = layer.parentNode()
    siblings = parent.childNodes()
    index = siblings.index(layer)
    if not index or not _is_layer(siblings[index - 1]):
        raise ValueError("No layer immediately below this one")
    target = siblings[index - 1]
    _editable(target)
    if not layer.visible() or not target.visible():
        raise ValueError("Both layers must be visible to merge")
    if layer.type() != "paintlayer" or target.type() != "paintlayer":
        raise ValueError("Merge two adjacent paint layers")
    # Some Krita releases return a null wrapper even when mergeDown succeeds.
    layer.mergeDown()
    doc.waitForDone()
    merged = parent.childNodes()
    if len(merged) != len(siblings) - 1:
        raise RuntimeError("Krita did not merge the layers")
    result = merged[index - 1]
    doc.setActiveNode(result)
    doc.refreshProjection()
    return _describe(result, doc.activeNode())


def _color_space(doc):
    return doc.colorModel(), doc.colorDepth(), doc.colorProfile()


def _copy_pixels(source, layer, x, y):
    # Keep temporary buffers around one megapixel, even on large canvases.
    width, height = source.width(), source.height()
    if width <= 0 or height <= 0:
        raise ValueError("Image has no pixels")
    rows = max(1, 1024 * 1024 // width)
    for top in range(0, height, rows):
        count = min(rows, height - top)
        pixels = source.pixelData(0, top, width, count)
        if not layer.setPixelData(pixels, x, y + top, width, count):
            raise RuntimeError("Could not copy image pixels")
    return width, height


def import_layer(doc, path=None, name=None, x=0, y=0, group_id=None):
    """Copy the visible composite of a file into a new, editable paint layer."""
    parent = _parent(doc, group_id, editing=True)
    if not isinstance(path, str) or not path:
        raise ValueError("No path specified")
    image = Path(path)
    if not image.is_absolute() or image.as_posix().startswith("//"):
        raise ValueError("Provide an absolute local image path on the Krita machine")
    if not image.is_file():
        raise ValueError(f"File not found: {path}")
    if name is None:
        name = image.stem
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Layer name must be a non-empty string")
    if type(x) is not int or type(y) is not int:
        raise ValueError("x and y must be integer pixel coordinates")

    # Open without a view or import dialogs. Only convert the temporary copy.
    app = Krita.instance()
    batch = app.batchmode()
    try:
        app.setBatchmode(True)
        source = app.openDocument(image.as_posix())
    finally:
        app.setBatchmode(batch)
    if not source:
        raise ValueError(f"Could not open image: {path}")

    try:
        source.waitForDone()
        target = _color_space(doc)
        if _color_space(source) != target and not source.setColorSpace(*target):
            raise RuntimeError("Could not convert image to the document color space")
        source.refreshProjection()
        layer = doc.createNode(name, "paintlayer")
        if not layer:
            raise RuntimeError("Could not create paint layer")
        width, height = _copy_pixels(source, layer, x, y)
    finally:
        source.close()

    # Attach only after the entire copy succeeds.
    if not parent.addChildNode(layer, None):
        raise RuntimeError("Could not add the imported layer")
    doc.setActiveNode(layer)
    doc.refreshProjection()
    return {
        "status": "ok", "id": _layer_id(layer), "name": name,
        "width": width, "height": height, "x": x, "y": y
    }


def reorder_layers(doc, layer_ids, group_id=None):
    """Apply a complete top-to-bottom permutation of one group's layers."""
    parent = _parent(doc, group_id, editing=True)
    if not isinstance(layer_ids, list) or not all(isinstance(i, str) for i in layer_ids):
        raise ValueError("layer_ids must be a list of layer IDs")

    doc.waitForDone()
    original = parent.childNodes()
    by_id = {_layer_id(n): n for n in reversed(original) if _is_layer(n)}
    if len(layer_ids) != len(by_id) or set(layer_ids) != by_id.keys():
        raise ValueError("Include every layer ID from krita_list_layers for this group exactly once")

    previous = list(by_id)
    if layer_ids != previous:
        # Krita expects bottom-to-top children, including any non-layer nodes.
        ordered = (by_id[i] for i in reversed(layer_ids))
        children = [next(ordered) if _is_layer(n) else n for n in original]
        active = doc.activeNode()
        try:
            parent.setChildNodes(children)
            if parent.childNodes() != children:
                raise RuntimeError("Krita could not apply the layer order")
        except Exception:
            parent.setChildNodes(original)
            raise
        finally:
            if active:
                doc.setActiveNode(active)
            doc.refreshProjection()
        # setChildNodes does not mark the document as modified.
        doc.setModified(True)

    return {"status": "ok", "layer_ids": layer_ids, "previous_layer_ids": previous}


def move_layer(doc, layer_id, index, group_id=None):
    """Move one layer to a final zero-based index, optionally across groups."""
    layer = _required(doc, layer_id, editing=True)
    source = layer.parentNode()
    dest = _parent(doc, group_id, editing=True)
    current = dest
    while current:
        if current == layer:
            raise ValueError("A group cannot contain itself or one of its ancestors")
        current = current.parentNode()

    original = source.childNodes()
    before = dest.childNodes()
    visible = [n for n in reversed(before) if _is_layer(n) and n != layer]
    if type(index) is not int or not 0 <= index <= len(visible):
        raise ValueError(f"Index must be between 0 and {len(visible)}")
    previous = [n for n in reversed(original) if _is_layer(n)].index(layer)
    old_group = None if source == doc.rootNode() else _layer_id(source)
    if source == dest:
        visible.insert(index, layer)
        reorder_layers(doc, [_layer_id(n) for n in visible], group_id)
    else:
        # Detach first. Never add the same node to two parents.
        pos = before.index(visible[index]) + 1 if index < len(visible) else 0
        children = before[:pos] + [layer] + before[pos:]
        active = doc.activeNode()
        try:
            source.setChildNodes([n for n in original if n != layer])
            if layer.parentNode():
                raise RuntimeError("Krita did not detach the layer")
            dest.setChildNodes(children)
            if dest.childNodes() != children:
                raise RuntimeError("Krita did not insert the layer")
        except Exception:
            dest.setChildNodes(before)
            source.setChildNodes(original)
            raise
        finally:
            if active:
                doc.setActiveNode(active)
            doc.refreshProjection()
        doc.setModified(True)
    return {"id": layer_id, "index": index, "group_id": group_id,
            "restore": {"layer_id": layer_id, "index": previous, "group_id": old_group}}
