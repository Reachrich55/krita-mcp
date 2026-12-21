"""Krita MCP extension. Only the commands registered below are exposed."""

from pathlib import Path

from krita import Extension, InfoObject, Krita, ManagedColor
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QPainterPath
from PyQt5.QtWidgets import QApplication

from . import layers
from . import masks
from . import raster
from . import selections
from .bridge import Bridge, OUTPUT

DOCUMENT_TOOLS = {
    "list_layers": layers.list_layers,
    "import_layer": layers.import_layer,
    "reorder_layers": layers.reorder_layers,
    "document_info": layers.document_info,
    "create_layer": layers.create_layer,
    "set_active_layer": layers.set_active_layer,
    "update_layer": layers.update_layer,
    "duplicate_layer": layers.duplicate_layer,
    "delete_layer": layers.delete_layer,
    "merge_down": layers.merge_down,
    "move_layer": layers.move_layer,
    "get_selection": selections.get_selection,
    "select": selections.select,
    "modify_selection": selections.modify_selection,
    "fill_selection": raster.fill_selection,
    "selection_to_layer": raster.selection_to_layer,
    "list_masks": masks.list_masks,
    "get_mask": masks.get_mask,
    "create_mask": masks.create_mask,
    "update_mask": masks.update_mask,
    "edit_mask": masks.edit_mask,
    "mask_to_selection": masks.mask_to_selection,
    "delete_mask": masks.delete_mask,
    "transform_layer": masks.transform_layer,
}


class KritaMCPExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.bridge = None
        self.timer = None
        self.busy = False
        self.current_brush_size = 20
        self.current_opacity = 1.0
        self.commands = {
            "new_canvas": self.cmd_new_canvas,
            "set_color": self.cmd_set_color,
            "set_brush": self.cmd_set_brush,
            "stroke": self.cmd_stroke,
            "native_stroke": self.cmd_native_stroke,
            "fill": self.cmd_fill,
            "draw_shape": self.cmd_draw_shape,
            "get_canvas": self.cmd_get_canvas,
            "undo": self.cmd_undo,
            "redo": self.cmd_redo,
            "clear": self.cmd_clear,
            "save": self.cmd_save,
            "get_color_at": self.cmd_get_color_at,
            "list_brushes": self.cmd_list_brushes,
            "open_file": self.cmd_open_file,
        }

    def setup(self):
        pass

    def createActions(self, window):
        if self.bridge is not None:
            return
        try:
            self.bridge = Bridge(self.commands.keys() | DOCUMENT_TOOLS.keys())
        except OSError as exc:
            print(f"[KritaMCP] Cannot start the local bridge: {exc}")
            return
        self.bridge.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.process_commands)
        self.timer.start(20)
        QApplication.instance().aboutToQuit.connect(self.stop)

    def stop(self):
        if self.timer:
            self.timer.stop()
        if self.bridge:
            self.bridge.stop()

    def process_commands(self):
        # Krita may process Qt events while opening or saving files.
        if self.busy:
            return
        self.busy = True
        try:
            self.bridge.process(self.execute_command)
        finally:
            self.busy = False

    def execute_command(self, command):
        try:
            action = command["action"]
            params = command.get("params", {})
            if action in self.commands:
                return self.commands[action](params)
            if action in DOCUMENT_TOOLS:
                doc = self.get_active_document()
                if not doc:
                    return {"error": "No active document"}
                doc.waitForDone()
                return DOCUMENT_TOOLS[action](doc, **params)
            return {"error": f"Unknown action: {action}"}
        except Exception as exc:
            return {"error": str(exc) or type(exc).__name__}

    def get_active_document(self):
        """Get active document or return None."""
        app = Krita.instance()
        return app.activeDocument()

    def get_active_view(self):
        """Get active view or return None."""
        app = Krita.instance()
        window = app.activeWindow()
        if window:
            return window.activeView()
        return None

    def cmd_new_canvas(self, params):
        width, height = params.get("width", 800), params.get("height", 600)
        if (any(type(n) is not int or not 1 <= n <= 65536 for n in (width, height))
                or width * height > 134217728):
            raise ValueError("Use 1..65536 pixels per side and at most 134217728 pixels in total")
        name = layers._name(params.get("name", "New Canvas"))
        color = raster.color_for(params.get("background", "#1a1a2e"))
        app = Krita.instance()
        window = app.activeWindow()
        if not window:
            raise ValueError("No active window")
        doc = app.createDocument(width, height, name, "RGBA", "U8", "", 120.0)
        if not doc:
            raise RuntimeError("Krita could not create the document")
        try:
            root = doc.rootNode()
            if color.alpha() < 255:
                for base in root.childNodes():
                    base.setVisible(False)
            layer = doc.createNode("paint", "paintlayer")
            pixel = bytes((color.blue(), color.green(), color.red(), color.alpha()))
            if color.alpha():
                for tile in selections.tiles(selections.canvas(doc)):
                    if not layer.setPixelData(pixel * (tile[2] * tile[3]), *tile):
                        raise RuntimeError("Could not initialize the canvas")
            if not root.addChildNode(layer, None):
                raise RuntimeError("Could not attach the paint layer")
            doc.refreshProjection()
            if not window.addView(doc):
                raise RuntimeError("Could not open the canvas view")
        except Exception:
            doc.close()
            raise
        doc.setActiveNode(layer)
        return {"status": "ok", "width": width, "height": height, "name": name}

    def cmd_set_color(self, params):
        """Set foreground color."""
        color_hex = params.get("color", "#ffffff")

        view = self.get_active_view()
        if not view:
            return {"error": "No active view"}

        color = raster.color_for(color_hex)
        mc = ManagedColor.fromQColor(color, view.canvas())
        view.setForeGroundColor(mc)

        return {"status": "ok", "color": color_hex}

    def cmd_set_brush(self, params):
        """Set brush preset and size."""
        preset_name = params.get("preset", None)
        size = params.get("size", None)
        opacity = params.get("opacity", None)

        view = self.get_active_view()
        if not view:
            return {"error": "No active view"}

        if size is not None and not 0 < size <= 4096:
            raise ValueError("Use positive brush size up to 4096")
        if opacity is not None and not 0 <= opacity <= 1:
            raise ValueError("Opacity must be between 0 and 1")
        if preset_name:
            # Prefer an exact preset when names overlap.
            presets = Krita.instance().resources("preset")
            found = presets.get(preset_name) or next(
                (v for k, v in presets.items() if preset_name.casefold() in k.casefold()), None)
            if found:
                view.setCurrentBrushPreset(found)
            else:
                return {"error": f"Brush preset not found: {preset_name}"}

        if size is not None:
            self.current_brush_size = size
            view.setBrushSize(size)

        if opacity is not None:
            self.current_opacity = opacity
            view.setPaintingOpacity(opacity)

        return {"status": "ok", "preset": preset_name, "size": size, "opacity": opacity}

    def paint_args(self, params):
        doc = self.get_active_document()
        if not doc:
            raise ValueError("No active document")
        doc.waitForDone()
        kwargs = {k: v for k, v in params.items() if v is not None}
        if kwargs.get("color") is None:
            view = self.get_active_view()
            if not view:
                raise ValueError("No active view")
            kwargs["color"] = view.foregroundColor().colorForCanvas(view.canvas())
        return doc, kwargs

    def cmd_stroke(self, params):
        doc, kwargs = self.paint_args(params)
        kwargs.setdefault("size", self.current_brush_size)
        kwargs.setdefault("opacity", self.current_opacity)
        result = raster.stroke(doc, **kwargs)
        result["points_count"] = len(params["points"])
        return result

    def cmd_native_stroke(self, params):
        """Use the view's actual preset, restoring temporary overrides on exit."""
        doc, view = self.get_active_document(), self.get_active_view()
        if not doc or not view:
            raise ValueError("A document with an active view is required")
        doc.waitForDone()
        mask_id, layer_id = params.get("mask_id"), params.get("layer_id")
        if mask_id is not None:
            if layer_id is not None:
                raise ValueError("Choose a layer or a mask, not both")
            node = masks.resolve(doc, mask_id, editing=True)
            if node.type() not in masks.PIXEL_MASKS:
                raise ValueError("Choose a grayscale mask")
        else:
            node = layers.get_layer(doc, layer_id, editing=True)
            if node.type() != "paintlayer":
                raise ValueError("Choose a paint layer")
        if not hasattr(node, "paintPath") or node.paintAbility() != "PAINT":
            raise ValueError("Krita cannot use this brush on the target")
        points = selections.points_to_polygon(params["points"], 2)
        size, opacity = params.get("size"), params.get("opacity")
        erase = params.get("erase", False)
        if size is not None and not 0 < size <= 4096:
            raise ValueError("Use positive brush size up to 4096")
        if opacity is not None and not 0 <= opacity <= 1:
            raise ValueError("Opacity must be between 0 and 1")
        if erase and node.type() == "paintlayer" and node.alphaLocked():
            raise ValueError("Unlock pixel alpha before erasing")
        path = QPainterPath(points[0])
        for i in range(1, len(points)):
            path.lineTo(points[i])
        if path.isEmpty():
            raise ValueError("A native stroke needs at least two distinct points")

        color = params.get("color")
        original = view.foregroundColor()
        old_size, old_opacity, old_erase = view.brushSize(), view.paintingOpacity(), view.eraserMode()
        try:
            if color is not None:
                view.setForeGroundColor(ManagedColor.fromQColor(raster.color_for(color), view.canvas()))
            if old_erase != erase:
                view.setEraserMode(erase)
            if size is not None:
                view.setBrushSize(size)
            if opacity is not None:
                view.setPaintingOpacity(opacity)
            node.paintPath(path, "ForegroundColor", "None")
            doc.waitForDone()
            doc.refreshProjection()
        finally:
            if old_erase != erase:
                view.setEraserMode(old_erase)
            if color is not None:
                view.setForeGroundColor(original)
            if size is not None:
                view.setBrushSize(old_size)
            if opacity is not None:
                view.setPaintingOpacity(old_opacity)
        return {"id": layers._layer_id(node), "preset": view.currentBrushPreset().name(),
                "points_count": len(points)}

    def cmd_fill(self, params):
        doc, kwargs = self.paint_args(params)
        radius = kwargs.pop("radius", 50)
        if not 0 < radius <= 65536:
            raise ValueError("Use a radius between 1 and 65536")
        kwargs["x"] -= radius
        kwargs["y"] -= radius
        return raster.draw_shape(doc, shape="ellipse", width=2 * radius, height=2 * radius, **kwargs)

    def cmd_draw_shape(self, params):
        doc, kwargs = self.paint_args(params)
        return raster.draw_shape(doc, **kwargs)

    def cmd_get_canvas(self, params):
        filename = params.get("filename", "canvas.png")
        if not filename or Path(filename).name != filename or filename in (".", ".."):
            return {"error": "Use a filename only. For an absolute path use krita_save."}
        if not filename.lower().endswith(".png"):
            filename += ".png"
        OUTPUT.mkdir(parents=True, exist_ok=True)
        return self.cmd_save({"path": str(OUTPUT / filename)})

    def _history(self, action_id):
        doc = self.get_active_document()
        if not doc:
            raise ValueError("No active document")
        doc.waitForDone()
        action = Krita.instance().action(action_id)
        if not action or not action.isEnabled():
            raise ValueError("No available Krita history step")
        action.trigger()
        doc.waitForDone()
        return {"status": "ok"}

    def cmd_undo(self, params):
        return self._history("edit_undo")

    def cmd_redo(self, params):
        return self._history("edit_redo")

    def cmd_clear(self, params):
        doc = self.get_active_document()
        if not doc:
            raise ValueError("No active document")
        doc.waitForDone()
        return raster.solid(doc, params.get("color", "#1a1a2e"), params.get("layer_id"),
                            erase=params.get("erase", False))

    def cmd_save(self, params):
        """Save to specific path."""
        filepath = params.get("path")
        if not filepath or not Path(filepath).is_absolute() or Path(filepath).as_posix().startswith("//"):
            raise ValueError("Provide an absolute local export path")
        if not Path(filepath).parent.is_dir() or not Path(filepath).suffix:
            raise ValueError("Choose an existing directory and include a filename extension")

        doc = self.get_active_document()
        if not doc:
            return {"error": "No active document"}

        batch = doc.batchmode()
        try:
            doc.setBatchmode(True)
            doc.waitForDone()
            if not doc.exportImage(Path(filepath).as_posix(), InfoObject()):
                return {"error": f"Export failed: {filepath}"}
            doc.waitForDone()
        finally:
            doc.setBatchmode(batch)
        return {"status": "ok", "path": filepath}

    def cmd_get_color_at(self, params):
        """Get color at specific pixel (eyedropper)."""
        x = params.get("x", 0)
        y = params.get("y", 0)

        doc = self.get_active_document()
        if not doc:
            return {"error": "No active document"}

        doc.waitForDone()
        if not selections.canvas(doc).contains(x, y):
            raise ValueError("Point is outside the canvas")
        layer_id = params.get("layer_id")
        layer = layers.get_layer(doc, layer_id) if layer_id is not None else doc.rootNode()
        if (layer.colorModel(), layer.colorDepth()) != ("RGBA", "U8"):
            raise ValueError("Eyedropper requires an RGBA 8-bit projection")
        pixel_data = bytes(layer.projectionPixelData(x, y, 1, 1))
        if len(pixel_data) == 4:
            # RGBA
            b, g, r, a = pixel_data[0], pixel_data[1], pixel_data[2], pixel_data[3]
            hex_color = "#{:02x}{:02x}{:02x}".format(r, g, b)
            return {"status": "ok", "color": hex_color, "r": r, "g": g, "b": b, "a": a}

        return {"error": "Could not read pixel"}

    def cmd_list_brushes(self, params):
        """List available brush presets."""
        filter_str = params.get("filter", "")
        limit = params.get("limit", 50)

        presets = Krita.instance().resources("preset")
        brush_list = []

        for name, preset in presets.items():
            if filter_str.lower() in name.lower():
                brush_list.append(name)
                if len(brush_list) >= limit:
                    break

        return {"status": "ok", "brushes": brush_list, "count": len(brush_list)}

    def cmd_open_file(self, params):
        filepath = Path(params.get("path", ""))
        if not filepath.is_absolute() or filepath.as_posix().startswith("//") or not filepath.is_file():
            raise ValueError("Provide an existing absolute local file path")
        app = Krita.instance()
        window = app.activeWindow()
        if not window:
            raise ValueError("No active window")
        batch = app.batchmode()
        try:
            app.setBatchmode(True)
            doc = app.openDocument(filepath.as_posix())
        finally:
            app.setBatchmode(batch)
        if not doc:
            raise RuntimeError(f"Failed to open: {filepath}")
        doc.waitForDone()
        if not window.addView(doc):
            doc.close()
            raise RuntimeError("Krita could not display the document")
        return {"status": "ok", "path": str(filepath), "name": doc.name(),
                "width": doc.width(), "height": doc.height()}


# Register the extension
Krita.instance().addExtension(KritaMCPExtension(Krita.instance()))
