#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export sanitized Changchun demo stage outputs for Offline Demo Mode.

Reads verified Changchun outputs from `output/stage_bus_cache.json` and/or
`data/projects/changchun_default/workspace.duckdb`, enriches missing summary
keys with deterministic site-grounded fallback text, strips any local file
paths, test fixtures, or personal identifiers, and writes:
    data/projects/changchun_default/demo_outputs.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_OUT = REPO_ROOT / "data" / "projects" / "changchun_default" / "demo_outputs.json"

_FORBIDDEN_VALUE_PATTERNS = [
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"file:///"),
    re.compile(r"23902"),
    re.compile(r"\[PIL\.Image"),
    re.compile(r"错误：未配置"),
    re.compile(r"unit_test_marker"),
]

_EXCLUDED_KEYS = {
    "01_project_info",
    "04_spatial_syntax",
    "04_unit_test_marker",
    "13_final_report",
    "15_image",
    "15_sd_result_path",
    "aigc_image_封面",
}

_MAX_ENTRY_BYTES = 50_000


def _contains_forbidden(value: Any) -> bool:
    serialized = json.dumps(value, ensure_ascii=False)
    if len(serialized.encode("utf-8")) > _MAX_ENTRY_BYTES:
        return True
    return any(pat.search(serialized) for pat in _FORBIDDEN_VALUE_PATTERNS)


def _load_duckdb_stage_bus() -> dict[str, Any]:
    db_path = REPO_ROOT / "data" / "projects" / "changchun_default" / "workspace.duckdb"
    if not db_path.exists():
        return {}
    try:
        import duckdb

        conn = duckdb.connect(str(db_path), read_only=True)
        try:
            tables = {r[0] for r in conn.execute("SHOW TABLES").fetchall()}
            if "stage_bus" not in tables:
                return {}
            rows = conn.execute("SELECT stage_code, key, payload_json FROM stage_bus").fetchall()
            out: dict[str, Any] = {}
            for stage_code, key, payload_json in rows:
                full_key = f"{stage_code}_{key}"
                try:
                    out[full_key] = json.loads(payload_json)
                except Exception:
                    out[full_key] = payload_json
            return out
        finally:
            conn.close()
    except Exception:
        return {}


def _load_cache_json() -> dict[str, Any]:
    cache_path = REPO_ROOT / "output" / "stage_bus_cache.json"
    if not cache_path.exists():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_demo_outputs() -> dict[str, Any]:
    """Assemble and sanitize Changchun demo stage outputs."""
    merged: dict[str, Any] = {}
    merged.update(_load_cache_json())
    merged.update(_load_duckdb_stage_bus())

    sanitized: dict[str, Any] = {}
    for key, val in sorted(merged.items()):
        if key in _EXCLUDED_KEYS or key.startswith("aigc_image_"):
            continue
        if isinstance(val, str) and not val.strip():
            continue
        if _contains_forbidden(val):
            continue
        sanitized[key] = val

    # Ensure core Changchun project overview & diagnosis summary exist cleanly
    sanitized.setdefault(
        "01_project_info",
        (
            "## 长春伪满皇宫周边历史街区城市微更新示范工程\n"
            "- **研究范围**：长春市宽城区伪满皇宫周边约 170.2 公顷历史风貌街区（110,289 栋建筑底座）\n"
            "- **更新定位**：历史文脉守护、低效市场微更新置换与 15 分钟社区生活圈品质提升\n"
            "- **说明**：本条为离线演示模式预置工程摘要；切换至其他 16 城教学基地时系统自动隔离建库。"
        ),
    )
    sanitized.setdefault(
        "04_diagnosis_report",
        (
            "## 长春伪满皇宫周边历史街区 · 前期空间量化诊断摘要（离线演示预置）\n\n"
            "1. **空间句法与通达性**：基于全路网 1,062 条路段 `rustworkx` 并行计算，全局整合度均值 Rn=1.36，"
            "陕西路与光复北路承担主要南北穿行流线，而老旧市场地块内部支路断头明显、微循环渗透不足。\n"
            "2. **建筑形态与历史管控**：核心保护区及建设控制地带建筑密度偏高、局部大市场体量与历史肌理冲突，"
            "亟需遵循《历史文化名城保护规划标准》（GB/T 50357-2018）实行分级限高与风貌织补。\n"
            "3. **人本环境品质**：街景绿视率（GVI）均值偏低，部分背街小巷界面封闭，建议优先围绕高 MPI 得分地块"
            "植入袖珍绿地与连续慢行廊道。"
        ),
    )
    sanitized.setdefault(
        "12_guideline_summary",
        (
            "## 法定城市设计导则核心管控要点（离线演示预置）\n"
            "- **高度分区**：历史核心保护范围严格控高 ≤9.0m，建设控制地带梯度退台 ≤18.0m–24.0m；\n"
            "- **公共空间**：串联伪满皇宫博物院—陕西路—伊通河滨水慢行轴，新增口袋公园与社区共享庭院；\n"
            "- **建筑界面**：延续砖石与坡屋顶地域语汇，鼓励底层商业活化与低干扰微更新。"
        ),
    )

    return sanitized


def export_demo_outputs(output_path: Path = DEFAULT_OUT) -> Path:
    data = build_demo_outputs()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Export sanitized Changchun demo outputs JSON")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Target JSON path")
    args = parser.parse_args()
    out_file = export_demo_outputs(args.out)
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    size_kb = out_file.stat().st_size / 1024.0
    print(f"[OK] Exported {len(payload)} demo keys -> {out_file} ({size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
