"""Explicit teaching presets, not defaults for an unlocated or newly created project."""

from typing import Any

DEMO_PROJECT = {
    "name": "长春伪满皇宫周边街区更新示范工程",
    "city": "长春",
    "description": "默认示范工程（自动非破坏性挂载既有 data/gis 与 data/csv）",
}

# Built-in 16 Chinese Urban Planning Studio Teaching Site Presets (Zero-Internet Nominatim Fallback)
UNIVERSITY_STUDIO_CITY_PRESETS: list[dict[str, Any]] = [
    {"id": "changchun_default", "city": "长春市", "name": "伪满皇宫周边示范街区（全要素示范库）", "center": [125.335, 43.896], "bbox": [125.316, 43.878, 125.352, 43.912], "clone_default": True},
    {"id": "beijing_baitasi", "city": "北京市", "name": "西城区白塔寺历史文化街区", "center": [116.364, 39.924], "bbox": [116.353, 39.916, 116.375, 39.932], "clone_default": False},
    {"id": "shanghai_yangpu", "city": "上海市", "name": "杨浦滨江工业遗产更新示范段", "center": [121.538, 31.264], "bbox": [121.524, 31.254, 121.552, 31.274], "clone_default": False},
    {"id": "guangzhou_yongqing", "city": "广州市", "name": "荔湾区永庆坊·恩宁路微改造街区", "center": [113.237, 23.115], "bbox": [113.226, 23.107, 113.248, 23.123], "clone_default": False},
    {"id": "nanjing_laomendong", "city": "南京市", "name": "秦淮区老门东·小西湖历史地段", "center": [118.786, 32.015], "bbox": [118.774, 32.006, 118.798, 32.024], "clone_default": False},
    {"id": "wuhan_tanhualin", "city": "武汉市", "name": "武昌区昙华林历史风貌街区", "center": [114.309, 30.551], "bbox": [114.297, 30.543, 114.321, 30.559], "clone_default": False},
    {"id": "tianjin_wudadao", "city": "天津市", "name": "和平区五大道历史文化街区", "center": [117.206, 39.112], "bbox": [117.194, 39.104, 117.218, 39.120], "clone_default": False},
    {"id": "xian_shuncheng", "city": "西安市", "name": "碑林区顺城巷·书院门更新片区", "center": [108.948, 34.253], "bbox": [108.936, 34.245, 108.960, 34.261], "clone_default": False},
    {"id": "chengdu_mengzhuiwan", "city": "成都市", "name": "成华区猛追湾滨水工业文创片区", "center": [104.092, 30.672], "bbox": [104.080, 30.664, 104.104, 30.680], "clone_default": False},
    {"id": "chongqing_shancheng", "city": "重庆市", "name": "渝中区山城巷·十八梯山地更新段", "center": [106.571, 29.552], "bbox": [106.560, 29.544, 106.582, 29.560], "clone_default": False},
    {"id": "hangzhou_xiaohe", "city": "杭州市", "name": "拱墅区小河直街大运河更新段", "center": [120.135, 30.312], "bbox": [120.123, 30.304, 120.147, 30.320], "clone_default": False},
    {"id": "suzhou_pingjiang", "city": "苏州市", "name": "姑苏区平江路历史水巷街区", "center": [120.631, 31.318], "bbox": [120.620, 31.310, 120.642, 31.326], "clone_default": False},
    {"id": "harbin_baroque", "city": "哈尔滨市", "name": "道外区中华巴洛克寒地风貌区", "center": [126.643, 45.789], "bbox": [126.631, 45.781, 126.655, 45.797], "clone_default": False},
    {"id": "changsha_taiping", "city": "长沙市", "name": "天心区太平老街·坡子街片区", "center": [112.971, 28.191], "bbox": [112.960, 28.183, 112.982, 28.199], "clone_default": False},
    {"id": "xiamen_shapowei", "city": "厦门市", "name": "思明区沙坡尾避风坞海洋文创区", "center": [118.086, 24.447], "bbox": [118.075, 24.439, 118.097, 24.455], "clone_default": False},
    {"id": "qingdao_dabaodao", "city": "青岛市", "name": "市北区大鲍岛历史里院片区", "center": [120.316, 36.074], "bbox": [120.304, 36.066, 120.328, 36.082], "clone_default": False},
]
