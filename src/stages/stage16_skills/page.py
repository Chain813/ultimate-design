"""阶段 16：制图与设计智能体 Skill 手册 —— 本地化智能体技能规范与实时交互沙盘。"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

import streamlit as st
from PIL import Image

from src.config.site import get_site_city, get_site_name
from src.engines.llm_engine import call_llm_engine
from src.ui.app_shell import render_engine_status_alert, render_top_nav
from src.ui.design_system import render_page_banner
from src.ui.streamlit_compat import stretch_width

from src.stages.stage16_skills.logic import (
    _build_fallback_simulation_data,
    _is_changchun_default_site,
    get_skill_conflict_scenarios,
)

ROOT = Path(__file__).resolve().parents[3]


def render_page() -> None:
    """渲染 Stage 16 制图与设计智能体 Skill 手册界面（支持工作台内嵌与独立访问）。"""
    render_top_nav()
    render_engine_status_alert()

    graphic_svg = """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 200" width="100%" height="100%" style="max-width: 600px; filter: drop-shadow(0 8px 16px rgba(0,0,0,0.04));">
  <defs>
    <linearGradient id="g_base" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#ffffff"/>
      <stop offset="100%" stop-color="#f5f5f7"/>
    </linearGradient>
  </defs>
  <rect x="50" y="40" width="160" height="120" rx="10" fill="url(#g_base)" stroke="#0071e3" stroke-width="1.2"/>
  <text x="130" y="78" fill="#0071e3" font-size="14" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle" font-weight="bold">制图技能 (Drawing)</text>
  <text x="130" y="108" fill="#86868b" font-size="11" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle">Matplotlib & Pillow</text>
  <text x="130" y="128" fill="#86868b" font-size="11" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle">A3 标准图纸排版</text>

  <rect x="260" y="40" width="160" height="120" rx="10" fill="url(#g_base)" stroke="#34c759" stroke-width="1.2"/>
  <text x="340" y="78" fill="#34c759" font-size="14" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle" font-weight="bold">智能体博弈 (Agent)</text>
  <text x="340" y="108" fill="#86868b" font-size="11" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle">Multi-Agent Forum</text>
  <text x="340" y="128" fill="#86868b" font-size="11" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle">满意度效用评估</text>

  <rect x="470" y="40" width="160" height="120" rx="10" fill="url(#g_base)" stroke="#ff9500" stroke-width="1.2"/>
  <text x="550" y="78" fill="#ff9500" font-size="14" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle" font-weight="bold">合规校验 (Zoning)</text>
  <text x="550" y="108" fill="#86868b" font-size="11" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle">Zoning Policy Check</text>
  <text x="550" y="128" fill="#86868b" font-size="11" font-family="system-ui, -apple-system, sans-serif" text-anchor="middle">规划指标与建议</text>

  <line x1="210" y1="100" x2="260" y2="100" stroke="#d1d1d6" stroke-width="1.5" stroke-dasharray="4,3"/>
  <line x1="420" y1="100" x2="470" y2="100" stroke="#d1d1d6" stroke-width="1.5" stroke-dasharray="4,3"/>
