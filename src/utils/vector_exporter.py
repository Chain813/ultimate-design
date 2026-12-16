"""
Vector Exporter for UltimateDESIGN (AutoCAD R2007+ AC1021 UTF-8 default, optional legacy AC1015 / ANSI_936 GBK).
Exports GeoDataFrames to AutoCAD DXF format (.dxf) with:
- Unified DXF version, $DWGCODEPAGE, and byte encoding:
    * AC1021 (AutoCAD 2007+, default): $DWGCODEPAGE=UTF-8, strictly UTF-8 encoded (full CJK/Unicode support)
    * AC1015 (AutoCAD 2000, optional legacy): $DWGCODEPAGE=ANSI_936, strictly GBK encoded with explicit warnings
      and controlled replacement for any unencodable characters
- Metric $INSUNITS=6 when exported in 1:1 projected meters
- National standard GB/T urban planning CAD layer conventions:
    01_BOUNDARY       (规划红线, Red, RGB 255,0,0, ACI 1)
    02_EXISTING_BLDG   (保留建筑, Light Gray, RGB 200,200,200, ACI 8)
    03_PROPOSED_BLDG   (更新建筑, Yellow/Gold, RGB 255,215,0, ACI 2)
    04_ROAD_CENTER     (道路拓扑中心线, Blue, RGB 30,144,255, ACI 5)
    05_GREEN_SPACE     (公园绿地, Green, RGB 34,139,34, ACI 3)
- TABLES section with layer definitions, ACI colors, and 24-bit TrueColor (Group Code 420)
- Recursive geometry expansion supporting MultiPolygon and MultiLineString
- Strict sanitization of TEXT/MTEXT strings (stripping \\r and \\n) to preserve group-code pairing
"""

import logging
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

import geopandas as gpd
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
)

from src.utils._dxf_scaffold import DXF_SCAFFOLDS

logger = logging.getLogger(__name__)

DEFAULT_DXF_VERSION = "AC1021"
DXF_VERSION_PROFILES: Dict[str, Dict[str, str]] = {
    "AC1021": {"acad_version": "AC1021", "codepage": "UTF-8", "encoding": "utf-8"},
    "AC1015": {"acad_version": "AC1015", "codepage": "ANSI_936", "encoding": "gbk"},
}
_R2007_PLUS_VERSIONS = {"AC1021", "AC1024", "AC1027", "AC1032"}
_PRE_R2007_VERSIONS = {"AC1009", "AC1012", "AC1014", "AC1015", "AC1018"}
_CODEPAGE_TO_PYTHON_CODEC = {
    "UTF-8": "utf-8",
    "UTF8": "utf-8",
    "ANSI_936": "gbk",
    "GBK": "gbk",
    "GB2312": "gbk",
    "ANSI_950": "big5",
    "ANSI_1252": "cp1252",
}


def resolve_dxf_encoding(acad_version: str, codepage: str) -> str:
    """Resolve strict Python byte codec from declared ($ACADVER, $DWGCODEPAGE), rejecting mismatches."""
    ver = (acad_version or "").strip().upper()
    cp = (codepage or "").strip().upper()
    if ver in _R2007_PLUS_VERSIONS:
        if cp in ("UTF-8", "UTF8", ""):
            return "utf-8"
        raise ValueError(f"Mismatched R2007+ DXF codepage: version={ver}, codepage={cp}")
    if ver in _PRE_R2007_VERSIONS:
        if cp in ("UTF-8", "UTF8"):
            raise ValueError(f"Pre-R2007 DXF version {ver} cannot declare UTF-8 codepage")
        codec = _CODEPAGE_TO_PYTHON_CODEC.get(cp)
        if not codec:
            raise ValueError(f"Unsupported DXF codepage for {ver}: {cp!r}")
        return codec
    raise ValueError(f"Unsupported DXF version: {ver!r}")


def read_dxf_with_declared_encoding(path: Union[str, Path]) -> Tuple[str, str, str, str]:
    """Read a DXF file strictly according to its own declared $ACADVER and $DWGCODEPAGE."""
    raw_bytes = Path(path).read_bytes()
    # Parse only the ASCII HEADER section to discover declared version & codepage.
    header_end = raw_bytes.find(b"\nENDSEC")
    if header_end < 0:
        header_end = raw_bytes.find(b"\r\nENDSEC")
    header_slice = raw_bytes[: header_end + 16] if header_end >= 0 else raw_bytes[:4096]
    header_lines = header_slice.decode("ascii", errors="ignore").splitlines()
    version = ""
    codepage = ""
    in_header = False
    cur_var = ""
    i = 0
    while i + 1 < len(header_lines):
        code_str = header_lines[i].strip()
        val = header_lines[i + 1].strip()
        i += 2
        if code_str == "0" and val == "SECTION":
            continue
        if code_str == "2" and val == "HEADER":
            in_header = True
            continue
        if in_header and code_str == "0" and val == "ENDSEC":
            break
        if in_header:
            if code_str == "9":
                cur_var = val
            elif cur_var == "$ACADVER" and code_str == "1":
                version = val
            elif cur_var == "$DWGCODEPAGE" and code_str == "3":
                codepage = val
    codec = resolve_dxf_encoding(version, codepage)
    decoded = raw_bytes.decode(codec, errors="strict")
    return version, codepage, codec, decoded


