"""
Krita MCP Server
Bridge between Claude (or any MCP client) and Krita painting application.

Uses FastMCP to expose Krita painting tools over the Model Context Protocol,
communicating with a Krita plugin via HTTP.
"""

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
import httpx
import json
import os
from typing import Literal, Optional

# Configuration
KRITA_URL = os.environ.get("KRITA_URL", "http://127.0.0.1:5678").rstrip("/")
_token = os.environ.get("KRITA_MCP_TOKEN")
client = httpx.Client(
    trust_env=False,
    headers={"Authorization": f"Bearer {_token}"} if _token else {},
)

mcp = FastMCP("krita-mcp")


def send_command(action: str, params: dict = None, timeout: float = 125.0) -> dict:
    """Send command to Krita plugin and return result."""
    if params is None:
        params = {}

    try:
        response = client.post(
            KRITA_URL,
            json={"action": action, "params": params},
            timeout=timeout
        )
        data = response.json()
        if not isinstance(data, dict):
            return {"error": "Unexpected response from the Krita bridge"}
        return data
    except httpx.ConnectError:
        return {"error": "Cannot connect to Krita. Is Krita running with the MCP plugin enabled?"}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def krita_health() -> str:
    """Check if Krita is running and the MCP plugin is active."""
    try:
        response = client.get(f"{KRITA_URL}/health", timeout=5.0)
        data = response.json()
        if "error" in data:
            return f"Error: {data['error']}"
        return f"Krita is running. Plugin: {data.get('plugin', 'unknown')} {data.get('version', '')}".strip()
    except (httpx.HTTPError, ValueError):
        return "Cannot connect to Krita. Make sure Krita is running with the MCP plugin enabled."


@mcp.tool()
def krita_new_canvas(
    width: int = 800,
    height: int = 600,
    name: str = "New Canvas",
    background: str = "#1a1a2e"
) -> str:
    """
    Create a new canvas in Krita.

    Args:
        width: Canvas width in pixels (default 800)
        height: Canvas height in pixels (default 600)
        name: Document name
        background: Hex color, #AARRGGBB or "transparent" (default dark blue)
    """
    result = send_command("new_canvas", {
        "width": width,
        "height": height,
        "name": name,
        "background": background
    })

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Created canvas: {width}x{height}, background: {background}"


@mcp.tool()
def krita_set_color(color: str) -> str:
    """
    Set the foreground (paint) color.

    Args:
        color: Hex color code (e.g., "#ff6b6b", "#b8a9c9")
    """
    result = send_command("set_color", {"color": color})

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Color set to {color}"


@mcp.tool()
def krita_set_brush(
    preset: Optional[str] = None,
    size: Optional[int] = None,
    opacity: Optional[float] = None
) -> str:
    """
    Set brush preset and properties.

    Args:
        preset: Brush preset name (partial match, e.g., "Basic", "Soft", "Airbrush")
        size: Brush size in pixels
        opacity: Brush opacity (0.0 to 1.0)
    """
    params = {}
    if preset:
        params["preset"] = preset
    if size is not None:
        params["size"] = size
    if opacity is not None:
        params["opacity"] = opacity

    result = send_command("set_brush", params)

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Brush set: preset={preset}, size={size}, opacity={opacity}"


@mcp.tool()
def krita_stroke(points: list[list[int]], pressure: float = 1.0, layer_id: Optional[str] = None,
                 color: Optional[str] = None, hardness: float = 0.5) -> str:
    """
    Paint a raster stroke, respecting selection and alpha lock. Direct pixel writes have no
    native undo step. Use krita_native_stroke for the brush engine and native history.

    Args:
        points: List of [x, y] coordinate pairs, e.g., [[100, 100], [150, 120], [200, 150]]
        layer_id: Optional target paint layer ID. Defaults to the active layer.
        color: Optional hex color override.
        hardness: Edge hardness (0 soft, 1 sharp).
        pressure: Brush pressure (greater than 0 and at most 1, affects thickness and opacity)
    """
    if len(points) < 2:
        return "Error: Need at least 2 points for a stroke"

    result = send_command("stroke", {
        "points": points,
        "pressure": pressure, "color": color, "layer_id": layer_id, "hardness": hardness
    })

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Stroke painted with {len(points)} points"