</svg>
"""

    render_page_banner(
        title="AI制图与设计技能手册",
        description="集成城乡规划标准图册制图规范（Matplotlib + Pillow 绘图底盘）、开源社区 AI 辅助更新算法指南，并在文档下方提供实时编译工作坊与三方听证会博弈沙盘。",
        eyebrow="Stage 16",
        tags=["Skill规范", "Matplotlib+Pillow", "A3出图编译", "听证会博弈沙盘"],
        graphic_html=graphic_svg,
    )

    skills_dir = ROOT / "docs" / "skills"
    skill_files = {
        "城乡规划标准图册代码制图技能": "code_drawing_skill.md",
        "通用 Python 代码技术制图与排版拼装设计手册": "generic_code_drawing_skill.md",
        "开源社区城市设计与城市更新 AI 智能体规范手册": "open_source_urban_planning_agent_specs.md",
        "城市更新与城市设计数字化平台 AI 辅助设计指南": "urban_design_ai_agent_skill.md",
    }

    with st.sidebar:
        st.markdown("### 📚 技能库导航")
        selected_skill_name = st.radio("选择 Skill 手册", list(skill_files.keys()), key="s16_sidebar_skill_radio")

    selected_file = skills_dir / skill_files[selected_skill_name]

    st.markdown("---")
    if selected_file.exists():
        st.markdown(selected_file.read_text(encoding="utf-8"), unsafe_allow_html=True)
    else:
        st.info(f"技能文档目录 `{selected_file}` 未包含在当前精简发布包中，可在下方直接运行交互体验工作坊。")

    st.markdown("---")
    st.header("🛠️ 智能体 Skill 交互体验工作坊 (Interactive Workshop)")

    if "drawing" in skill_files[selected_skill_name]:
        st.subheader("🖼️ A3 规划图纸在线编译与出图预览")
        st.markdown("基于 **Pillow 版式拼装与动态标尺计算规范**，在此直接触发后台制图底盘，实时渲染 GIS 空间要素层，完成标准图签封图。")

        drawings_list = {
            "DR-004: 现状区位图": ("现状区位图", "DR-004_现状区位图.png", "DR-004"),
            "DR-020: 道路交通现状图": ("交通分析图", "DR-020_道路交通现状图.png", "DR-020"),
            "DR-051: 道路交通系统规划图": ("道路交通系统规划图", "DR-051_道路交通系统规划图.png", "DR-051"),
            "DR-056: 绿地景观系统图": ("绿地景观系统图", "DR-056_绿地景观系统图.png", "DR-056"),
        }

        selected_draw = st.selectbox("选择要编译的空间图纸", list(drawings_list.keys()), key="s16_draw_select")
        drawing_type, filename, code = drawings_list[selected_draw]

        col1, col2 = st.columns([1, 2])
        with col1:
            st.info(
                f"""
                **图纸代号**: `{code}`

                **图纸类型**: `{drawing_type}`

                **输出比例**: A3 物理比例尺自适应

                **制图配置项**:
                - 道路 Cap & Join 平滑样式 (圆角)
                - 规划图叠加 (红/橙虚线高亮)
                - 右侧图例框下方设计说明
                - 左下角法定控制指标显示
                """
            )
            compile_btn = st.button("🚀 开始编译并预览", key="s16_compile_btn", **stretch_width(st.button))

        with col2:
            img_path = ROOT / "static" / "atlas" / filename
            if compile_btn:
                with st.spinner("绘图底盘运行中：读取 GeoJSON、构建 Matplotlib Ax 并进行 Pillow 矢量拼接..."):
                    cmd = [sys.executable, str(ROOT / "tools" / "generate_atlas_sheets.py"), code]
                    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")

                    if res.returncode == 0:
                        st.success(f"✓ 图纸 {code} 编译成功！")
                        with st.expander("📝 编译控制台输出日志"):
                            st.code(res.stdout)
                    else:
                        st.error(f"❌ 编译失败，错误代码: {res.returncode}")
                        with st.expander("📝 编译异常日志"):
                            st.code(res.stderr)

                if img_path.exists():
                    try:
                        img = Image.open(img_path)
                        st.image(img, caption=f"{selected_draw} A3标准导出版式预览", **stretch_width(st.image))
                    except Exception as e:
                        st.error(f"渲染生成图片异常: {e}")
                else:
                    st.warning(f"未找到生成的图片文件: {img_path}")
            else:
                if img_path.exists():
                    try:
                        img = Image.open(img_path)
                        st.image(img, caption=f"{selected_draw} 历史图集生成缓存预览", **stretch_width(st.image))
                    except Exception:
                        logging.debug("图集预览加载失败: %s", img_path, exc_info=True)
                else:
                    st.info("点击“开始编译并预览”按钮，运行底层制图脚本。")
    else:
        st.subheader("⚖️ 多主体共识博弈协商仿真沙盘")
        st.markdown("基于 **多智能体博弈决策模型**，模拟在听证会上各个利益相关方（居民、开发商、规划局）对重大冲突指标展开的多轮论证，并实时监控决策共识雷达。")

        site_name = get_site_name()
        city_name = get_site_city()
        scenarios = get_skill_conflict_scenarios(site_name=site_name, city_name=city_name)

        selected_scen = st.selectbox("选择要论证的城市更新冲突场景", list(scenarios.keys()), key="s16_scen_select")
        st.warning(f"**场景核心冲突**：{scenarios[selected_scen]}")

        run_simulation_btn = st.button("💬 启动智能体协商博弈", key="s16_sim_btn", **stretch_width(st.button))

        if run_simulation_btn:
            st.write("---")
            st.markdown("### 🗣️ 协商会现场发言记录 (Multi-Agent Debate)")

            prompt = f"""你正在为一个基于冲突场景【{selected_scen}：{scenarios[selected_scen]}】的城市更新协商会议生成模拟对话。
请你扮演三个角色：
1. “居民代表” (核心诉求是生活绿化、采光、日常便利，抗拒噪音和高强度商业)
2. “开发运营商” (核心诉求是开发强度容积率、商业活力、投资回报，抗拒过度限高和无偿配建)
3. “注册规划师” (核心诉求是上位规划合规、历史遗产紫线保护、公共交通TOD与生态织补)

