# Krita MCP Server

Control a running [Krita](https://krita.org/) desktop from an MCP client. The `dev` branch includes 40 tools for painting, layer management, selections, masks, non-destructive transforms and file export.

[![English](https://img.shields.io/badge/English-2563EB?style=flat-square)](README.md) [![简体中文](https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-0F766E?style=flat-square)](README.zh-CN.md)

## Setup

The Krita extension runs document commands on the Qt main thread. The external FastMCP server communicates over stdio with your client and sends JSON to the extension on loopback.

1. Close Krita. Copy the complete `krita-plugin/kritamcp/` folder and `krita-plugin/kritamcp.desktop` into your Krita Python plugin directory. Preserve a copy of any previous installation.
2. In Krita, open **Settings → Configure Krita → Python Plugin Manager**. Enable **Krita MCP Bridge** and restart Krita.
3. Install the Python dependencies in a virtual environment outside Krita.
4. Configure your MCP client to run `server.py` with that environment's Python executable. Reconnect the client after an upgrade.

| System | Krita Python plugin directory |
| --- | --- |
| Windows | `%APPDATA%\krita\pykrita\` |
| Linux | `~/.local/share/krita/pykrita/` |
| macOS | `~/Library/Application Support/krita/pykrita/` |

Run these commands from the repository root. On Windows use `.venv\Scripts\python.exe` for the second command.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

An example MCP client configuration on Windows follows. Replace both paths with absolute paths on your computer.

```json
{
  "mcpServers": {
    "krita": {
      "command": "C:/tools/krita-mcp/.venv/Scripts/python.exe",
      "args": ["C:/tools/krita-mcp/server.py"],
      "env": {"KRITA_URL": "http://127.0.0.1:5678"}
    }
  }
}
```

Use `krita_health` to check the connection. Version 1.0.0 was exercised on Windows with Krita 5.3.5, Python 3.12, FastMCP 4.2.10 and httpx 0.29.0. The server and the Krita plugin must be updated together.

## Layer and mask workflow

Start with `krita_document_info` and `krita_list_layers`. Use IDs from the current document, especially when names repeat. Positions and sizes are in canvas pixels. The origin is at the upper left. Bounds use `[x, y, width, height]`. Each line below gives a tool name and its JSON arguments.

```text
krita_list_layers         {"recursive":true}
krita_select              {"shape":"ellipse","x":40,"y":20,"width":200,"height":140,"feather":3}
krita_selection_to_layer  {"layer_id":"SOURCE_ID","name":"Cutout"}
krita_modify_selection    {"operation":"clear"}
krita_transform_layer     {"layer_id":"CUTOUT_ID","dx":40,"rotation":15}
krita_update_mask         {"mask_id":"TRANSFORM_ID","visible":false}
```

- Use the returned cutout layer ID for `CUTOUT_ID`. A new transform returns a **mask ID** for `TRANSFORM_ID`. Hiding or removing it reveals the original pixels.
- Passing `mask_id` to `krita_transform_layer` replaces that mask's settings. Read `parameters` with `krita_get_mask` first to retain the other values. Omitting the ID creates another transform mask.
- Scale factors may be negative to flip an axis. Positive angles rotate clockwise around the original content center or an explicit pivot. For perspective, provide only `corners` in top-left, top-right, bottom-right, bottom-left order, forming a convex quadrilateral.
- For a reusable selection, create a mask with `kind="selection"` and `source="selection"`. Restore it with `krita_mask_to_selection`. White means full coverage and black means none.
- A projected copy includes the effects of attached masks. A raw copy reads the paint layer's original pixels. Only raw copies support `cut=true`.

## Tool reference

| Tool | Purpose |
| --- | --- |
| `krita_health` | Check the running plugin and version |
| `krita_document_info` | Read document size, profile, active node and supported blend modes |
| `krita_new_canvas` | Create an RGBA 8-bit document with a hex color or `transparent` background |
| `krita_open_file` | Open an existing local image or project by absolute path |
| `krita_save` | Export to an absolute path, using `.kra` for an editable project |
| `krita_get_canvas` | Export the visible composite as a PNG in the output directory |
| `krita_get_color_at` | Sample the composite or a specified layer projection including alpha |
| `krita_list_layers` | Read layer IDs from top to bottom, optionally including nested groups |
| `krita_import_layer` | Import a local image's visible composite as a new paint layer |
| `krita_create_layer` | Create a paint layer, vector layer or group |
| `krita_set_active_layer` | Choose a layer as the default editing target |
| `krita_update_layer` | Set name, visibility, opacity, blend mode, lock, alpha lock or inherited alpha |
| `krita_duplicate_layer` | Copy a layer with its children |
| `krita_move_layer` | Move one layer to a zero-based stack index at root or inside a group |
| `krita_reorder_layers` | Provide every sibling layer ID exactly once in the desired top-to-bottom order |
| `krita_merge_down` | Merge adjacent visible paint layers |
| `krita_delete_layer` | Remove an explicitly identified layer and its descendants |
| `krita_get_selection` | Inspect the selection bounds and coverage at a pixel |
| `krita_select` | Select a rectangle, ellipse, polygon, layer alpha or the entire canvas |
| `krita_modify_selection` | Move, grow, shrink, feather, smooth, outline, invert or clear a selection |
| `krita_fill_selection` | Fill or erase selected pixels at a specified opacity |
| `krita_selection_to_layer` | Copy or cut raw pixels, or copy a layer or group projection |
| `krita_transform_layer` | Apply or revise a native free transform or four-point perspective mask |
| `krita_list_masks` | List supported masks attached to one layer |
| `krita_get_mask` | Inspect properties, grayscale coverage or transform geometry |
| `krita_create_mask` | Attach a transparency, selection or filter mask from white, black, selection or alpha |
| `krita_update_mask` | Toggle visibility, rename, lock or change a blur, invert, desaturate or HSL filter |
| `krita_edit_mask` | Fill, invert, brush or replace mask pixels from the selection |
| `krita_mask_to_selection` | Restore or combine a mask with the current selection |
| `krita_delete_mask` | Remove a mask while keeping its parent layer |
| `krita_list_brushes` | Search installed preset names |
| `krita_set_brush` | Set a brush preset, size or opacity |
| `krita_set_color` | Set the foreground color |
| `krita_native_stroke` | Use the current Krita brush on a paint layer or grayscale mask with native undo |
| `krita_stroke` | Draw a raster stroke with pressure and hardness controls |
| `krita_fill` | Paint a filled circle centered at a point |
| `krita_draw_shape` | Draw a rectangle, ellipse or line with optional outline |
| `krita_clear` | Paint a solid color or erase to transparency, respecting any active selection |
| `krita_undo` / `krita_redo` | Step through Krita's native history |

## Editing limits and recovery

- Selections support replace, add, subtract, intersect and xor. An empty result leaves the previous selection intact. Use `krita_modify_selection` with `operation="clear"` to deselect.
- Direct raster painting, extracting pixels and the eyedropper require RGBA 8-bit data. Selecting projected alpha supports 8- and 16-bit RGB and grayscale. Alpha is sampled before the layer opacity slider.
- The native brush uses the current Krita preset. The direct raster tools use Qt. Direct pixel writes, including `krita_edit_mask`, have no independent Krita history step. Undo can affect an earlier action. Duplicate a layer or save a separate `.kra` before destructive edits.
- Move and reorder return arguments for restoring the previous arrangement. Reapply those arguments before making further structural changes. Layer stack positions start at 0 at the top.
- The transform editor targets static free and four-point perspective masks. It preserves the underlying layer pixels. Use the Krita UI for animated, mesh, cage and liquify transforms.

## Configuration

| Variable | Set in | Default or behavior |
| --- | --- | --- |
| `KRITA_MCP_PORT` | Krita | `5678` on `127.0.0.1` |
| `KRITA_URL` | MCP server | `http://127.0.0.1:5678` |
| `KRITA_MCP_OUTPUT_DIR` | Krita | `%LOCALAPPDATA%\krita-mcp\canvas` on Windows, otherwise `~/krita-mcp-output` |
| `KRITA_MCP_TOKEN` | Both | Unset by default. Set an identical private value on both sides to require a bearer token |

The bridge accepts local JSON requests and can edit the active document and write files. Use it with trusted clients. Each request has a 120-second bridge timeout and a 125-second client timeout. Pending operations are cancelled on timeout. If an operation is already running, inspect the document before retrying.

## License

MIT