@mcp.tool()
def krita_native_stroke(
    points: list[list[float]], layer_id: Optional[str] = None, mask_id: Optional[str] = None,
    color: Optional[str] = None, size: Optional[float] = None, opacity: Optional[float] = None,
    erase: bool = False,
) -> dict:
    """Paint an undoable path using Krita's current brush preset and selection.
    Provide two or more distinct [x, y] points. Target a paint layer (active by default)
    or a grayscale mask. Use black or white on masks. Color, size in pixels and opacity
    (0..1) temporarily override the brush for this stroke. Set erase to remove paint.
    """
    return _edit("native_stroke", **locals())


@mcp.tool()
def krita_fill(x: int, y: int, radius: int = 50, layer_id: Optional[str] = None,
               color: Optional[str] = None) -> str:
    """
    Fill an area with current color (paints a filled circle at the point).

    Args:
        x: X coordinate
        y: Y coordinate
        radius: Fill radius in pixels
        layer_id: Optional target paint layer ID.
        color: Optional hex color override.
    """
    result = send_command("fill", locals())

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Filled at ({x}, {y}) with radius {radius}"


@mcp.tool()
def krita_draw_shape(
    shape: str,
    x: int,
    y: int,
    width: int = 100,
    height: int = 100,
    fill: bool = True,
    stroke: bool = False,
    x2: Optional[int] = None,
    y2: Optional[int] = None,
    layer_id: Optional[str] = None,
    color: Optional[str] = None,
    line_width: float = 2,
    opacity: float = 1.0
) -> str:
    """
    Draw a shape on the canvas.

    Args:
        shape: Type of shape - "rectangle", "ellipse", or "line"
        x: X coordinate (top-left for shapes, start point for lines)
        y: Y coordinate (top-left for shapes, start point for lines)
        width: Width of shape (ignored for lines if x2/y2 provided)
        height: Height of shape (ignored for lines if x2/y2 provided)
        fill: Whether to fill the shape
        stroke: Whether to draw outline
        x2: End X for lines (optional)
        y2: End Y for lines (optional)
        layer_id: Optional target paint layer ID.
        color: Optional hex color override.
        line_width: Stroke width in pixels.
        opacity: Opacity from 0 to 1.
    """
    result = send_command("draw_shape", locals())

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Drew {shape} at ({x}, {y})"


@mcp.tool()
def krita_get_canvas(filename: str = "canvas.png") -> str:
    """
    Export current canvas to a PNG file and return the path.
    Use this to see your painting progress.

    Args:
        filename: Output filename (saved to configured output directory)
    """
    # Extended timeout — canvas export can take a while on large canvases
    result = send_command("get_canvas", {"filename": filename}, timeout=125.0)

    if "error" in result:
        return f"Error: {result['error']}"

    path = result.get("path", "")
    return f"Canvas saved to: {path}"


@mcp.tool()
def krita_undo() -> str:
    """Undo a Krita history step. Direct raster writes and layer reordering have no such step."""
    result = send_command("undo", {})

    if "error" in result:
        return f"Error: {result['error']}"
    return "Undone"


@mcp.tool()
def krita_redo() -> str:
    """Redo a previously undone Krita history step."""
    result = send_command("redo", {})

    if "error" in result:
        return f"Error: {result['error']}"
    return "Redone"


@mcp.tool()
def krita_clear(color: str = "#1a1a2e", layer_id: Optional[str] = None,
                erase: bool = False) -> str:
    """
    Fill the target paint layer with a solid color, respecting the selection.

    Args:
        color: Color to fill canvas with (default dark blue)
        layer_id: Target paint layer ID. Defaults to active.
        erase: Clear pixels to transparency instead of painting a solid color.
    """
    result = send_command("clear", locals())

    if "error" in result:
        return f"Error: {result['error']}"
    return "Paint area erased" if erase else f"Paint area filled with {color}"


@mcp.tool()
def krita_save(path: str) -> str:
    """
    Save the current canvas to a specific file path.

    Args:
        path: Full file path to save to (e.g., "C:/art/my_painting.png")
    """
    # Extended timeout — saving large files can take a while
    result = send_command("save", {"path": path}, timeout=125.0)

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Saved to {path}"