def encode_dxf_text_for_codec(text: str, codec: str) -> Tuple[str, int, List[str]]:
    """Ensure text is strictly encodable under target DXF codec and valid for AutoCAD DXF parsers."""
    if not text:
        return text, 0, []
    if codec.lower() in ("utf-8", "utf8"):
        # AutoCAD R2007+ AC1021 accepts BMP UTF-8 (<= U+FFFF, e.g. 镕/喆/㎡) directly,
        # but rejects raw 4-byte UTF-8 supplementary codepoints (> U+FFFF) with Error 53.
        if all(ord(ch) <= 0xFFFF for ch in text):
            return text, 0, []
        out_chars: List[str] = []
        replaced_chars: List[str] = []
        for ch in text:
            cp = ord(ch)
            if cp <= 0xFFFF:
                out_chars.append(ch)
            else:
                replaced_chars.append(ch)
                adj = cp - 0x10000
                hi = 0xD800 + (adj >> 10)
                lo = 0xDC00 + (adj & 0x3FF)
                out_chars.append(f"\\U+{hi:04X}\\U+{lo:04X}")
        sample = "".join(dict.fromkeys(replaced_chars))[:8]
        warning = (
            f"DXF AC1021 已将 {len(replaced_chars)} 个超基本多文种平面字符（如「{sample}」）"
            "转义为 AutoCAD 兼容的 \\U+ UTF-16 代理转义。"
        )
        return "".join(out_chars), len(replaced_chars), [warning]
    try:
        text.encode(codec, errors="strict")
        return text, 0, []
    except UnicodeEncodeError:
        out_chars = []
        replaced_chars = []
        for ch in text:
            try:
                ch.encode(codec, errors="strict")
                out_chars.append(ch)
            except UnicodeEncodeError:
                replaced_chars.append(ch)
                cp_val = ord(ch)
                if cp_val <= 0xFFFF:
                    out_chars.append(f"\\U+{cp_val:04X}")
                else:
                    out_chars.append("?")
        sample = "".join(dict.fromkeys(replaced_chars))[:12]
        warning = (
            f"DXF 编码 {codec.upper()} 无法直接表示 {len(replaced_chars)} 个字符（如「{sample}」），"
            "已按受控规则替换为 AutoCAD 转义或 '?'；如需完整保留生僻汉字请使用默认 AC1021 (UTF-8)。"
        )
        return "".join(out_chars), len(replaced_chars), [warning]


# Planning land-use classification for 05_GREEN_SPACE (GB 50137 / 国土空间规划用地分类)
_GREEN_CODE_RE = re.compile(r"^(?:G|G[123]\d?|EG|14|140[123])$")
_NON_GREEN_CODE_RE = re.compile(
    r"^(?:[RBCMWSUAH]\d?[A-Z0-9]*|R\d+/B\d+|B\d+/R\d+|C\d+/R\d+|0[1-9]\d*|1[0-3]\d*|1[5-9]\d*|2[0-9]\d*)$"
)
_GREEN_ZH_EXACT_OR_TERMS = (
    "公园绿地",
    "防护绿地",
    "附属绿地",
    "区域绿地",
    "公共绿地",
    "街头绿地",
    "带状绿地",
    "滨水绿地",
    "生态绿地",
    "广场用地",
    "绿地与广场用地",
    "城市公园",
    "社区公园",
    "口袋公园",
    "湿地公园",
    "森林公园",
    "滨河公园",
    "郊野公园",
    "绿地",
    "绿道",
    "绿廊",
    "绿带",
    "林地",
    "草地",
    "公园",
)
_NON_GREEN_ZH_TERMS = (
    "产业园",
    "工业园",
    "物流园",
    "科技园",
    "文创园",
    "软件园",
    "创业园",
    "校园",
    "幼儿园",
    "陵园",
    "墓园",
    "停车场",
    "停车楼",
    "汽车公园",
    "主题乐园",
    "游乐园",
    "居住",
    "住宅",
    "商业",
    "商务",
    "办公",
    "商住",
    "工业",
    "仓储",
    "物流",
    "交通",
    "道路",
    "停车",
    "医疗",
    "教育",
    "学校",
    "行政",
    "市政",
    "公用设施",
    "建筑",
)
_NON_GREEN_EN_TOKENS = {
    "building", "buildings", "bldg", "parking", "carpark", "car_park", "garage",
    "shopping", "mall", "retail", "commercial", "office", "business",
    "housing", "residential", "apartment", "apartments", "house", "houses",
    "industrial", "factory", "warehouse", "logistics", "mixed", "mixed_use",
    "road", "roads", "street", "highway", "railway", "transit", "utility",
    "school", "campus", "kindergarten", "hospital", "civic", "institutional",
    "industrial_park", "science_park", "tech_park", "business_park", "logistics_park",
    "office_park", "theme_park", "amusement_park", "trailer_park", "rv_park", "car_park",
}
_GREEN_EN_PHRASES = {
    "park", "parks", "green", "greens", "green_space", "greenspace", "greenbelt",
    "green_belt", "greenway", "public_green", "pocket_park", "urban_park",
    "city_park", "community_park", "wetland_park", "forest_park",
    "forest", "wood", "woods", "woodland", "grass", "grassland", "meadow",
    "lawn", "garden", "botanical_garden", "plaza", "public_plaza", "square",
    "open_space", "recreation_ground", "wetland", "nature_reserve", "orchard",
}
_LANDUSE_TYPE_CANDIDATE_COLUMNS = (
    "lu_type", "landuse_code", "landuse", "type", "fclass", "code", "class", "use_type", "用地性质", "用地代码",
)


