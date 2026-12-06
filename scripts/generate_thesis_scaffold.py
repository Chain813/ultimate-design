"""Generate a generic urban planning graduation thesis folder & document scaffold.

Reads optional personal metadata from `config/student_info.json` (falling back
to `config/student_info.example.json`) and generates:
  1. `00_图册目录_A3.md` — standard 6-part A3 urban design atlas TOC mapped to UltimateDESIGN stages
  2. `01_毕业设计说明书骨架.docx` — formatted 6-chapter Word thesis outline with cover table
  3. `README_成果整理说明.md` — clean deliverable directory conventions
  4. Five numbered deliverable folders (`01_原始数据` .. `05_说明书与答辩`)

Usage:
    python scripts/generate_thesis_scaffold.py --city 南京市 --site 老门东历史地段 --out-dir output/thesis_scaffold
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

DEFAULT_STUDENT_INFO = {
    "student_name": "（请填写姓名）",
    "student_id": "（请填写学号）",
    "school": "（请填写学校与学院）",
    "major": "城乡规划",
    "advisor": "（请填写指导教师）",
    "course_name": "城乡规划毕业设计",
}

SUBFOLDERS = [
    "01_原始数据_GIS与调研",
    "02_现状诊断与分析图纸",
    "03_CAD总图与三维模型",
    "04_AIGC渲染与展板图册",
    "05_说明书导则与答辩PPT",
]


def load_student_metadata(config_dir: Path | None = None) -> dict[str, str]:
    """Load student metadata from config/student_info.json with safe fallback to example template."""
    cfg_root = config_dir or (ROOT_DIR / "config")
    merged = dict(DEFAULT_STUDENT_INFO)
    for fname in ("student_info.example.json", "student_info.json"):
        candidate = cfg_root / fname
        if candidate.exists():
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(v, str) and v.strip():
                            merged[k] = v.strip()
            except Exception:
                pass
    return merged


def build_atlas_toc_markdown(city: str, site: str, meta: dict[str, str]) -> str:
    """Build a generic, reusable A3 urban design atlas table of contents."""
    title = f"{city}{site}更新规划与城市设计"
    return f"""# {title} · A3 成果图册目录骨架

- **设计课题**：{title}
- **学生姓名**：{meta["student_name"]}（{meta["student_id"]}）
- **院校专业**：{meta["school"]} · {meta["major"]}
- **指导教师**：{meta["advisor"]}
- **生成日期**：{date.today().isoformat()}

---

## 第一篇 · 项目概况与上位解读（对应 Stage 00–02）
| 图号 | 图纸名称 | 建议比例 / 版式 | 平台数据来源 |
|---|---|---|---|
| A-01 | 封面与项目区位关系图 | A3 横版 | 城市/片区边界 GeoJSON |
| A-02 | 上位规划与法定管控约束解读 | A3 横版 | 工作台 1 策略语义萃取 + RAG 法规库 |
| A-03 | 历史沿革与现场调研点位分布 | A3 横版 | 现场调研照片 / 街景采样点位 |

## 第二篇 · 现状全息诊断与问题研判（对应 Stage 03–05）
| 图号 | 图纸名称 | 建议比例 / 版式 | 平台数据来源 |
|---|---|---|---|
| B-01 | 用地现状与建筑高度肌理分析 | 1:2000 | 工作台 1 3D 现状全息底座 |
| B-02 | 交通可达性、空间句法与 POI 活力热力 | 1:2000 | 工作台 1 空间句法 + POI 叠加 |
| B-03 | 街景感知品质（GVI / SVF）与问题雷达 | A3 横版 | 工作台 1 街景指标与地块雷达 |
| B-04 | AHP-MPI 更新潜力综合评估与问题清单 | 1:2000 | 工作台 1 MPI 排行与诊断报告 |

## 第三篇 · 目标定位与多主体博弈策略（对应 Stage 06–07）
| 图号 | 图纸名称 | 建议比例 / 版式 | 平台数据来源 |
|---|---|---|---|
| C-01 | 国内外同类案例对标与经验转译 | A3 横版 | 工作台 2 案例对标模块 |
| C-02 | 多主体（居民/运营/规划）利益博弈与共识雷达 | A3 横版 | 工作台 2 多智能体博弈议事厅 |
| C-03 | 问题—目标—策略对应矩阵 | A3 横版 | 工作台 2 策略矩阵导出 |

