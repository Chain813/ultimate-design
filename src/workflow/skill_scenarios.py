"""Stage 16 conflict hearing scenario definitions (UI-agnostic)."""

from __future__ import annotations

from src.config.site import get_site_city, get_site_name


def _is_changchun_default_site(site_name: str, city_name: str) -> bool:
    return (
        ("伪满" in site_name)
        or ("长春" in city_name and ("水产" in site_name or "伪满" in site_name))
    )


def get_skill_conflict_scenarios(site_name: str = "", city_name: str = "") -> dict[str, str]:
    """根据当前激活基地返回多主体听证会冲突论证场景（零预设自适应）。"""
    s_name = (site_name or get_site_name() or "城市更新示范片区").strip()
    c_name = (city_name or get_site_city() or "当地").strip()

    if _is_changchun_default_site(s_name, c_name):
        return {
            "冲突场景 A：伪满皇宫风貌区限高放宽": (
                "伪满皇宫周边高度控制分区，开发商要求限高从9米放宽至24米，以实现项目资金平衡；"
                "居民强烈抗拒高楼，要求视廊保护与日照；规划师严守紫线和历史街区风貌限制。"
            ),
            "冲突场景 B：伊通河沿岸大面积绿地（现状2.9%）增设": (
                "街区绿地率实测仅2.9%（严重偏低）。规划师与居民代表联手要求开发商腾退工业院落配建5公顷口袋绿化；"
                "开发商抗议成本过高、折算项目净收益骤降。"
            ),
            "冲突场景 C：长春站TOD枢纽高强度开发": (
                "火车站南侧地块更新，开发商要求将容积率提高至2.5，配建高层写字楼；"
                "居民投诉高强度开发将带来严重的交通拥堵、工作日噪声和日照遮挡。"
            ),
        }

    return {
        f"冲突场景 A：{s_name}风貌控制区限高协调": (
            f"{c_name}{s_name}周边高度控制分区，开发商建议适当放宽建筑限高以平衡更新改造成本；"
            f"居民关注社区采光与历史视廊保护；规划师依据上位控规与风貌导则严守控制底线。"
        ),
        f"冲突场景 B：{s_name}公共绿地与微空间生态织补": (
            f"{s_name}现状公共绿地与绿视率有待提升。规划师与居民代表建议盘活低效院落增设口袋公园；"
            f"开发运营商关注配建运维成本与项目整体收益平衡。"
        ),
        f"冲突场景 C：{s_name}交通门户 TOD 复合开发": (
            f"{c_name}{s_name}门户节点更新，开发商提出提高容积率并导入商办复合业态；"
            f"居民关注高强度开发带来的慢行安全、交通疏解及邻里噪声控制。"
        ),
    }