def classify_landuse_green_space(raw_value: Any) -> Literal["green", "non_green", "unknown"]:
    """Classify a land-use attribute into 'green', 'non_green', or 'unknown' without unconstrained substrings."""
    if raw_value is None:
        return "unknown"
    text = str(raw_value).strip()
    if not text or text.lower() in ("nan", "none", "null", "n/a", "-", "unknown", "未知"):
        return "unknown"

    # Normalize separators for exact phrase / token matching
    lower_phrase = re.sub(r"[\s\-]+", "_", text.lower()).strip("_")
    upper_compact = re.sub(r"\s+", "", text.upper())

    # 1. Explicit non-green Chinese compound exclusions first (e.g. 产业园/工业园/停车场/商住)
    if any(term in text for term in _NON_GREEN_ZH_TERMS):
        return "non_green"

    # 2. Explicit non-green English exact phrases/words (e.g. building, parking, shopping, housing, industrial_park)
    if lower_phrase in _NON_GREEN_EN_TOKENS:
        return "non_green"

    # 3. Exact green English phrases
    if lower_phrase in _GREEN_EN_PHRASES:
        return "green"

    # 4. Exact planning codes (split on common compound delimiters)
    code_tokens = [tok for tok in re.split(r"[\s,;/|+()（）【】]+", upper_compact) if tok]
    if code_tokens:
        if all(_GREEN_CODE_RE.fullmatch(tok) for tok in code_tokens):
            return "green"
        if any(_NON_GREEN_CODE_RE.fullmatch(tok) for tok in code_tokens):
            return "non_green"

    # 5. Explicit Chinese planning green-space terms
    if any(term in text for term in _GREEN_ZH_EXACT_OR_TERMS):
        return "green"

    # 6. Whole-word English token check (never raw substring like 'g' in 'building' or 'park' in 'parking')
    words = re.findall(r"[a-z]+", text.lower())
    if words:
        if any(w in _NON_GREEN_EN_TOKENS for w in words):
            return "non_green"
        if lower_phrase in _GREEN_EN_PHRASES or (len(words) == 1 and words[0] in _GREEN_EN_PHRASES):
            return "green"
        # Multi-word English descriptions where every non-stop word is a green term (e.g. "public park", "urban green space")
        if any(w in {"park", "green", "greenspace", "forest", "garden", "meadow", "grass", "wetland", "plaza"} for w in words):
            if not any(w in {"industrial", "science", "tech", "business", "logistics", "office", "theme", "amusement", "car", "trailer", "rv"} for w in words):
                return "green"

    return "unknown"


def filter_green_space_gdf(
    lu_gdf: Optional[gpd.GeoDataFrame],
) -> Tuple[Optional[gpd.GeoDataFrame], Dict[str, Any]]:
    """Filter landuse GeoDataFrame to planning green space and return transparent classification stats."""
    if lu_gdf is None or lu_gdf.empty:
        return None, {
            "total_landuse_count": 0,
            "green_matched_count": 0,
            "non_green_count": 0,
            "unknown_count": 0,
            "unknown_values": [],
            "type_column": None,
        }

    col_lookup = {str(col).lower(): col for col in lu_gdf.columns}
    col_t = None
    for cand in _LANDUSE_TYPE_CANDIDATE_COLUMNS:
        if cand in col_lookup:
            col_t = col_lookup[cand]
            break

    total_n = int(len(lu_gdf))
    if col_t is None:
        return None, {
            "total_landuse_count": total_n,
            "green_matched_count": 0,
            "non_green_count": 0,
            "unknown_count": total_n,
            "unknown_values": ["<missing_landuse_type_column>"],
            "type_column": None,
        }

    green_mask: List[bool] = []
    non_green_count = 0
    unknown_count = 0
    unknown_values: List[str] = []
    seen_unknown: set = set()

    for raw_val in lu_gdf[col_t].tolist():
        cls = classify_landuse_green_space(raw_val)
        if cls == "green":
            green_mask.append(True)
        else:
            green_mask.append(False)
            if cls == "non_green":
                non_green_count += 1
            else:
                unknown_count += 1
                label = "" if raw_val is None else str(raw_val).strip()
                norm_label = label or "<empty>"
                if norm_label not in seen_unknown and len(unknown_values) < 50:
                    seen_unknown.add(norm_label)
                    unknown_values.append(norm_label)

    gdf_green = lu_gdf.loc[green_mask]
    matched_n = int(len(gdf_green))
    return (gdf_green if matched_n > 0 else None), {
        "total_landuse_count": total_n,
        "green_matched_count": matched_n,
        "non_green_count": non_green_count,
        "unknown_count": unknown_count,
        "unknown_values": unknown_values,
        "type_column": str(col_t),
    }