## 第四篇 · 总体城市设计与专项系统（对应 Stage 08–09）
| 图号 | 图纸名称 | 建议比例 / 版式 | 平台数据来源 |
|---|---|---|---|
| D-01 | 总体空间结构规划图 | 1:2000 | 工作台 2 空间结构推演 |
| D-02 | 总体设计平面图与用地平衡表 | 1:1000 | 工作台 3 AutoCAD DXF 导出底图深化 |
| D-03 | 道路交通与慢行微循环系统图 | 1:2000 | 工作台 3 Stage 09 交通专项 |
| D-04 | 公共开放空间与绿道网络图 | 1:2000 | 工作台 3 Stage 09 公共空间专项 |
| D-05 | 建筑高度分区、视线通廊与天际线分析 | 1:2000 | 工作台 1 体块推演与日照包络 |

## 第五篇 · 重点地段深化与场景表达（对应 Stage 10 / 15）
| 图号 | 图纸名称 | 建议比例 / 版式 | 平台数据来源 |
|---|---|---|---|
| E-01 | 重点更新单元总平面与功能业态落位 | 1:500 | 工作台 2 重点地块深化 |
| E-02 | 典型街道剖面与立面风貌指引 | 1:200 | CAD 深化绘制 |
| E-03 | 核心节点 Before/After 场景更新对比 | A3 横版 | 工作台 2 AIGC / ControlNet 推演 |
| E-04 | 全区鸟瞰与核心公共空间透视表现 | A3 跨页 | 三维模型（Rhino/SU）+ 渲染后期 |

