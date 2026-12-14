"""跨阶段数据总线 —— 统一管理 13 阶段之间的数据传递。

所有阶段产出均存放在 ``st.session_state["stage_bus"]`` 字典中，
键名格式为 ``"{stage_code}_{key}"``。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
from pathlib import Path

from src.config.paths import get_writable_output_dir
from src.config.runtime import resolve_path
from src.core.runtime_adapter import delete_state, get_active_project_id, get_bound_project_id, get_state, runtime_state, set_state

logger = logging.getLogger("ultimateDESIGN")

# Debounce: track last-written hash to avoid redundant disk writes
_last_written_hash: str = ""


def _get_cache_path() -> Path:
    pid = get_active_project_id()
    output_dir = get_writable_output_dir()
    cache_path = (output_dir if pid == "changchun_default" else output_dir / pid) / "stage_bus_cache.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    return cache_path


import time

_last_written_time: float = 0.0

# ═══════════════════════════════════════════════════════════════════
# 长春伪满皇宫空间基础统计默认值（仅限非 AI GIS 空间基底，不含预置 AI 文本）
# ═══════════════════════════════════════════════════════════════════
BASELINE_STAGE_DATA = {
    # ── Stage 04 & 05: 空间 GIS 基底默认值 ──
    "04_target_plot": {
        "name": "长春水产大市场",
        "mpi": 88.5,
        "priority": "P1 优先更新",
        "issues": [
            "冷链外迁导致低效闲置",
            "周边天际线杂乱与文脉割裂",
            "缺乏滨水公共开放空间"
        ]
    },
    "05_target_plot": {
        "name": "长春水产大市场",
        "mpi": 88.5,
        "priority": "P1 优先更新",
        "issues": [
            "冷链外迁导致低效闲置",
            "周边天际线杂乱与文脉割裂",
            "缺乏滨水公共开放空间"
        ]
    },
    "04_poi_count": 342,
    "04_building_count": 719,
    "04_avg_height": 11.2,
    "05_top_plot": "长春水产大市场",
    "05_top_score": 88.5,
    "05_mpi_ranking": [
        {"地块名称": "长春水产大市场", "MPI 得分": 88.5, "空间潜力原分": 0.92, "社会需求原分": 0.95, "环境现状评分": 0.28},
        {"地块名称": "中车老厂区", "MPI 得分": 84.2, "空间潜力原分": 0.89, "社会需求原分": 0.90, "环境现状评分": 0.35},
        {"地块名称": "光复路历史街区", "MPI 得分": 81.6, "空间潜力原分": 0.85, "社会需求原分": 0.88, "环境现状评分": 0.42},
    ],
    "07_target_plot": {
        "name": "长春水产大市场",
        "mpi": 88.5,
        "priority": "P1 优先更新",
        "issues": [
            "冷链外迁导致低效闲置",
            "周边天际线杂乱与文脉割裂",
            "缺乏滨水公共开放空间"
        ]
    },
    "08_landuse_sandbox": {
        "scenario": "居住 45%, 商业 20%, 办公 8%, 绿地 15%, 公共设施 7%, 其他 5%",
        "res_pct": 45, "com_pct": 20, "off_pct": 8, "green_pct": 15, "public_pct": 7, "remain": 5,
        "evaluation": "该方案大幅补足了绿地率缺口（由 2.9% 提升至 15% 以上），提升了商业服务业占比，契合文旅客厅发展定位。"
    },
}


def _save_cache_to_disk(bus_dict: dict):
    global _last_written_hash, _last_written_time
    try:
        now = time.time()
        # Throttling: at most 1 write per second
        if now - _last_written_time < 1.0:
            return
            
        # Clean dict to ensure only JSON-serializable objects are passed
        def _sanitize_for_json(obj, visited=None):
            if visited is None:
                visited = set()

            if isinstance(obj, (str, int, float, bool)) or obj is None:
                return obj

            # Prevent circular references
            obj_id = id(obj)
            if obj_id in visited:
                return "[CircularReference]"

            # PIL.Image representation
            if hasattr(obj, "save") and hasattr(obj, "size"):
                return f"[PIL.Image: {obj.size[0]}x{obj.size[1]}]"

            # GeoDataFrame / DataFrame
            if hasattr(obj, "to_dict") and hasattr(obj, "columns"):
                try:
                    return {
                        "_type": obj.__class__.__name__,
                        "rows": len(obj),
                        "columns": [str(c) for c in obj.columns],
                        "sample": obj.head(2).to_dict(orient="records") if len(obj) > 0 else []
                    }
                except Exception:
                    return f"[{obj.__class__.__name__}: {len(obj)} rows]"

            # Series / numpy array
            if hasattr(obj, "tolist") and callable(obj.tolist):
                try:
                    visited.add(obj_id)
                    res = _sanitize_for_json(obj.tolist(), visited)
                    visited.remove(obj_id)
                    return res
                except Exception:
                    return str(obj)

            # Numpy scalar
            if hasattr(obj, "item") and callable(obj.item):
                try:
                    return obj.item()
                except Exception:
                    pass

            # Path
            if isinstance(obj, Path):
                return str(obj)

            if isinstance(obj, dict):
                visited.add(obj_id)
                res = {str(k): _sanitize_for_json(v, visited) for k, v in obj.items()}
                visited.remove(obj_id)
                return res

            if isinstance(obj, (list, tuple, set)):
                visited.add(obj_id)
                res = [_sanitize_for_json(i, visited) for i in obj]
                visited.remove(obj_id)
                return res

            try:
                json.dumps(obj)
                return obj
            except Exception:
                return str(obj)

        safe_bus = _sanitize_for_json(bus_dict)

        # Debounce: skip write if content hasn't changed
        content_hash = hashlib.md5(json.dumps(safe_bus, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if content_hash == _last_written_hash:
            return
            
        cache_path = _get_cache_path()
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(safe_bus, f, ensure_ascii=False, indent=2)
            
        _last_written_hash = content_hash
        _last_written_time = now
    except Exception as e:
        logger.error(f"Failed to write stage data bus cache: {e}")


def _load_cache_from_disk() -> dict:
    try:
        cache_path = _get_cache_path()
        if cache_path.exists():
            with open(cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception as e:
        logger.warning(f"Failed to load stage data bus cache from disk: {e}")
    return {}


def _bus() -> dict:
    st_mod = sys.modules.get("streamlit")
    st_state = getattr(st_mod, "session_state", None) if st_mod is not None else None
    if isinstance(st_state, dict) and "stage_bus" not in st_state:
        delete_state("stage_bus")
    if "stage_bus" not in runtime_state or not isinstance(get_state("stage_bus"), dict):
        set_state("stage_bus", _load_cache_from_disk())
    return runtime_state["stage_bus"]


def get_stage_bus() -> dict:
    """返回当前活动工程的跨阶段数据总线字典。"""
    return _bus()


def clear_stage_bus() -> None:
    """清空当前活动工程的内存跨阶段数据总线。"""
    set_state("stage_bus", {})


def save_stage_output(stage_code: str, key: str, data):
    """将本阶段的产出存入总线，供下游阶段读取。"""
    bus_dict = _bus()
    bus_dict[f"{stage_code}_{key}"] = data
    set_state("stage_bus", bus_dict)
    project_id = get_active_project_id()
    if project_id != "changchun_default":
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        get_spatial_engine_v2().save_stage_bus_item(stage_code, key, data, project_id)
    else:
        _save_cache_to_disk(bus_dict)


def _is_meaningful(val) -> bool:
    """Safe check for whether val has non-empty content without raising DataFrame truthiness errors."""
    if val is None:
        return False
    if hasattr(val, "empty"):  # pandas DataFrame, GeoDataFrame, Series
        return not bool(val.empty)
    if isinstance(val, (str, list, dict, set, tuple)):
        return len(val) > 0
    return True


def _get_adaptive_baseline_value(full_key: str):
    """根据当前激活的场地上下文动态生成/修饰基准兜底数据，杜绝全平台写死长春/水产/老王。"""
    try:
        from src.config.site import get_site_config, get_site_city, get_site_name, get_landmarks
        s_cfg = get_site_config()
        s_city = get_site_city() or s_cfg.get("city", "当地") or "当地"
        s_name = get_site_name() or s_cfg.get("name", "更新规划单元") or "更新规划单元"
        s_area = s_cfg.get("area_ha", 160)
        landmarks = get_landmarks()
        primary_lm = landmarks[0].get("name") if (landmarks and isinstance(landmarks[0], dict) and landmarks[0].get("name")) else f"{s_name}核心风貌节点"

        raw_val = BASELINE_STAGE_DATA.get(full_key)
        if raw_val is None:
            return None

        # 检查是否为默认的长春基准配置
        is_changchun_default = "伪满" in s_name or "长春" in s_city
        if is_changchun_default:
            return raw_val

        target_name = f"{s_name}重点更新单元"

        # 对非长春自定义场地，进行动态上下文自适应适配
        if isinstance(raw_val, dict):
            if full_key.endswith("target_plot"):
                return {
                    "name": target_name,
                    "mpi": 88.5,
                    "priority": "P1 优先更新",
                    "issues": [
                        "存量功能低效利用与空间衰退",
                        "周边天际线杂乱与文脉界面割裂",
                        "缺乏高品质绿色公共开放空间"
                    ]
                }
            if "07_voting_scores" in full_key:
                return {
                    "👥 居民与使用群体代表": 85.0,
                    "💰 投资与运营开发主体": 82.0,
                    "📐 规划设计与法定义务人": 90.0,
                    "👥 居民代表（老王）": 85.0,
                    "💰 文旅运营商（赵总）": 82.0,
                    "📐 规划师（李工）": 90.0
                }
            if "05_mpi_ranking" in full_key:
                return [
                    {"地块名称": target_name, "MPI 得分": 88.5, "空间潜力原分": 0.92, "社会需求原分": 0.95, "环境现状评分": 0.28},
                    {"地块名称": f"{s_name}存量厂区", "MPI 得分": 84.2, "空间潜力原分": 0.89, "社会需求原分": 0.90, "环境现状评分": 0.35},
                    {"地块名称": f"{s_name}历史街巷", "MPI 得分": 81.6, "空间潜力原分": 0.85, "社会需求原分": 0.88, "环境现状评分": 0.42},
                ]
            return raw_val

        if isinstance(raw_val, str):
            adapted = (
                raw_val.replace("长春水产大市场", target_name)
                .replace("水产大市场", target_name)
                .replace("长春铁北片区", f"{s_city}{s_name}")
                .replace("伪满皇宫", primary_lm)
                .replace("长春伪满皇宫周边街区", f"{s_city}{s_name}")
                .replace("长春市宽城区伪满皇宫周边约160公顷街区", f"{s_city}{s_name}约{s_area}公顷街区")
                .replace("长春站", "交通枢纽")
                .replace("伊通河", "滨水绿道")
                .replace("老王", "原住居民代表")
                .replace("赵总", "投资运营主体")
                .replace("李工", "规划设计专家")
            )
            return adapted
        return raw_val
    except Exception:
        return BASELINE_STAGE_DATA.get(full_key)


def load_demo_outputs() -> dict:
    """Offline pre-baked demo outputs have been permanently removed; always returns {}."""
    return {}


def load_stage_output(stage_code: str, key: str, default=None):
    """从总线读取上游阶段的产出。

    仅对纯 GIS 空间基础指标（如 target_plot / landuse_sandbox）提供自适应默认值，
    绝不注入预置离线 AI 演示文本。
    """
    full_key = f"{stage_code}_{key}"
    bus_dict = _bus()

    # 1. 直接命中当前总线
    if full_key in bus_dict:
        val = bus_dict[full_key]
        if _is_meaningful(val):
            return val

    # 2. 检查跨阶段兼容别名 (如 04 与 05 互通)
    alias_codes = []
    if stage_code == "04":
        alias_codes.append("05")
    elif stage_code == "05":
        alias_codes.append("04")
    elif stage_code == "07":
        alias_codes.extend(["04", "05"])

    for ac in alias_codes:
        alt_key = f"{ac}_{key}"
        if alt_key in bus_dict:
            val = bus_dict[alt_key]
            if _is_meaningful(val):
                return val

    # 3. 如果调用方传递了有实际内容的默认值，返回默认值
    if _is_meaningful(default):
        return default

    if get_bound_project_id() and get_bound_project_id() != "changchun_default":
        return default

    # 4. 仅对非 AI 的空间基底指标提供自适应默认结构
    baseline_val = _get_adaptive_baseline_value(full_key)
    if baseline_val is None:
        for ac in alias_codes:
            baseline_val = _get_adaptive_baseline_value(f"{ac}_{key}")
            if baseline_val is not None:
                break

    if baseline_val is not None:
        return baseline_val

    return default


def stage_ready(stage_code: str, key: str) -> bool:
    """判断指定阶段是否已产出某项数据。"""
    full_key = f"{stage_code}_{key}"
    if full_key in _bus():
        return True
    if stage_code in ("04", "05"):
        alt_code = "05" if stage_code == "04" else "04"
        if f"{alt_code}_{key}" in _bus():
            return True
    return False


def list_completed_stages() -> list[str]:
    """返回当前已有产出的阶段编号列表（去重排序）。"""
    codes = {k.split("_", 1)[0] for k in _bus()}
    return sorted(codes)


def require_upstream(current_stage: str, upstream_stage: str, key: str,
                     friendly_name: str = "") -> bool:
    """检查上游阶段数据是否就绪，未就绪时显示阻断提示。

    Returns True if data is available, False if missing (error shown).
    """
    if stage_ready(upstream_stage, key):
        return True

    import streamlit as st

    stage_name = STAGE_MAP.get(upstream_stage, f"Stage {upstream_stage}")
    data_label = friendly_name or key
    st.error(
        f"⛔ **管线前置依赖缺失**\n\n"
        f"当前阶段 (Stage {current_stage}) 需要来自 **{stage_name}** (Stage {upstream_stage}) "
        f"的 **{data_label}** 数据。\n\n"
        f"请先完成 Stage {upstream_stage} 的量化分析，确保数据总线中存在对应产出后再返回本页面。"
    )
    return False


STAGE_MAP = {
    "00": "数据准备",
    "01": "任务解读",
    "02": "资料收集",
    "03": "现场调研",
    "04": "现状分析",
    "05": "问题诊断",
    "06": "目标定位",
    "07": "设计策略",
    "08": "总体城市设计",
    "09": "专项系统设计",
    "10": "重点地段深化",
    "11": "实施路径",
    "12": "城市设计导则",
    "13": "成果表达",
    "15": "AIGC设计推演"
}

def render_evidence_chain_bar(current_stage: str, required_stages: list[str]):
    """渲染增强型功能胶囊进度条，支持点击跳转页面。"""
    import streamlit as st

    completed = list_completed_stages()
    pills = []
    for idx, code in enumerate(required_stages):
        done = code in completed
        is_current = code == current_stage
        name = STAGE_MAP.get(code, "未知阶段")
        
        import urllib.parse
        page_slug = urllib.parse.quote(name)
        
        cls = "ec-current" if is_current else ("ec-done" if done else "ec-pending")
        
        # 构造 HTML
        label_html = f'<span class="ec-num">{code}</span><span class="ec-divider"></span><span class="ec-name">{name}</span>'
        pill_html = f'<div class="ec-pill {cls}">{label_html}</div>'
        pills.append(pill_html)
        if idx < len(required_stages) - 1:
            pills.append('<span class="ec-arrow">→</span>')

    # 构造完整的 HTML 并压缩
    html_container = (
        f'<div class="evidence-chain evidence-chain-bar">'
        f'<span style="color:#515154; font-weight:600; font-size:13px; margin-right:4px;">🔗 阶段证据链：</span>'
        f'{"".join(pills)}</div>'
    )
    style_html = """
        <style>
        .evidence-chain, .evidence-chain-bar { 
            display: flex; 
            align-items: center; 
            gap: 10px; 
            margin: 16px 0 24px 0; 
            flex-wrap: wrap;
            background: #ffffff;
            border: 1px solid rgba(0, 0, 0, 0.08);
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.03);
            border-radius: 12px;
            padding: 10px 16px;
        }
        .ec-pill { 
            display: flex;
            align-items: center;
            padding: 4px 12px; 
            border-radius: 100px; 
            font-size: 13px; 
            transition: all 0.2s ease;
            cursor: default;
            border: 1px solid transparent;
            white-space: nowrap;
        }
        .ec-num { 
            font-weight: 800; 
            opacity: 0.9;
        }
        .ec-divider {
            width: 1px;
            height: 12px;
            background: currentColor;
            margin: 0 8px;
            opacity: 0.3;
        }
        .ec-name { 
            font-weight: 500;
        }
        .ec-arrow {
            color: #86868b;
            font-size: 12px;
        }
        
        .ec-done { 
            background: #ecfdf5; 
            color: #047857; 
            border: 1px solid #a7f3d0; 
            font-weight: 500;
        }
        
        .ec-current { 
            background: #eff6ff; 
            color: #0071e3; 
            border: 1px solid #93c5fd; 
            font-weight: 600;
            box-shadow: 0 1px 4px rgba(0, 113, 227, 0.12);
        }
        
        .ec-pending { 
            background: #f5f5f7; 
            color: #86868b; 
            border: 1px solid rgba(0, 0, 0, 0.06); 
        }
        </style>
    """
    # 强制单行化，防止 Markdown 误解析
    full_html = "".join(line.strip() for line in (html_container + style_html).split("\n"))
    st.markdown(full_html, unsafe_allow_html=True)

    # ═══════════════════════════════════════════
    # AI 规划管线交接说明 (Stage Transition Agent)
    # ═══════════════════════════════════════════
    # 排除数据准备阶段 00
    if current_stage != "00":
        with st.expander("📋 AI 规划管线交接说明", expanded=False):
            cache_key = f"transition_summary_{current_stage}"
            if cache_key not in runtime_state:
                set_state(cache_key, "")
                
            if get_state(cache_key, "") == "":
                c1, c2 = st.columns([3, 1])
                with c1:
                    st.caption("✨ AI 正在自动分析上游所有阶段的产出数据，提炼核心结论与本阶段的设计任务红线。")
                with c2:
                    if st.button("🧠 提取并生成行动指南", key=f"btn_transition_{current_stage}", use_container_width=True):
                        with st.spinner("AI 正在深度解析上游决策链条..."):
                            summary = generate_stage_transition_summary(current_stage)
                            set_state(cache_key, summary)
                            st.rerun()
            else:
                st.markdown(get_state(cache_key, ""))
                if st.button("🔄 重新提取生成", key=f"btn_re_transition_{current_stage}"):
                    set_state(cache_key, "")
                    st.rerun()


def generate_stage_transition_summary(current_stage: str) -> str:
    """LLM 自动汇总前序阶段产出，为当前阶段生成工作交接行动指南。"""
    from src.engines.llm_engine import call_llm_engine
    
    bus_data = _bus()
    upstream_text = []
    
    # 提取所有小于当前阶段的产出
    for key, val in sorted(bus_data.items()):
        parts = key.split("_", 1)
        stage_prefix = parts[0]
        if stage_prefix.isdigit() and current_stage.isdigit() and int(stage_prefix) < int(current_stage):
            val_str = str(val)
            if len(val_str) > 1000:
                val_str = val_str[:1000] + "...(已截断)"
            key_name = parts[1] if len(parts) > 1 else key
            upstream_text.append(f"【Stage {stage_prefix} - {key_name}】:\n{val_str}")
                
    if not upstream_text:
        return "💡 **前序数据未就绪**：暂无充足的上游阶段数据产出。请先按顺序完成前序页面的量化分析以解锁智能工作衔接。"
        
    upstream_ctx = "\n\n".join(upstream_text)
    current_name = STAGE_MAP.get(current_stage, f"Stage {current_stage}")
    
    prompt = f"""
    你是一位资深的城市设计项目经理。目前项目已进行到【Stage {current_stage}: {current_name}】。
    
    以下是前序阶段的全部关键产出：
    {upstream_ctx}
    
    请根据这些上游数据，为即将开始的【Stage {current_stage}】生成一份 300 字左右的精炼工作交接及行动指南。
    
    要求：
    1. 💡 核心交接结论：从上游成果中提炼出最核心的 2-3 个对本阶段有直接指导意义的量化结论或策略决策。
    2. 🎯 本阶段核心目标：明确说明在本阶段需要达成什么空间设计或诊断指标。
    3. ⚠️ 关键约束：指出本阶段需要死守的红线（如限高、容积率或历史保护要素）。
    
    输出请使用简洁专业的规划行业术语。
    """
    
    return call_llm_engine(
        prompt=prompt, 
        system_prompt="你是一位资深的城市设计项目经理，善于跨阶段整合规划策略。", 
        model="deepseek-v4-pro"
    )


def save_stage_summary_to_file(
    stage_code: str,
    title: str,
    methodology: str,
    findings: list[dict],
    implication: str,
    ai_summary: str = ""
):
    """将当前阶段的方法论、核心发现及 AI 小结写入本地的汇总报告文档中，支持增量更新并按阶段编号排序。"""
    import os
    import re
    from pathlib import Path

    from src.config.runtime import resolve_path
    
    # 确定输出文件路径
    report_path = resolve_path("output/stage_generation_report.md")
    
    # 确保 output 目录存在
    report_path.parent.mkdir(parents=True, exist_ok=True)
    
    # 构建当前阶段的 Markdown 文本块
    findings_lines = []
    for idx, item in enumerate(findings):
        point = item.get("point", "").strip()
        evidence = item.get("evidence", "").strip()
        if point:
            line = f"{idx + 1}. **{point}**"
            if evidence:
                line += f" *(依据: {evidence})*"
            findings_lines.append(line)
    
    findings_str = "\n".join(findings_lines) if findings_lines else "*暂无核心发现*"
    
    ai_summary_section = ""
    if ai_summary:
        ai_summary_section = f"\n\n### 🧠 AI 阶段小结\n{ai_summary.strip()}"
        
    stage_section = f"""## 📌 Stage {stage_code}: {title}