@mcp.tool()
def krita_get_color_at(x: int, y: int, layer_id: Optional[str] = None) -> str:
    """
    Sample the color at a specific pixel (eyedropper).

    Args:
        x: X coordinate
        y: Y coordinate
        layer_id: Read a layer projection by ID. Defaults to the entire canvas.
    """
    result = send_command("get_color_at", locals())

    if "error" in result:
        return f"Error: {result['error']}"
    return f"Color at ({x}, {y}): {result.get('color', 'unknown')} (R:{result.get('r')}, G:{result.get('g')}, B:{result.get('b')} A:{result.get('a')})"


@mcp.tool()
def krita_list_brushes(filter: str = "", limit: int = 20) -> str:
    """
    List available brush presets.

    Args:
        filter: Filter brushes by name (partial match)
        limit: Maximum number to return
    """
    result = send_command("list_brushes", {"filter": filter, "limit": limit})

    if "error" in result:
        return f"Error: {result['error']}"

    brushes = result.get("brushes", [])
    if not brushes:
        return "No brushes found matching filter"

    return f"Available brushes ({len(brushes)}):\n" + "\n".join(f"  - {b}" for b in brushes)


@mcp.tool()
def krita_open_file(path: str) -> str:
    """
    Open an existing file in Krita (.kra, .png, .jpg, etc).

    Args:
        path: Full file path to open (e.g., "C:/art/my_painting.kra")
    """
    result = send_command("open_file", {"path": path}, timeout=125.0)

    if "error" in result:
        return f"Error: {result['error']}"

    return f"Opened: {result.get('name', 'unknown')} ({result.get('width')}x{result.get('height')})"


@mcp.tool()
def krita_list_layers(group_id: Optional[str] = None, recursive: bool = False) -> str:
    """
    List layers from top to bottom, including their IDs, names and types.

    Args:
        group_id: ID of a grouplayer to inspect. Omit for top-level layers.
        recursive: Include nested group children. Bounds are [x, y, width, height].
    """
    result = send_command("list_layers", {"group_id": group_id, "recursive": recursive})
    if "error" in result:
        return f"Error: {result['error']}"
    return json.dumps(result["layers"], ensure_ascii=False)


@mcp.tool()
def krita_import_layer(
    path: str,
    name: Optional[str] = None,
    x: int = 0,
    y: int = 0,
    group_id: Optional[str] = None
) -> str:
    """
    Import an image at its original size as a new active paint layer.
    Layered files are flattened to their visible composite.

    Args:
        path: Absolute image path on the machine running Krita.
        name: Layer name. Defaults to the file name without its extension.
        x: Left edge in canvas pixels.
        y: Top edge in canvas pixels.
        group_id: Add at the top of this group. Omit for the top of the document.
    """
    result = send_command("import_layer", {
        "path": path, "name": name, "x": x, "y": y, "group_id": group_id
    }, timeout=125.0)
    if "error" in result:
        return f"Error: {result['error']}"
    return (f"Imported layer {result['name']} (ID: {result['id']}, "
            f"{result['width']}x{result['height']}) at ({x}, {y})")


@mcp.tool()
def krita_reorder_layers(layer_ids: list[str], group_id: Optional[str] = None) -> str:
    """
    Reorder sibling layers in the active document, preserving group contents.
    Krita does not record this operation in its undo history. To restore the
    previous order, call this tool again with the returned arguments.

    Args:
        layer_ids: Every ID returned by krita_list_layers for this group exactly
            once, in the desired order from top to bottom.
        group_id: ID of the group to reorder. Omit for top-level layers.
    """
    result = send_command("reorder_layers", {
        "layer_ids": layer_ids,
        "group_id": group_id
    }, timeout=125.0)
    if "error" in result:
        return f"Error: {result['error']}"
    previous = result["previous_layer_ids"]
    if previous == layer_ids:
        return "Layer order unchanged"
    restore = {"layer_ids": previous, "group_id": group_id}
    return (f"Reordered {len(layer_ids)} layers. "
            f"To restore, call krita_reorder_layers with {json.dumps(restore)}")


def _edit(action, **params):
    """Return structured tool data, including IDs suitable for the next call."""
    result = send_command(action, {k: v for k, v in params.items() if v is not None})
    if "error" in result:
        raise ToolError(result["error"])
    return result


@mcp.tool()
def krita_document_info() -> dict:
    """Inspect the active document, size, color space, active node and supported blend modes."""
    return _edit("document_info")


