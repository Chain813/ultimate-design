"""Offline visual navigation only. Never an analysis extent or a study boundary.

Province names/codes: existing china_gis_catalog. Points and city identifiers:
GeoNames, https://www.geonames.org/ (CC BY 4.0, https://creativecommons.org/licenses/by/4.0/).
Selected and relabeled in Chinese; coordinates converted/rounded to WGS84 lon, lat.
ADM1: https://www.geonames.org/advanced-search.html?q=adm1+cn
Additional points: GeoNames 1668284 / 1819730 / 1821275.
Cities: https://www.geonames.org/CN/administrative-division-china.html and
https://www.geonames.org/<city_id> (a subset, not administrative codes).
"""
from typing import Any

VERSION = "gn-2026-12"
_PROVINCES = {
    "110000": (116.39694, 39.91694),
    "120000": (117.33333, 39.33333),
    "130000": (115.66667, 39),
    "140000": (112.25, 37.66667),
    "150000": (114.75, 43.5),
    "210000": (122.66667, 41.25),
    "220000": (126.16667, 43.58333),
    "230000": (128, 47.75),
    "310000": (121.41667, 31.16667),
    "320000": (119.83333, 33),
    "330000": (120, 29.16667),
    "340000": (117.16667, 31.91667),
    "350000": (118, 26.25),
    "360000": (115.66667, 27.66667),
    "370000": (118.25, 36.33333),
    "410000": (113.66667, 34),
    "420000": (112.25, 31),
    "430000": (111.75, 27.66667),
    "440000": (113.25, 23.5),
    "450000": (109, 24),
    "460000": (109.75, 19.25),
    "500000": (107.83333, 30.08333),
    "510000": (102.66667, 30.5),
    "520000": (107, 27),
    "530000": (101.5, 25),
    "540000": (88, 31.66667),
    "610000": (109, 36),
    "620000": (102.75, 37.75),
    "630000": (96, 36),
    "640000": (106, 37.25),
    "650000": (85.5, 41.5),
    "710000": (121, 24),
    "810000": (114.16667, 22.25),
    "820000": (113.55972, 22.15778),
}
_CITIES = {
    "1795270": ("130000", "石家庄市", 114.47861, 38.04139),
    "1793511": ("140000", "太原市", 112.56028, 37.86944),
    "2036892": ("150000", "呼和浩特市", 111.65222, 40.81056),
    "2034937": ("210000", "沈阳市", 123.43278, 41.79222),
    "2038180": ("220000", "长春市", 125.32278, 43.88),
    "2037013": ("230000", "哈尔滨市", 126.65, 45.75),
    "1799962": ("320000", "南京市", 118.77778, 32.06167),
    "1886760": ("320000", "苏州市", 120.59538, 31.30408),
    "1808926": ("330000", "杭州市", 120.16142, 30.29365),
    "1808722": ("340000", "合肥市", 117.28083, 31.86389),
    "1810821": ("350000", "福州市", 119.30611, 26.06139),
    "1790645": ("350000", "厦门市", 118.08187, 24.47979),
    "1800163": ("360000", "南昌市", 115.85306, 28.68396),
    "1805753": ("370000", "济南市", 116.99722, 36.66833),
    "1797929": ("370000", "青岛市", 120.38042, 36.06488),
    "1784658": ("410000", "郑州市", 113.64861, 34.75778),
    "1791247": ("420000", "武汉市", 114.26667, 30.58333),
    "1815577": ("430000", "长沙市", 112.97087, 28.19874),
    "1809858": ("440000", "广州市", 113.25, 23.11667),
    "1795565": ("440000", "深圳市", 114.0683, 22.54554),
    "1799869": ("450000", "南宁市", 108.31667, 22.81667),
    "1809078": ("460000", "海口市", 110.34651, 20.03421),
    "1815286": ("510000", "成都市", 104.06667, 30.66667),
    "1809461": ("520000", "贵阳市", 106.71667, 26.58333),
    "1804651": ("530000", "昆明市", 102.71833, 25.03889),
    "1280737": ("540000", "拉萨市", 91.1, 29.65),
    "1790630": ("610000", "西安市", 108.92861, 34.25833),
    "1804430": ("620000", "兰州市", 103.83987, 36.05701),
    "1788852": ("630000", "西宁市", 101.75739, 36.62554),
    "1786657": ("640000", "银川市", 106.27306, 38.46806),
    "1529102": ("650000", "乌鲁木齐市", 87.60046, 43.80096),
}


def navigation_catalog() -> dict[str, Any]:
    from src.engines.china_gis_catalog import CHINA_OSM_PROVINCES

    return {"version": VERSION, "provinces": [
        {
            "code": p.adcode, "name": p.name_zh,
            "cities": [{"id": cid, "name": name}
                       for cid, (code, name, _, _) in _CITIES.items() if code == p.adcode],
        }
        for p in CHINA_OSM_PROVINCES
    ]}


def project_location(raw: Any) -> dict[str, Any]:
    from src.engines.china_gis_catalog import PROVINCE_BY_ADCODE

    if not isinstance(raw, dict) or raw.keys() - {"province_code", "city_id"}:
        raise ValueError("导航位置只接受省份代码和可选的城市编号。")
    code = raw.get("province_code")
    if not isinstance(code, str) or code not in PROVINCE_BY_ADCODE or code not in _PROVINCES:
        raise ValueError("请从离线列表选择有效省份。")
    point = _PROVINCES[code]
    zoom = 10 if code in ("810000", "820000") else 8 if code in ("110000", "120000", "310000", "500000") else 6
    data = {"province_code": code, "province": PROVINCE_BY_ADCODE[code].name_zh, "version": VERSION}
    if "city_id" in raw:
        cid = raw["city_id"]
        item = _CITIES.get(cid) if isinstance(cid, str) else None
        if item is None or item[0] != code:
            raise ValueError("城市不在所选省份的离线导航列表中。")
        data.update(city_id=cid, city=item[1])
        point, zoom = item[2:], 10
    return {**data, "nav_center": list(point), "nav_zoom": zoom}