# Standard National Urban Planning CAD Layers (GB/T 城乡规划制图标准规范图层)
STANDARD_GB_LAYERS: Dict[str, Dict[str, Any]] = {
    "01_BOUNDARY": {
        "name": "01_BOUNDARY",
        "desc": "规划红线",
        "rgb": (255, 0, 0),         # Red
        "aci": 1,                   # AutoCAD Color Index 1 = Red
    },
    "02_EXISTING_BLDG": {
        "name": "02_EXISTING_BLDG",
        "desc": "保留建筑",
        "rgb": (200, 200, 200),     # Light Gray
        "aci": 8,                   # AutoCAD Color Index 8 = Dark Gray / 7 = White
    },
    "03_PROPOSED_BLDG": {
        "name": "03_PROPOSED_BLDG",
        "desc": "更新建筑",
        "rgb": (255, 215, 0),       # Yellow / Gold
        "aci": 2,                   # AutoCAD Color Index 2 = Yellow
    },
    "04_ROAD_CENTER": {
        "name": "04_ROAD_CENTER",
        "desc": "道路拓扑中心线",
        "rgb": (30, 144, 255),       # Dodger Blue
        "aci": 5,                   # AutoCAD Color Index 5 = Blue
    },
    "05_GREEN_SPACE": {
        "name": "05_GREEN_SPACE",
        "desc": "公园绿地",
        "rgb": (34, 139, 34),       # Forest Green
        "aci": 3,                   # AutoCAD Color Index 3 = Green
    },
}

# Mapping common layer keys / keywords to standard GB layers
LAYER_KEYWORD_MAPPING: List[Tuple[List[str], str]] = [
    (["01", "BOUNDARY", "REDLINE", "SCOPE", "红线", "范围", "边界"], "01_BOUNDARY"),
    (["03", "PROPOSED", "NEW_BLDG", "UPDATE_BLDG", "RENEWAL", "更新建筑", "新建建筑", "改造建筑"], "03_PROPOSED_BLDG"),
    (["02", "EXISTING", "RETAINED", "BUILDING", "BLDG", "FOOTPRINT", "保留建筑", "现状建筑", "建筑"], "02_EXISTING_BLDG"),
    (["04", "ROAD", "HIGHWAY", "STREET", "TRAFFIC", "RAIL", "道路", "路网", "车行", "慢行", "中心线"], "04_ROAD_CENTER"),
    (["05", "GREEN", "PARK", "LANDUSE_GREEN", "VEGETATION", "ECOLOGY", "绿地", "公园", "景观", "生态"], "05_GREEN_SPACE"),
]

# Legacy RGB fallback for landuse types
LANDUSE_RGB: Dict[str, Tuple[int, int, int]] = {
    "01_BOUNDARY": (255, 0, 0),
    "02_EXISTING_BLDG": (200, 200, 200),
    "03_PROPOSED_BLDG": (255, 215, 0),
    "04_ROAD_CENTER": (30, 144, 255),
    "05_GREEN_SPACE": (34, 139, 34),
    "R": (255, 215, 0),         # Residential - Yellow
    "RESIDENTIAL": (255, 215, 0),
    "C": (255, 69, 0),          # Commercial - Red
    "COMMERCIAL": (255, 69, 0),
    "M": (160, 82, 45),         # Industrial - Brown
    "G": (34, 139, 34),         # Park / Green - Green
    "PARK": (34, 139, 34),
    "U": (70, 130, 180),        # Utility - Blue
    "BUILDING": (200, 200, 200),
    "ROAD": (30, 144, 255),
}


def rgb_to_truecolor(r: int, g: int, b: int) -> int:
    """Converts RGB tuple to 24-bit DXF TrueColor integer (420 Group Code)."""
    return ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (b & 0xFF)


def normalize_layer_name(raw_name: str) -> str:
    """Normalize input layer name to standard GB layer if matched, or return uppercase clean string."""
    name_str = str(raw_name).strip()
    upper_name = name_str.upper()
    if upper_name in STANDARD_GB_LAYERS:
        return upper_name
    for keywords, target in LAYER_KEYWORD_MAPPING:
        if any(kw in upper_name for kw in keywords):
            return target
    return upper_name


def clean_dxf_string(val: Any) -> str:
    """Strictly cleans string for DXF to avoid newline injection that corrupts paired group codes."""
    if val is None:
        return ""
    s = str(val).replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("\t", " ")
    return s.strip()


def flatten_geometries(geom: Any) -> List[Tuple[str, Any]]:
    """
    Recursively expands complex geometries (MultiPolygon, MultiLineString,
    GeometryCollection, MultiPoint) into atomic elementary geometries.
    Returns list of ('polygon'|'line'|'point', elementary_geom).
    """
    if geom is None or geom.is_empty:
        return []

    geom_type = getattr(geom, "geom_type", "")
    items: List[Tuple[str, Any]] = []

    if geom_type == "Polygon":
        items.append(("polygon", geom))
    elif geom_type == "MultiPolygon":
        for part in geom.geoms:
            items.extend(flatten_geometries(part))
    elif geom_type == "LineString":
        items.append(("line", geom))
    elif geom_type == "MultiLineString":
        for part in geom.geoms:
            items.extend(flatten_geometries(part))
    elif geom_type == "Point":
        items.append(("point", geom))
    elif geom_type == "MultiPoint":
        for part in geom.geoms:
            items.extend(flatten_geometries(part))
    elif geom_type == "GeometryCollection":
        for part in geom.geoms:
            items.extend(flatten_geometries(part))
    else:
        if hasattr(geom, "geoms"):
            for part in geom.geoms:
                items.extend(flatten_geometries(part))
    return items