## 第六篇 · 实施路径与法定城市设计导则（对应 Stage 11–13）
| 图号 | 图纸名称 | 建议比例 / 版式 | 平台数据来源 |
|---|---|---|---|
| F-01 | 留改拆分类与近中远期分期实施图 | 1:2000 | 工作台 3 Stage 11 实施路径 |
| F-02 | 地块控制性图则（容积率/密度/限高/退界） | 1:1000 | 工作台 3 Stage 12 法定导则 |
| F-03 | 经济技术指标汇总表与图册封底 | A3 横版 | 工作台 3 Stage 13 工程汇交 |
"""


def build_readme_markdown(city: str, site: str) -> str:
    lines = [
        f"# {city}{site} · 毕业设计成果目录整理说明",
        "",
        "本目录由 `scripts/generate_thesis_scaffold.py` 自动生成，建议按以下结构归档全周期成果：",
        "",
    ]
    descriptions = {
        "01_原始数据_GIS与调研": "存放研究边界 GeoJSON、建筑/路网/POI 数据、现场踏勘照片与访谈记录。",
        "02_现状诊断与分析图纸": "存放平台导出的 MPI CSV 排行榜、雷达图、空间句法与现状诊断底图。",
        "03_CAD总图与三维模型": "存放平台 Stage 13 导出的 AutoCAD 2000 DXF 底图、深化 DWG 与 Rhino/SU 模型。",
        "04_AIGC渲染与展板图册": "存放 Stage 15 生成的 Before/After 推演图、高分辨率渲染图、A3 图册与 A0 展板源文件。",
        "05_说明书导则与答辩PPT": "存放毕业设计说明书（基于 `01_毕业设计说明书骨架.docx` 完善）、Stage 12 导则 Word 与答辩 PPT。",
    }
    for folder in SUBFOLDERS:
        lines.append(f"- `{folder}/`：{descriptions[folder]}")
    lines.extend(
        [
            "",
            "> 提示：提交论文或图册前，请核对所有 AI 辅助生成文本的规划专业术语、本地规范条款及数据引用来源（详见 `docs/handover/THESIS_GUIDE.md`）。",
            "",
        ]
    )
    return "\n".join(lines)


def write_thesis_docx(out_path: Path, city: str, site: str, meta: dict[str, str]) -> None:
    """Write a clean, formatted 6-chapter Word graduation thesis skeleton."""
    from docx import Document

    doc = Document()
    title = f"{city}{site}更新规划与城市设计说明书"
    doc.add_heading(title, level=0)
    doc.add_paragraph("（城乡规划毕业设计说明书骨架 · 基于 UltimateDESIGN 辅助编制）")

    # Cover metadata table
    table = doc.add_table(rows=6, cols=2)
    rows_data = [
        ("课题名称", title),
        ("学生姓名", meta["student_name"]),
        ("学号", meta["student_id"]),
        ("学院与专业", f"{meta['school']} · {meta['major']}"),
        ("指导教师", meta["advisor"]),
        ("编制日期", date.today().isoformat()),
    ]
    for row_idx, (label, val) in enumerate(rows_data):
        table.cell(row_idx, 0).text = label
        table.cell(row_idx, 1).text = val

    doc.add_heading("摘要 / Abstract", level=1)
    doc.add_paragraph("【请在此补充 300–500 字中文摘要：研究背景、基地核心问题、量化诊断与多方博弈方法、规划设计核心策略与预期实施成效。】")
    doc.add_paragraph("关键词：城市更新；城市设计；多源空间数据；微更新；空间治理")

    chapters = [
        (
            "第一章 绪论与基地概况",
            [
                "1.1 研究背景与选题意义",
                "1.2 基地位置、研究范围与上位规划要求（衔接 Stage 00–02）",
                "1.3 技术路线与研究框架",
            ],
        ),
        (
            "第二章 现状多源数据诊断与问题研判",
            [
                "2.1 用地结构、建筑高度与历史肌理分析",
                "2.2 交通网络、空间句法与 POI 活力特征",
                "2.3 街景感知品质（GVI/SVF）与现场调研总结",
                "2.4 基于 AHP-MPI 的更新潜力评估与核心问题清单（衔接 Stage 04–05）",
            ],
        ),
        (
            "第三章 目标定位与多主体博弈策略",
            [
                "3.1 同类更新案例对标与经验转译",
                "3.2 总体设计愿景、目标体系与功能定位",
                "3.3 居民—运营商—规划师多主体协商与策略矩阵（衔接 Stage 06–07）",
            ],
        ),
        (
            "第四章 总体城市设计与专项系统规划",
            [
                "4.1 总体空间结构与用地布局优化（衔接 Stage 08）",
                "4.2 道路交通与慢行微循环系统",
                "4.3 公共开放空间、绿地系统与微气候优化",
                "4.4 建筑形态、高度分区、天际线与历史风貌控制（衔接 Stage 09）",
            ],
        ),
        (
            "第五章 重点更新单元深化与场景营造",
            [
                "5.1 重点地块选择依据与控规指标校核",
                "5.2 节点空间布局、业态策划与人群画像",
                "5.3 典型街道与节点更新前后（Before/After）风貌意向（衔接 Stage 10 / 15）",
            ],
        ),
        (
            "第六章 实施路径与城市设计导则",
            [
                "6.1 留改拆分类与近中远期分期建设计划（衔接 Stage 11）",
                "6.2 刚性与弹性管控导则条文摘要（衔接 Stage 12 Word 导出）",
                "6.3 资金平衡思路、社区参与治理机制与研究展望",
            ],
        ),
    ]

    for ch_title, sections in chapters:
        doc.add_heading(ch_title, level=1)
        for sec in sections:
            doc.add_heading(sec, level=2)
            doc.add_paragraph("【请结合平台分析数据、导出的 DXF/图集与现场调研材料补充本节正文，并注明图表编号与规范依据。】")

    doc.add_heading("参考文献", level=1)
    doc.add_paragraph("【请按学校毕业设计规范（GB/T 7714-2015）补充所引用的国家规范、地方条例及学术文献，可参阅 docs/handover/REFERENCES.md。】")

    doc.save(str(out_path))


def generate_thesis_scaffold(
    city: str,
    site: str,
    out_dir: Path,
    config_dir: Path | None = None,
) -> dict[str, Path]:
    """Generate the complete thesis directory scaffold and return created file paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for folder in SUBFOLDERS:
        (out_dir / folder).mkdir(parents=True, exist_ok=True)

    meta = load_student_metadata(config_dir=config_dir)
    toc_path = out_dir / "00_图册目录_A3.md"
    docx_path = out_dir / "01_毕业设计说明书骨架.docx"
    readme_path = out_dir / "README_成果整理说明.md"

    toc_path.write_text(build_atlas_toc_markdown(city, site, meta), encoding="utf-8")
    write_thesis_docx(docx_path, city, site, meta)
    readme_path.write_text(build_readme_markdown(city, site), encoding="utf-8")

    return {
        "out_dir": out_dir,
        "toc": toc_path,
        "docx": docx_path,
        "readme": readme_path,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a generic graduation thesis folder & document scaffold.")
    parser.add_argument("--city", default="示例城市", help="Target city name, e.g. 南京市")
    parser.add_argument("--site", default="历史文化街区更新单元", help="Target site name, e.g. 老门东历史地段")
    parser.add_argument(
        "--out-dir",
        default=str(ROOT_DIR / "output" / "thesis_scaffold"),
        help="Destination directory for generated scaffold",
    )
    args = parser.parse_args(argv)

    created = generate_thesis_scaffold(args.city.strip(), args.site.strip(), Path(args.out_dir))
    print(f"[OK] Graduation thesis scaffold generated at: {created['out_dir']}")
    print(f"  - Atlas TOC : {created['toc'].name}")
    print(f"  - Thesis Doc: {created['docx'].name}")
    print(f"  - Guide     : {created['readme'].name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