@mcp.tool()
def krita_create_layer(name: str, kind: Literal["paint", "group", "vector"] = "paint",
                       group_id: Optional[str] = None, activate: bool = True) -> dict:
    """Create a layer at the top of a group or the document root and return its ID.
    Create a paint layer for pixel drawing. Use a group ID to nest layers.
    """
    return _edit("create_layer", **locals())


@mcp.tool()
def krita_set_active_layer(layer_id: str) -> dict:
    """Select a layer by its ID from krita_list_layers for subsequent painting."""
    return _edit("set_active_layer", **locals())


@mcp.tool()
def krita_update_layer(layer_id: str, name: Optional[str] = None, visible: Optional[bool] = None,
                       opacity: Optional[float] = None, blend_mode: Optional[str] = None,
                       locked: Optional[bool] = None, alpha_locked: Optional[bool] = None,
                       inherit_alpha: Optional[bool] = None) -> dict:
    """Change only specified properties. Opacity ranges from 0 to 1.
    Use krita_document_info for blend modes. Alpha locking is for paint layers.
    """
    return _edit("update_layer", **locals())


@mcp.tool()
def krita_duplicate_layer(layer_id: str, name: Optional[str] = None,
                          activate: bool = True) -> dict:
    """Duplicate a layer and its children directly above the original."""
    return _edit("duplicate_layer", **locals())


@mcp.tool()
def krita_move_layer(layer_id: str, index: int, group_id: Optional[str] = None) -> dict:
    """Move a layer to a final zero-based position (0 = top) in a group or at root.
    Omitting group_id targets the document root. Returns arguments to restore the move.
    """
    return _edit("move_layer", **locals())


@mcp.tool()
def krita_merge_down(layer_id: str) -> dict:
    """Merge two adjacent visible paint layers into one and return the resulting layer."""
    return _edit("merge_down", **locals())


@mcp.tool()
def krita_delete_layer(layer_id: str) -> dict:
    """Remove a layer and all its descendants. Requires an explicit layer ID."""
    return _edit("delete_layer", **locals())


@mcp.tool()
def krita_get_selection(x: Optional[int] = None, y: Optional[int] = None) -> dict:
    """Get selection bounds [x, y, width, height] and optional coverage at a pixel (0..255)."""
    return _edit("get_selection", **locals())


@mcp.tool()
def krita_select(
    shape: Literal["rectangle", "ellipse", "polygon", "alpha", "all"],
    x: int = 0, y: int = 0, width: int = 0, height: int = 0,
    points: Optional[list[list[float]]] = None, layer_id: Optional[str] = None,
    mode: Literal["replace", "add", "subtract", "intersect", "xor"] = "replace",
    feather: int = 0,
) -> dict:
    """Create or combine a native selection. Rectangle and ellipse use a bounding box.
    Polygon takes three or more [x, y] points. Alpha uses a layer's projected alpha channel
    after masks and before the layer's opacity slider.
    Feather is in pixels. Painting tools respect the resulting selection.
    """
    return _edit("select", **locals())


@mcp.tool()
def krita_modify_selection(
    operation: Literal["clear", "invert", "grow", "shrink", "feather", "smooth", "border", "move"],
    radius: int = 1, dx: int = 0, dy: int = 0,
) -> dict:
    """Edit the selection. Radius is 1..512 pixels. Move uses relative offsets.
    Clear deselects the canvas without removing artwork.
    """
    return _edit("modify_selection", **locals())


@mcp.tool()
def krita_fill_selection(color: str = "#000000", layer_id: Optional[str] = None,
                         opacity: float = 1.0, erase: bool = False) -> dict:
    """Fill or erase selected pixels of an RGBA 8-bit paint layer. Requires a selection.
    Use erase=True for transparency. Opacity is 0..1. Honors soft selection edges.
    """
    return _edit("fill_selection", **locals())


@mcp.tool()
def krita_selection_to_layer(layer_id: Optional[str] = None, name: Optional[str] = None,
                             cut: bool = False, projected: bool = False) -> dict:
    """Copy selected pixels into a new active layer above the source at the same coordinates.
    By default copy raw RGBA 8-bit paint pixels. Set cut=True to also erase the originals.
    Use projected=True to copy a group's composite or a layer after masks and transforms.
    Projected copies cannot be cut. A transform can target the new layer.
    """
    return _edit("selection_to_layer", **locals())


@mcp.tool()
def krita_list_masks(layer_id: Optional[str] = None) -> dict:
    """List transparency, filter, selection and transform masks on one layer, top first."""
    return _edit("list_masks", **locals())