- **方法/方法论**: {methodology or '无'}
- **后续影响**: {implication or '无'}

### 🔍 核心发现
{findings_str}{ai_summary_section}"""

    # 读取已有文档内容，解析已有的阶段数据
    sections = {}
    header_text = (
        "# UltimateDESIGN 城市设计大屏 - 阶段生成汇总报告\n\n"
        "本报告自动记录了在本次运行进程中，各个规划设计阶段所完成的完整生成内容、总结与方法论。\n\n"
        "*(注：本文件由系统自动维护，按阶段顺序增量更新)*\n"
    )
    
    if report_path.exists():
        try:
            with open(report_path, "r", encoding="utf-8") as f:
                content = f.read()
            
            # 使用正则拆分已有的阶段块
            parts = re.split(r"\n*(?=## 📌 Stage \d+:)", content)
            
            # 保留头部
            if parts and not parts[0].startswith("## 📌 Stage"):
                header_text = parts[0].strip() + "\n\n"
                parts = parts[1:]
                
            for part in parts:
                match = re.match(r"## 📌 Stage (\d+):", part)
                if match:
                    code = match.group(1)
                    sections[code] = part.strip()
        except Exception as e:
            import logging
            logger = logging.getLogger("ultimateDESIGN")
            logger.warning("Failed to parse existing stage summaries report: %s", e)

    # 用当前阶段的最新内容覆盖或写入
    sections[stage_code] = stage_section.strip()
    
    # 按阶段编号排序重新拼接
    sorted_codes = sorted(sections.keys(), key=lambda x: int(x) if x.isdigit() else 99)
    
    full_report = header_text
    for code in sorted_codes:
        full_report += sections[code] + "\n\n"
        
    # 写入文件
    try:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(full_report.strip() + "\n")
    except Exception as e:
        import logging
        logger = logging.getLogger("ultimateDESIGN")
        logger.error("Failed to write stage summaries report to file: %s", e)