def project_gdf_to_metric(gdf: gpd.GeoDataFrame, target_crs: Optional[str] = None) -> gpd.GeoDataFrame:
    """
    Safely projects a GeoDataFrame from geographic coordinate system (e.g. EPSG:4326)
    to a projected metric coordinate system (UTM or CGCS2000) to ensure 1:1 isometric CAD scaling in meters.
    """
    if gdf is None or gdf.empty:
        return gdf

    is_geo = False
    if gdf.crs is not None:
        try:
            is_geo = gdf.crs.is_geographic
        except Exception:
            is_geo = False
    else:
        bounds = gdf.total_bounds
        if len(bounds) == 4:
            minx, miny, maxx, maxy = bounds
            if -180 <= minx <= 180 and -90 <= miny <= 90 and -180 <= maxx <= 180 and -90 <= maxy <= 90:
                is_geo = True

    if is_geo:
        if target_crs:
            return gdf.to_crs(target_crs)
        try:
            centroid = gdf.geometry.union_all().centroid
            lon, lat = centroid.x, centroid.y
        except AttributeError:
            centroid = gdf.unary_union.centroid
            lon, lat = centroid.x, centroid.y
        from src.engines.context_adaptive_engine import get_utm_epsg_for_coordinates
        epsg_code = get_utm_epsg_for_coordinates(lon, lat)
        return gdf.to_crs(epsg=epsg_code)

    return gdf