请为这三个角色各生成一段150字左右的专业观点陈述（包含对容积率、高度、绿化率等具体指标在现场交锋中的主张），并给出他们基于本次协商提案的满意度分数（0到100的整数）。发言应该体现出各自鲜明的立场与利益博弈，语言严谨，不得包含前言或后记解释。

请严格以 JSON 格式输出，仅输出纯 JSON 字符串：
{{
  "dialogue": [
    {{"role": "居民代表", "text": "...", "satisfaction": 65}},
    {{"role": "开发运营商", "text": "...", "satisfaction": 72}},
    {{"role": "注册规划师", "text": "...", "satisfaction": 78}}
  ],
  "reasoning": "三方满意度评分背后的利益让步依据说明。"
}}
"""
            with st.spinner("AI 智能体正在读取法定规划限制、运行记忆流反思并输出发言..."):
                try:
                    res_text = call_llm_engine(
                        prompt=prompt,
                        system_prompt="你是城乡规划专家系统。只输出纯 JSON 字符串，不要格式化标记，不要解释。",
                        model="deepseek-v4-flash",
                    )
                    if "```json" in res_text:
                        res_text = res_text.split("```json")[1].split("```")[0]
                    elif "```" in res_text:
                        res_text = res_text.split("```")[1].split("```")[0]
                    data = json.loads(res_text.strip())
                except Exception:
                    data = _build_fallback_simulation_data(selected_scen, site_name, city_name)

            for item in data["dialogue"]:
                role = item["role"]
                text = item["text"]
                sat = item["satisfaction"]

                if "居民" in role:
                    st.markdown(
                        f"""
                        <div style="background-color: #f0fdf4; border-left: 5px solid #22c55e; padding: 15px; border-radius: 5px; margin-bottom: 15px;">
                            <span style="color: #15803d; font-weight: bold; font-size: 1.1em;">🌳 {role} (满意度: {sat}%)</span>
                            <p style="color: #1e293b; margin-top: 5px; font-size: 0.95em;">{text}</p>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                elif "开发" in role:
                    st.markdown(
                        f"""
                        <div style="background-color: #fffbeb; border-left: 5px solid #fbbf24; padding: 15px; border-radius: 5px; margin-bottom: 15px;">
                            <span style="color: #b45309; font-weight: bold; font-size: 1.1em;">🏢 {role} (满意度: {sat}%)</span>
                            <p style="color: #1e293b; margin-top: 5px; font-size: 0.95em;">{text}</p>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        f"""
                        <div style="background-color: #eff6ff; border-left: 5px solid #3b82f6; padding: 15px; border-radius: 5px; margin-bottom: 15px;">
                            <span style="color: #1d4ed8; font-weight: bold; font-size: 1.1em;">📐 {role} (满意度: {sat}%)</span>
                            <p style="color: #1e293b; margin-top: 5px; font-size: 0.95em;">{text}</p>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

            col_c1, col_c2 = st.columns([2, 1])
            with col_c1:
                roles = [item["role"] for item in data["dialogue"]]
                sats = [item["satisfaction"] for item in data["dialogue"]]
                roles.append(roles[0])
                sats.append(sats[0])

                import plotly.graph_objects as go

                fig = go.Figure()
                fig.add_trace(
                    go.Scatterpolar(
                        r=sats,
                        theta=roles,
                        fill="toself",
                        fillcolor="rgba(16, 185, 129, 0.2)",
                        line=dict(color="#10b981", width=2),
                        name="博弈主体满意度",
                    )
                )

                fig.update_layout(
                    polar=dict(
                        radialaxis=dict(visible=True, range=[0, 100]),
                        angularaxis=dict(direction="clockwise"),
                    ),
                    showlegend=False,
                    margin=dict(l=40, r=40, t=20, bottom=20),
                    height=280,
                )
                st.plotly_chart(fig, **stretch_width(st.plotly_chart))

            with col_c2:
                avg_sat = sum(item["satisfaction"] for item in data["dialogue"]) / 3.0
                st.metric("👥 协商共识指数 (Consensus Index)", f"{avg_sat:.1f}%")

                min_sat = min(item["satisfaction"] for item in data["dialogue"])
                if min_sat < 60:
                    st.error(f"⚠️ **未达成共识**！最低满意度 ({min_sat}%) 低于更新启动阈值 (60%)。策略将退回重审，请重新发起博弈协商。")
                else:
                    st.success("🎉 **共识达成成功**！全体利益主体满意度均达到法定更新基准阈值 (>=60%)。协商结论可作为下一步控规编制依据。")

                st.markdown(f"**利益平衡解读**：\n*{data['reasoning']}*")


if __name__ == "__main__":
    if not st.session_state.get("_embedded_mode"):
        st.set_page_config(page_title="16 AI智能体Skill手册", layout="wide", initial_sidebar_state="expanded")
    render_page()
