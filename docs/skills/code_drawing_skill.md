# 从图号到工程成图

[文档中心](../README.md) · [通用制图与排版](generic_code_drawing_skill.md) · [交付检查](../practitioner/DELIVERABLES_STANDARDS.md)

同一个图号可能出现在三个位置。排查问题前，先确定本次操作从哪里取图。

| 入口 | 实现位置 | 使用的数据 |
| --- | --- | --- |
| 工作台「图册导出」 | [AtlasExportView](../../desktop/frontend/src/features/delivery/AtlasExportView.tsx)、[交付路由](../../desktop/backend/routers/delivery_skills.py) | 当前工程、已有静态图或指定成图 |
| 命令行专题制图 | [draw_scope_map.py](../../tools/draw_scope_map.py) 和 [drawings](../../tools/drawings/) | 工具加载的图层、配置、图种对应模块 |
| 批量图册 | [generate_atlas_sheets.py](../../tools/generate_atlas_sheets.py) | 图纸清单、标题、图签和可用素材 |

## 核对自动底图

自建项目渲染 DR-004 或 DR-005 时，把红线来源、修订和当前几何一起核对。空工程、未确认的预设应先补齐或确认范围。来源与几何不一致时重新保存。核实实际 PNG 后再拼框，外部底图另记授权和制图时间。

## 从桌面单图开始排查

1. 查看 `GET /api/v1/delivery/stage13/drawings` 的图号与题名。前端还会使用内置目录。记录选中的 `code`，例如 `dr_005`。
2. 检查 `POST /api/v1/delivery/stage13/render-drawing`。长春工程优先取匹配的静态图，找不到时可能复用研究范围图。自建工程的 `_project_base_map` 仅对 `dr_004` 和 `dr_005` 使用已导入的工程红线。
3. 检查 `POST /api/v1/delivery/stage13/compose-a3` 的 `image_path` 与图号。专题底图应传入本项目已有成图。不要根据列表里出现了图号就推断已经绘制出专题内容。
4. 打开返回的 PNG，逐项检查图名、主题数据、图框和方向。把无框图与带框图并排，确认图例和说明针对同一版本。

## 扩展命令行专题图

以 [dr_004.py](../../tools/drawings/dr_004.py) 为例，阅读 `DRAWING_METADATA`、`draw_map` 和图层覆盖逻辑。其他模块的签名和内置假设可能不同。扩展时先检查以下位置。

- 在 `MAP_TYPE_TO_MODULE` 对齐图种名称与模块。`get_drawing_module` 对部分地块名称转向 `dr_parcel_detail`，未匹配的图种可能回到 `dr_004`。
- 检查模块需要的图层与字段，明确缺失时是否跳过、提示或停止。对非长春项目核对硬编码名、坐标、风玫瑰和文字。
- 在批量图册清单中确认图号、章节、图名、输出和来源。批量工具接收位置参数筛选图种，例如 `python tools/generate_atlas_sheets.py DR-004`。在副本中先试一张，检查是否会改写 `static/atlas/` 或调用模型。
- 如需桌面支持，另行接入交付路由和前端目录。验证默认工程、自建工程、缺图和输入路径无效四种情况。

## 验收记录

建议每张图保留图号、工程 ID、源数据日期、坐标、绘制范围、模块或底图路径、输出像素、核对人。修改一个关键图层后重复生成，确认图面内容随输入改变。