class VectorExporter:
    """Utility class to convert spatial GeoDataFrames into compliant AutoCAD DXF files and Shapefile bundles."""

    def __init__(self) -> None:
        self.last_export_report: Dict[str, Any] = {}

    def export_to_dxf(
        self,
        gdfs: Dict[str, gpd.GeoDataFrame],
        output_dxf_path: str,
        to_metric: bool = False,
        target_crs: Optional[str] = None,
        dxf_version: str = DEFAULT_DXF_VERSION,
    ) -> str:
        """
        Exports GeoDataFrames to a compliant ASCII DXF file with unified version, $DWGCODEPAGE,
        and byte encoding (AC1021 / UTF-8 by default, or legacy AC1015 / ANSI_936 strictly GBK-encoded),
        TABLES section, 24-bit TrueColor 420 codes, sanitized TEXT labels, modern LWPOLYLINE entities,
        and recursive MultiPolygon/MultiLineString geometry decomposition.
        """
        ver_key = (dxf_version or DEFAULT_DXF_VERSION).strip().upper()
        if ver_key not in DXF_VERSION_PROFILES:
            raise ValueError(
                f"Unsupported dxf_version={dxf_version!r}; choose one of {sorted(DXF_VERSION_PROFILES)}"
            )
        profile = DXF_VERSION_PROFILES[ver_key]
        acad_version = profile["acad_version"]
        codepage = profile["codepage"]
        file_encoding = profile["encoding"]

        os.makedirs(os.path.dirname(os.path.abspath(output_dxf_path)), exist_ok=True)

        if to_metric:
            processed_gdfs = {
                k: project_gdf_to_metric(v, target_crs) if v is not None and not v.empty else v
                for k, v in gdfs.items()
            }
        else:
            processed_gdfs = gdfs

        # Determine appropriate text height & metric flag
        is_metric_scale = bool(to_metric)
        if not is_metric_scale:
            for gdf in processed_gdfs.values():
                if gdf is not None and not gdf.empty:
                    b = gdf.total_bounds
                    if len(b) == 4 and (b[2] - b[0] > 10.0 or b[3] - b[1] > 10.0):
                        is_metric_scale = True
                        break
        default_text_height = 3.0 if is_metric_scale else 0.0005

        encoding_warnings: List[str] = []
        seen_warnings: set = set()
        replaced_char_count = 0
        exported_feature_counts: Dict[str, int] = {}

        def _prepare_text(raw_text: str) -> str:
            nonlocal replaced_char_count
            cleaned = clean_dxf_string(raw_text)
            if not cleaned:
                return ""
            safe_text, rep_cnt, warns = encode_dxf_text_for_codec(cleaned, file_encoding)
            if rep_cnt:
                replaced_char_count += rep_cnt
                for w in warns:
                    if w not in seen_warnings:
                        seen_warnings.add(w)
                        encoding_warnings.append(w)
            return safe_text

        entity_handle = 0x1000

        def _alloc_handle() -> str:
            nonlocal entity_handle
            h_hex = format(entity_handle, "X")
            entity_handle += 1
            return h_hex

        body_lines: List[str] = []
        body_lines.extend(self._dxf_tables(processed_gdfs, acad_version=acad_version))
        body_lines.extend(self._dxf_entities_start())

        for layer_key, gdf in processed_gdfs.items():
            if gdf is None or gdf.empty:
                continue

            cad_layer = normalize_layer_name(layer_key)
            layer_feat_cnt = 0
            n_rows = len(gdf)
            cols = gdf.columns

            geoms = gdf.geometry.tolist()
            fixed_tc: Optional[int] = (
                rgb_to_truecolor(*STANDARD_GB_LAYERS[cad_layer]["rgb"])
                if cad_layer in STANDARD_GB_LAYERS
                else None
            )
            default_layer_rgb = LANDUSE_RGB.get(cad_layer, (180, 180, 180))
            type_vals = gdf["type"].tolist() if "type" in cols else None
            btype_vals = gdf["building_type"].tolist() if "building_type" in cols else None
            h_vals = gdf["height_m"].tolist() if "height_m" in cols else None
            eh_vals = gdf["effective_height_m"].tolist() if "effective_height_m" in cols else None
            th_vals = gdf["thickness"].tolist() if "thickness" in cols else None
            name_vals = gdf["name"].tolist() if "name" in cols else None
            has_floor_cap = "Floor" in cols
            floor_cap_vals = gdf["Floor"].tolist() if has_floor_cap else None
            floor_low_vals = gdf["floor"].tolist() if (not has_floor_cap and "floor" in cols) else None
            far_vals = gdf["planned_far"].tolist() if "planned_far" in cols else None

            poly_to_dxf = self._polygon_to_dxf_polyline
            line_to_dxf = self._line_to_dxf_polyline
            point_to_dxf = self._point_to_dxf
            text_to_dxf = self._text_to_dxf
            extend_body = body_lines.extend
            delta = 1.0 if is_metric_scale else 0.0001

            for i in range(n_rows):
                geom = geoms[i]
                if geom is None or geom.is_empty:
                    continue

                if fixed_tc is not None:
                    tc = fixed_tc
                else:
                    raw_t = type_vals[i] if type_vals is not None else (
                        btype_vals[i] if btype_vals is not None else cad_layer
                    )
                    lu_type = str(raw_t).upper()
                    rgb = LANDUSE_RGB.get(lu_type, default_layer_rgb)
                    tc = rgb_to_truecolor(*rgb)

                raw_h = None
                if h_vals is not None and h_vals[i] is not None:
                    raw_h = h_vals[i]
                elif eh_vals is not None and eh_vals[i] is not None:
                    raw_h = eh_vals[i]
                elif th_vals is not None:
                    raw_h = th_vals[i]

                extrude_h: Optional[float] = None
                if raw_h is not None:
                    try:
                        h_val = float(raw_h)
                        if h_val > 0.0 and h_val == h_val:
                            extrude_h = h_val
                    except (TypeError, ValueError):
                        extrude_h = None

                atomic_geoms = flatten_geometries(geom)
                if atomic_geoms:
                    layer_feat_cnt += 1

                raw_name = name_vals[i] if name_vals is not None else None
                raw_floor = (
                    floor_cap_vals[i]
                    if floor_cap_vals is not None
                    else (floor_low_vals[i] if floor_low_vals is not None else None)
                )
                raw_far = far_vals[i] if far_vals is not None else None

                for gtype, gpart in atomic_geoms:
                    if gtype == "polygon":
                        extend_body(
                            poly_to_dxf(gpart.exterior.coords, cad_layer, tc, thickness=extrude_h, handle=_alloc_handle())
                        )

                        for interior in gpart.interiors:
                            extend_body(
                                poly_to_dxf(interior.coords, cad_layer, tc, thickness=extrude_h, handle=_alloc_handle())
                            )

                        label = ""
                        if raw_name is not None:
                            s_name = str(raw_name).strip()
                            if s_name and s_name.lower() != "nan":
                                label = s_name
                        if not label and raw_floor is not None:
                            s_floor = str(raw_floor).strip()
                            if s_floor and s_floor.lower() != "nan":
                                label = s_floor
                        if label:
                            if has_floor_cap and raw_floor is not None:
                                s_fc = str(raw_floor)
                                if s_fc.strip().lower() != "nan" and not s_fc.endswith("F"):
                                    label += f" ({raw_floor}F)"
                                elif extrude_h is not None and raw_far is not None:
                                    label += f" H={extrude_h:.1f}m FAR={float(raw_far):.2f}"
                            elif extrude_h is not None and raw_far is not None:
                                label += f" H={extrude_h:.1f}m FAR={float(raw_far):.2f}"
                            safe_label = _prepare_text(label)
                            if safe_label:
                                centroid = gpart.centroid
                                extend_body(
                                    text_to_dxf(centroid.x, centroid.y, safe_label, cad_layer, default_text_height, handle=_alloc_handle())
                                )

                    elif gtype == "line":
                        coords = list(gpart.coords)
                        extend_body(line_to_dxf(coords, cad_layer, tc, handle=_alloc_handle()))

                        if raw_name is not None:
                            s_name = str(raw_name)
                            if s_name.strip() and s_name.strip().lower() != "nan":
                                safe_label = _prepare_text(s_name)
                                if safe_label:
                                    mx, my = coords[len(coords) // 2]
                                    extend_body(
                                        text_to_dxf(mx, my, safe_label, cad_layer, default_text_height, handle=_alloc_handle())
                                    )

                    elif gtype == "point":
                        extend_body(point_to_dxf(gpart.x, gpart.y, cad_layer, tc, handle=_alloc_handle()))
                        if raw_name is not None:
                            s_name = str(raw_name)
                            if s_name.strip() and s_name.strip().lower() != "nan":
                                safe_label = _prepare_text(s_name)
                                if safe_label:
                                    extend_body(
                                        text_to_dxf(gpart.x + delta, gpart.y + delta, safe_label, cad_layer, default_text_height, handle=_alloc_handle())
                                    )

            exported_feature_counts[cad_layer] = exported_feature_counts.get(cad_layer, 0) + layer_feat_cnt

        body_lines.extend(self._dxf_entities_end(acad_version=acad_version))
        dxf_lines = self._dxf_header(
            acad_version=acad_version,
            codepage=codepage,
            is_metric=is_metric_scale,
            handseed_hex=format(entity_handle, "X"),
        )
        dxf_lines.extend(body_lines)

        # Encode strictly with the codec matching the declared $ACADVER / $DWGCODEPAGE (never mismatch!)
        payload_bytes = ("\n".join(dxf_lines) + "\n").encode(file_encoding, errors="strict")
        with open(output_dxf_path, "wb") as f:
            f.write(payload_bytes)

        self.last_export_report = {
            "acad_version": acad_version,
            "codepage": codepage,
            "encoding": file_encoding,
            "is_metric_scale": is_metric_scale,
            "replaced_char_count": replaced_char_count,
            "encoding_warnings": encoding_warnings,
            "exported_feature_counts": exported_feature_counts,
        }
        if encoding_warnings:
            for warn in encoding_warnings:
                logger.warning(warn)
        logger.info(
            "Successfully generated %s (%s / %s) DXF file: %s",
            acad_version, codepage, file_encoding, output_dxf_path,
        )
        return output_dxf_path

    def export_bundle(
        self,
        gdfs: Dict[str, gpd.GeoDataFrame],
        output_zip_path: str
    ) -> str:
        """
        Exports DXF and GeoJSON files bundled into a single ZIP archive.
        """
        os.makedirs(os.path.dirname(os.path.abspath(output_zip_path)), exist_ok=True)
        base_dir = os.path.dirname(output_zip_path)
        dxf_temp = os.path.join(base_dir, "temp_statutory_plan.dxf")

        self.export_to_dxf(gdfs, dxf_temp)

        with zipfile.ZipFile(output_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(dxf_temp, arcname="statutory_plan.dxf")
            for name, gdf in gdfs.items():
                if not gdf.empty:
                    zf.writestr(f"{name}.geojson", gdf.to_json())

        if os.path.exists(dxf_temp):
            os.remove(dxf_temp)

        return output_zip_path

    def _dxf_header(
        self,
        acad_version: str = DEFAULT_DXF_VERSION,
        codepage: str = "UTF-8",
        is_metric: bool = True,
        handseed_hex: str = "10000",
    ) -> List[str]:
        """DXF HEADER declaring consistent $ACADVER, $DWGCODEPAGE, $INSUNITS (6 = Meters), and $HANDSEED."""
        return [
            "0", "SECTION",
            "2", "HEADER",
            "9", "$ACADVER",
            "1", acad_version,
            "9", "$DWGCODEPAGE",
            "3", codepage,
            "9", "$INSUNITS",
            "70", "6" if is_metric else "0",
            "9", "$HANDSEED",
            "5", handseed_hex,
            "0", "ENDSEC",
        ]

    def _dxf_tables(
        self,
        gdfs: Dict[str, gpd.GeoDataFrame],
        acad_version: str = DEFAULT_DXF_VERSION,
    ) -> List[str]:
        """Generates AutoCAD-compliant TABLES and BLOCKS sections with full symbol tables and layer records."""
        active_layers = set(STANDARD_GB_LAYERS.keys())
        for k in gdfs.keys():
            norm_k = normalize_layer_name(k)
            if norm_k not in {"0", "Defpoints", "DEFPOINTS"}:
                active_layers.add(norm_k)

        scaffold = DXF_SCAFFOLDS[acad_version]
        lines = [
            scaffold["pre_layer_count"],
            str(2 + len(active_layers)),
            scaffold["base_layer_records"],
        ]

        h = 0x400
        for lname in sorted(active_layers):
            if lname in STANDARD_GB_LAYERS:
                info = STANDARD_GB_LAYERS[lname]
                rgb = info["rgb"]
                aci = info["aci"]
            else:
                rgb = LANDUSE_RGB.get(lname, (180, 180, 180))
                aci = 7

            tc = rgb_to_truecolor(*rgb)
            lines.extend([
                "0", "LAYER",
                "5", format(h, "X"),
                "330", "1",
                "100", "AcDbSymbolTableRecord",
                "100", "AcDbLayerTableRecord",
                "2", lname,
                "70", "0",
                "62", str(aci),
                "420", str(tc),
                "6", "Continuous",
                "370", "-3",
                "390", "13",
            ])
            if acad_version == "AC1021":
                lines.extend(["347", "21"])
            h += 1

        lines.append(scaffold["after_layers_through_blocks"])
        return lines

    def _dxf_entities_start(self) -> List[str]:
        return ["0", "SECTION", "2", "ENTITIES"]

    def _dxf_entities_end(self, acad_version: str = DEFAULT_DXF_VERSION) -> List[str]:
        return ["0", "ENDSEC", DXF_SCAFFOLDS[acad_version]["objects_through_eof"]]

    def _polygon_to_dxf_polyline(
        self,
        coords: List[tuple],
        layer: str,
        truecolor: int,
        thickness: Optional[float] = None,
        handle: str = "1000",
    ) -> List[str]:
        """Exports polygon boundary as AutoCAD LWPOLYLINE entity (with handle, owner, and optional Group 39 3D height)."""
        pts = list(coords)
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if not pts:
            return []
        lines = [
            "0", "LWPOLYLINE",
            "8", layer,
            "5", handle,
            "330", "17",
            "100", "AcDbEntity",
            "420", str(truecolor),
            "100", "AcDbPolyline",
            "90", str(len(pts)),
            "70", "1",  # 1 = Closed polyline
            "43", "0.0",
        ]
        if thickness is not None and thickness > 0.0:
            lines.extend(["39", str(round(float(thickness), 2))])
        for pt in pts:
            lines.extend([
                "10", str(round(float(pt[0]), 6)),
                "20", str(round(float(pt[1]), 6)),
            ])
        return lines

    def _line_to_dxf_polyline(self, coords: List[tuple], layer: str, truecolor: int, handle: str = "1000") -> List[str]:
        """Exports linestring as AutoCAD LWPOLYLINE entity."""
        pts = list(coords)
        if not pts:
            return []
        lines = [
            "0", "LWPOLYLINE",
            "8", layer,
            "5", handle,
            "330", "17",
            "100", "AcDbEntity",
            "420", str(truecolor),
            "100", "AcDbPolyline",
            "90", str(len(pts)),
            "70", "0",  # 0 = Open polyline
            "43", "0.0",
        ]
        for pt in pts:
            lines.extend([
                "10", str(round(float(pt[0]), 6)),
                "20", str(round(float(pt[1]), 6)),
            ])
        return lines

    def _point_to_dxf(self, x: float, y: float, layer: str, truecolor: int, handle: str = "1000") -> List[str]:
        return [
            "0", "POINT",
            "8", layer,
            "5", handle,
            "330", "17",
            "100", "AcDbEntity",
            "420", str(truecolor),
            "100", "AcDbPoint",
            "10", str(round(float(x), 6)),
            "20", str(round(float(y), 6)),
            "30", "0.0",
        ]

    def _text_to_dxf(self, x: float, y: float, text_str: str, layer: str, text_height: float = 3.0, handle: str = "1000") -> List[str]:
        clean_text = clean_dxf_string(text_str)
        if not clean_text:
            return []
        return [
            "0", "TEXT",
            "8", layer,
            "5", handle,
            "330", "17",
            "100", "AcDbEntity",
            "100", "AcDbText",
            "10", str(round(float(x), 6)),
            "20", str(round(float(y), 6)),
            "30", "0.0",
            "40", str(round(float(text_height), 4)),
            "1", clean_text,
            "100", "AcDbText",
        ]


def export_dxf_from_gdf(
    gdf: gpd.GeoDataFrame,
    output_dxf_path: str,
    layer_name: str = "01_BOUNDARY",
    to_metric: bool = True,
    target_crs: Optional[str] = None,
    dxf_version: str = DEFAULT_DXF_VERSION,
) -> str:
    """
    Exports a single GeoDataFrame to AutoCAD DXF (AC1021 UTF-8 by default; AC1015 GBK optional).
    Auto-projects to metric coordinate system (UTM or CGCS2000) by default to prevent micro-scale distortion in CAD.
    """
    exporter = VectorExporter()
    norm_layer = normalize_layer_name(layer_name)
    return exporter.export_to_dxf(
        {norm_layer: gdf},
        output_dxf_path,
        to_metric=to_metric,
        target_crs=target_crs,
        dxf_version=dxf_version,
    )


def export_multi_layer_dxf(
    gdfs: Dict[str, gpd.GeoDataFrame],
    output_dxf_path: str,
    to_metric: bool = True,
    target_crs: Optional[str] = None,
    dxf_version: str = DEFAULT_DXF_VERSION,
    report_out: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Exports multiple GeoDataFrames to a layered AutoCAD DXF (AC1021 UTF-8 by default; AC1015 GBK optional).
    Auto-projects to metric coordinate system (UTM or CGCS2000) by default.
    """
    exporter = VectorExporter()
    out_path = exporter.export_to_dxf(
        gdfs,
        output_dxf_path,
        to_metric=to_metric,
        target_crs=target_crs,
        dxf_version=dxf_version,
    )
    if report_out is not None:
        report_out.clear()
        report_out.update(exporter.last_export_report)
    return out_path


def export_universal_dxf(
    gdf_or_gdfs: Union[gpd.GeoDataFrame, Dict[str, gpd.GeoDataFrame]],
    output_path: str,
    target_crs: Optional[str] = None,
    dxf_version: str = DEFAULT_DXF_VERSION,
) -> str:
    """通用自适应 DXF 导出接口：自动识别坐标并映射至自适应 UTM 投影带，默认生成 AC1021 (UTF-8) DXF。"""
    exporter = VectorExporter()
    if isinstance(gdf_or_gdfs, gpd.GeoDataFrame):
        gdfs = {"01_BOUNDARY": gdf_or_gdfs}
    else:
        gdfs = gdf_or_gdfs
    return exporter.export_to_dxf(
        gdfs,
        output_path,
        to_metric=True,
        target_crs=target_crs,
        dxf_version=dxf_version,
    )


