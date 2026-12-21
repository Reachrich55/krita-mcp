"""Krita MCP extension. Only the commands registered below are exposed."""

import os
from pathlib import Path

from krita import Extension, InfoObject, Krita, ManagedColor
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QColor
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
        """Create a new canvas."""
        width = params.get("width", 800)
        height = params.get("height", 600)
        name = params.get("name", "New Canvas")
        bg_color = params.get("background", "#1a1a2e")

        app = Krita.instance()

        # Create document with background color
        doc = app.createDocument(width, height, name, "RGBA", "U8", "", 120.0)

        window = app.activeWindow()
        if window:
            window.addView(doc)

        # Create a paint layer
        root = doc.rootNode()
        layer = doc.createNode("paint", "paintlayer")
        root.addChildNode(layer, None)
        doc.setActiveNode(layer)

        # Fill background using pixel data
        color = QColor(bg_color)
        r, g, b = color.red(), color.green(), color.blue()

        # Create pixel data for entire canvas (BGRA format)
        pixel_data = bytes([b, g, r, 255]) * (width * height)
        layer.setPixelData(pixel_data, 0, 0, width, height)

        doc.refreshProjection()

        return {"status": "ok", "width": width, "height": height, "name": name}

    def cmd_set_color(self, params):
        """Set foreground color."""
        color_hex = params.get("color", "#ffffff")

        view = self.get_active_view()
        if not view:
            return {"error": "No active view"}

        color = QColor(color_hex)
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

        if preset_name:
            # Find brush preset
            presets = Krita.instance().resources("preset")
            found = None
            for name, preset in presets.items():
                if preset_name.lower() in name.lower():
                    found = preset
                    break
            if found:
                view.setCurrentBrushPreset(found)
            else:
                return {"error": f"Brush preset not found: {preset_name}"}

        if size is not None:
            self.current_brush_size = size
            view.setBrushSize(size)

        if opacity is not None:
            self.current_opacity = opacity
            # Opacity is set per-stroke, store for later

        return {"status": "ok", "preset": preset_name, "size": size, "opacity": opacity}

    def paint_args(self, params):
        doc = self.get_active_document()
        if not doc:
            raise ValueError("No active document")
        kwargs = params.copy()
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

    def cmd_fill(self, params):
        doc, kwargs = self.paint_args(params)
        radius = kwargs.pop("radius", 50)
        if radius <= 0:
            raise ValueError("Radius must be positive")
        kwargs["x"] -= radius
        kwargs["y"] -= radius
        return raster.draw_shape(doc, shape="ellipse", width=2*radius, height=2*radius, **kwargs)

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

    def cmd_undo(self, params):
        """Undo last action."""
        app = Krita.instance()
        action = app.action('edit_undo')
        if action:
            action.trigger()
            return {"status": "ok"}
        return {"error": "Could not trigger undo"}

    def cmd_redo(self, params):
        """Redo last undone action."""
        app = Krita.instance()
        action = app.action('edit_redo')
        if action:
            action.trigger()
            return {"status": "ok"}
        return {"error": "Could not trigger redo"}

    def cmd_clear(self, params):
        doc = self.get_active_document()
        if not doc:
            raise ValueError("No active document")
        return raster.solid(doc, params.get("color", "#1a1a2e"), params.get("layer_id"))

    def cmd_save(self, params):
        """Save to specific path."""
        filepath = params.get("path")
        if not filepath:
            return {"error": "No path specified"}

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
        """Open an existing file in Krita."""
        filepath = params.get("path")
        if not filepath:
            return {"error": "No path specified"}

        if not os.path.exists(filepath):
            return {"error": f"File not found: {filepath}"}

        app = Krita.instance()

        # Open the document
        doc = app.openDocument(filepath)
        if not doc:
            return {"error": f"Failed to open: {filepath}"}

        # Add view to active window
        window = app.activeWindow()
        if window:
            window.addView(doc)

        return {"status": "ok", "path": filepath, "name": doc.name(), "width": doc.width(), "height": doc.height()}


# Register the extension
Krita.instance().addExtension(KritaMCPExtension(Krita.instance()))