@mcp.tool()
def krita_get_mask(mask_id: str, x: Optional[int] = None, y: Optional[int] = None) -> dict:
    """Read mask properties and optionally a grayscale value at (x, y), from 0 to 255.
    Transform masks have geometry instead of grayscale pixels. Omit x and y for them.
    """
    return _edit("get_mask", **locals())


@mcp.tool()
def krita_create_mask(
    kind: Literal["transparency", "selection", "filter"] = "transparency",
    layer_id: Optional[str] = None, name: Optional[str] = None,
    source: Literal["white", "black", "selection", "alpha"] = "white",
    effect: Optional[Literal["blur", "invert", "desaturate", "hsl"]] = None,
    settings: Optional[dict[str, float]] = None,
) -> dict:
    """Attach a native mask to a layer. White reveals or applies, black hides or bypasses.
    Use kind=selection and source=selection to save a reusable copy of the current selection.
    Filter masks require effect. Blur takes radius 0.1..250. HSL takes hue -180..180,
    saturation and lightness -100..100. Invert and desaturate take no settings.
    Use krita_transform_layer to create an editable transform mask.
    """
    return _edit("create_mask", **locals())


@mcp.tool()
def krita_update_mask(
    mask_id: str, name: Optional[str] = None, visible: Optional[bool] = None,
    locked: Optional[bool] = None,
    effect: Optional[Literal["blur", "invert", "desaturate", "hsl"]] = None,
    settings: Optional[dict[str, float]] = None,
) -> dict:
    """Rename, lock, unlock or toggle a mask. Set effect to replace the filter configuration.
    Use the same effect and settings keys as krita_create_mask. Pixel coverage is preserved.
    """
    return _edit("update_mask", **locals())


@mcp.tool()
def krita_edit_mask(
    mask_id: str, operation: Literal["fill", "invert", "brush", "replace_from_selection"],
    value: int = 255, points: Optional[list[list[float]]] = None, size: float = 20,
    hardness: float = 0.5, opacity: float = 1.0, respect_selection: bool = True,
) -> dict:
    """Paint a transparency, selection or filter mask with gray values 0..255.
    This writes pixels directly. Save a copy first if you need to revert the edit.
    Brush takes [x,y] points, diameter in pixels and hardness 0..1. Opacity is 0..1.
    Fill, invert and brush respect the current selection by default. Set respect_selection
    to false to ignore it. Replace_from_selection replaces coverage across the whole canvas.
    """
    return _edit("edit_mask", **locals())


@mcp.tool()
def krita_mask_to_selection(
    mask_id: str, mode: Literal["replace", "add", "subtract", "intersect", "xor"] = "replace",
    invert: bool = False,
) -> dict:
    """Load a grayscale mask as the active selection, preserving soft edges."""
    return _edit("mask_to_selection", **locals())


@mcp.tool()
def krita_delete_mask(mask_id: str) -> dict:
    """Remove one mask by ID. The parent layer and its original pixels are kept."""
    return _edit("delete_mask", **locals())


@mcp.tool()
def krita_transform_layer(
    layer_id: Optional[str] = None, mask_id: Optional[str] = None, name: Optional[str] = None,
    dx: float = 0, dy: float = 0, scale_x: float = 1, scale_y: float = 1,
    rotation: float = 0, shear_x: float = 0, shear_y: float = 0,
    pivot_x: Optional[float] = None, pivot_y: Optional[float] = None,
    corners: Optional[list[list[float]]] = None,
    interpolation: Literal["Bicubic", "Bilinear", "NearestNeighbor", "Lanczos3"] = "Bicubic",
) -> dict:
    """Transform an entire layer non-destructively using a native transform mask.
    By default creates a new mask. Pass its ID as mask_id to replace its entire transform
    with absolute parameters. Read parameters using krita_get_mask and reuse them for edits.
    Scale factors can be negative to mirror. Shears are factors, rotation is clockwise degrees,
    dx/dy are pixels. Pivot defaults to the original layer bounds center. Alternatively, use only
    corners for perspective: destination [x,y] pairs in top-left, top-right, bottom-right,
    bottom-left order. Use krita_selection_to_layer first to transform only selected pixels.
    """
    return _edit("transform_layer", **locals())


if __name__ == "__main__":
    mcp.run()
