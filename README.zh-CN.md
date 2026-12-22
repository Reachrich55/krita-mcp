# Krita MCP 服务器

通过 MCP 客户端操作正在运行的 [Krita](https://krita.org/)。`dev` 分支提供 40 个工具，支持绘画、图层管理、选区操作、蒙版编辑、无损变换和文件导出。

[![English](https://img.shields.io/badge/English-2563EB?style=flat-square)](README.md) [![简体中文](https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-0F766E?style=flat-square)](README.zh-CN.md)

## 安装与连接

Krita 插件在 Qt 主线程上执行绘画和编辑命令。独立运行的 FastMCP 服务端通过标准输入输出与 MCP 客户端通信，再通过本机回环地址向插件发送 JSON 请求。

### 1. 安装 Krita 插件

关闭 Krita。升级前请备份原来的插件，然后把 `krita-plugin/kritamcp/` 整个文件夹和 `krita-plugin/kritamcp.desktop` 一起复制到下列目录。

| 操作系统 | Krita Python 插件目录 |
| --- | --- |
| Windows | `%APPDATA%\krita\pykrita\` |
| Linux | `~/.local/share/krita/pykrita/` |
| macOS | `~/Library/Application Support/krita/pykrita/` |

打开 Krita，在 **设置 → 配置 Krita → Python 插件管理器** 中启用 **Krita MCP Bridge**，然后重启 Krita。

### 2. 安装 MCP 服务端

在仓库根目录创建 Python 虚拟环境并安装依赖。Windows 使用以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Linux 和 macOS 使用以下命令。

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### 3. 配置 MCP 客户端

以下是 Windows 上的 JSON 配置示例。请将 `command` 和 `args` 里的路径换成本机虚拟环境的 Python 和仓库中 `server.py` 的绝对路径。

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

更新时请同步替换插件和服务端。重新连接 MCP 服务后，调用 `krita_health` 检查连接和版本。版本 1.0.0 已在 Windows、Krita 5.3.5、Python 3.12、FastMCP 4.2.10 和 httpx 0.29.0 的组合下验证。

## 常用工作流程

先调用 `krita_document_info` 确认活动文档，再调用 `krita_list_layers` 查找图层 ID。图层名称可能重复，操作时请使用当前文档返回的 ID。坐标以画布左上角为原点，向右、向下为正，单位为像素。边界用 `[x, y, 宽度, 高度]` 表示。

下面每行包含工具名和 JSON 参数。请把示例中的 `GROUP_ID`、`SOURCE_ID`、`CUTOUT_ID`、`TRANSFORM_ID` 和 `MASK_ID` 换成对应步骤返回的实际 ID。

### 创建图层组并调整堆叠位置

```text
krita_list_layers   {"recursive":true}
krita_create_layer  {"name":"人物","kind":"group"}
krita_create_layer  {"name":"上色","group_id":"GROUP_ID"}
krita_update_layer  {"layer_id":"SOURCE_ID","opacity":0.8,"blend_mode":"multiply"}
```

`krita_move_layer` 移动的是图层在列表中的位置，`index=0` 表示最上层。省略 `group_id` 会把图层移到文档顶层。若要移动画布里的图像内容，请使用 `krita_transform_layer`。

### 将选区复制到新图层

```text
krita_select              {"shape":"ellipse","x":40,"y":20,"width":200,"height":140,"feather":3}
krita_selection_to_layer  {"layer_id":"SOURCE_ID","name":"局部副本"}
krita_modify_selection    {"operation":"clear"}
```

默认复制绘画图层的原始像素。`cut=true` 会同时擦除源图层中的选中像素。若要复制应用蒙版或变换后的画面，或复制组内合成结果，请用 `projected=true`。此模式只支持复制。`krita_get_selection` 可以读取指定坐标的选中程度，取值为 0 到 255。

### 自由变换与四点透视

```text
krita_transform_layer  {"layer_id":"CUTOUT_ID","dx":40,"rotation":15}
krita_get_mask         {"mask_id":"TRANSFORM_ID"}
krita_transform_layer  {"mask_id":"TRANSFORM_ID","corners":[[80,40],[330,60],[300,230],[50,210]]}
krita_update_mask      {"mask_id":"TRANSFORM_ID","visible":false}
```

首次调用创建变换蒙版，返回的 `id` 是蒙版 ID。传入 `mask_id` 会用完整的绝对参数替换现有变换，省略它会创建新的蒙版。只想调整一项时，先读取 `parameters`，修改后连同 `mask_id` 一起传回。隐藏或删除变换蒙版即可看到原始像素。

- 正角度表示顺时针旋转，负缩放系数可翻转图像。默认围绕原图层内容的中心变换，也可以指定 `pivot_x` 和 `pivot_y`。`shear_x` 和 `shear_y` 是错切系数。
- 四点透视使用 `corners` 单独指定目标四角，依次对应左上、右上、右下、左下，须组成凸四边形。

### 保存、恢复选区并编辑蒙版

```text
krita_select             {"shape":"alpha","layer_id":"SOURCE_ID"}
krita_create_mask        {"layer_id":"SOURCE_ID","kind":"selection","source":"selection","name":"轮廓"}
krita_modify_selection   {"operation":"clear"}
krita_mask_to_selection  {"mask_id":"MASK_ID"}
```

用 `krita_list_masks` 获取图层上的蒙版 ID。透明度蒙版中白色显示、黑色隐藏，灰度控制可见程度。滤镜蒙版用相同的灰度范围控制滤镜强度。下面的 `MASK_ID` 指新建的透明度蒙版。

```text
krita_create_mask    {"layer_id":"SOURCE_ID","kind":"transparency","source":"white"}
krita_native_stroke  {"mask_id":"MASK_ID","color":"#000000","points":[[35,50],[95,110]],"size":24}
krita_edit_mask      {"mask_id":"MASK_ID","operation":"fill","value":128,"respect_selection":false}
krita_create_mask    {"layer_id":"SOURCE_ID","kind":"filter","effect":"blur","settings":{"radius":5}}
```

`krita_edit_mask` 的填充、反相和画笔操作默认受活动选区约束。`respect_selection=false` 可忽略选区。`replace_from_selection` 会用当前选区替换整个画布范围内的蒙版内容。

## 工具列表

| 工具 | 用途 |
| --- | --- |
| `krita_health` | 检查 Krita 是否连接，查看插件版本 |
| `krita_document_info` | 读取画布尺寸、颜色配置、当前节点和支持的混合模式 |
| `krita_new_canvas` | 新建 8 位 RGBA 画布，背景可用十六进制颜色或 `transparent` |
| `krita_open_file` | 按本机绝对路径打开图片或工程 |
| `krita_save` | 按绝对路径导出文件，使用 `.kra` 保留图层和蒙版 |
| `krita_get_canvas` | 把画布上可见的合成结果导出为 PNG |
| `krita_get_color_at` | 读取画布或指定图层合成后的颜色和透明度 |
| `krita_list_layers` | 按从上到下的顺序列出图层和 ID，可递归列出组内图层 |
| `krita_import_layer` | 把本机图片的可见内容合成为一个新绘画图层 |
| `krita_create_layer` | 创建绘画图层、矢量图层或图层组 |
| `krita_set_active_layer` | 选中图层，作为后续操作的默认目标 |
| `krita_update_layer` | 修改名称、可见性、不透明度、混合模式、锁定、透明度锁定和透明度继承 |
| `krita_duplicate_layer` | 复制图层及其子节点 |
| `krita_move_layer` | 调整单个图层的堆叠位置，或在图层组之间移动 |
| `krita_reorder_layers` | 按指定顺序排列同级图层，每个 ID 须出现一次 |
| `krita_merge_down` | 向下合并相邻的两个可见绘画图层 |
| `krita_delete_layer` | 按 ID 删除图层及其子节点 |
| `krita_get_selection` | 查看选区边界和指定像素的选中程度 |
| `krita_select` | 创建或组合矩形、椭圆、多边形、图层不透明区域或全画布选区 |
| `krita_modify_selection` | 移动、扩张、收缩、羽化、平滑、提取边界、反选或取消选区 |
| `krita_fill_selection` | 按指定不透明度填充或擦除选区内的像素 |
| `krita_selection_to_layer` | 把选区内的原始像素复制或剪切到新图层，也可复制图层或组的合成结果 |
| `krita_transform_layer` | 创建或调整原生自由变换及四点透视蒙版 |
| `krita_list_masks` | 列出指定图层上的受支持蒙版 |
| `krita_get_mask` | 读取蒙版属性、灰度值或变换参数 |
| `krita_create_mask` | 用白色、黑色、当前选区或图层透明度创建透明度、选区或滤镜蒙版 |
| `krita_update_mask` | 重命名、隐藏或锁定蒙版，调整模糊、反相、去色或 HSL 滤镜 |
| `krita_edit_mask` | 填充、反相、绘制蒙版，或用当前选区替换蒙版内容 |
| `krita_mask_to_selection` | 将蒙版载入为选区，或与当前选区组合 |
| `krita_delete_mask` | 删除蒙版并保留所属图层 |
| `krita_list_brushes` | 按名称搜索已安装的笔刷预设 |
| `krita_set_brush` | 设置笔刷预设、大小和不透明度 |
| `krita_set_color` | 设置前景色 |
| `krita_native_stroke` | 用 Krita 当前笔刷在绘画图层或灰度蒙版上绘制，支持原生撤销 |
| `krita_stroke` | 按指定压感和硬度直接绘制像素笔画 |
| `krita_fill` | 以给定位置为圆心绘制实心圆 |
| `krita_draw_shape` | 绘制矩形、椭圆或直线，可指定描边 |
| `krita_clear` | 填充纯色或擦除至透明，支持按选区操作 |
| `krita_undo` / `krita_redo` | 撤销或重做 Krita 历史记录中的一步 |

## 编辑限制与恢复

| 操作 | 限制与恢复方法 |
| --- | --- |
| 像素格式 | 在图层上直接绘制像素、提取选区内容和取色都要求 8 位 RGBA。按透明度创建选区仅支持 8 位或 16 位的 RGB 或灰度图层。 |
| 空选区 | 如果运算结果为空，工具会报错并保留原选区。要取消选区，请调用 `krita_modify_selection` 并传入 `operation="clear"`。 |
| 撤销 | `krita_undo` 会跳过直接写入像素的操作（包括 `krita_edit_mask`），可能撤销更早的编辑。建议先复制图层。如需撤销笔画，请用 `krita_native_stroke` 绘制。 |
| 图层顺序 | 如需还原，请在再次改动图层结构前重新调用原工具。`krita_move_layer` 使用返回的 `restore` 参数，`krita_reorder_layers` 使用回复中给出的还原参数。 |
| 变换蒙版 | 对于带动画的变换蒙版和其他不支持的变换，`krita_get_mask` 返回的 `parameters` 为 `null`。请在 Krita 中编辑这些变换。 |

## 环境变量

| 变量 | 设置位置 | 默认值与作用 |
| --- | --- | --- |
| `KRITA_MCP_PORT` | Krita | 在 `127.0.0.1` 上监听端口 `5678` |
| `KRITA_URL` | MCP 服务端 | `http://127.0.0.1:5678` |
| `KRITA_MCP_OUTPUT_DIR` | Krita | Windows 默认为 `%LOCALAPPDATA%\krita-mcp\canvas`，其他系统默认为 `~/krita-mcp-output` |
| `KRITA_MCP_TOKEN` | 两端 | 默认不设置。在两端设置相同的私密值后，连接需要提供 Bearer 令牌 |

插件接受本机 JSON 请求，能编辑活动文档和写入文件，请仅连接可信客户端。插件超时为 120 秒，客户端请求超时为 125 秒。超时时尚未开始的任务会被取消。若操作已开始，请先检查文档状态，再决定是否重试。

## 许可证

MIT
