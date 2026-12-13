"""Canonical project paths for app/pages/tools usage."""


from pathlib import Path
import os

from .loader import load_global_config
from .runtime import project_root

ROOT_DIR = project_root()
DATA_DIR = ROOT_DIR / "data"
CSV_DIR = DATA_DIR / "csv"
GIS_DIR = DATA_DIR / "gis"
CUSTOM_SITE_DIR = DATA_DIR / "custom_site"
CUSTOM_SITE_CONFIG = ROOT_DIR / "config" / "custom_site.json"
BACKUP_CHANGCHUN_DIR = GIS_DIR / "backup_changchun_default"
ASSETS_DIR = ROOT_DIR / "assets"
STATIC_DIR = ROOT_DIR / "static"
DOCS_DIR = ROOT_DIR / "docs"
META_DIR = DATA_DIR / "meta"
STREETVIEW_DIR = DATA_DIR / "streetview"


def get_writable_data_root() -> Path | None:
    """Return isolated writable user data root when running as a packaged desktop app (e.g. under Program Files)."""
    raw = os.environ.get("UD_USER_DATA_DIR", "").strip()
    if raw:
        p = Path(raw)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return None


def get_writable_user_data_dir() -> Path:
    """Return always-valid writable user data directory (`UD_USER_DATA_DIR` if packaged, else `DATA_DIR`)."""
    user_root = get_writable_data_root()
    out = user_root if user_root else DATA_DIR
    out.mkdir(parents=True, exist_ok=True)
    return out


def get_writable_output_dir() -> Path:
    """Return writable output directory (isolated in %APPDATA% when packaged, or repo/output in dev mode)."""
    user_root = get_writable_data_root()
    out = (user_root / "output") if user_root else (ROOT_DIR / "output")
    out.mkdir(parents=True, exist_ok=True)
    return out


def get_writable_projects_dir() -> Path:
    """Return writable DuckDB multi-project directory."""
    user_root = get_writable_data_root()
    proj = (user_root / "projects") if user_root else (DATA_DIR / "projects")
    proj.mkdir(parents=True, exist_ok=True)
    return proj


def get_writable_streetview_dir() -> Path:
    """Return writable streetview storage directory for user-fetched BYOK Baidu Panorama images."""
    user_root = get_writable_data_root()
    sv = (user_root / "streetview") if user_root else STREETVIEW_DIR
    sv.mkdir(parents=True, exist_ok=True)
    return sv


def get_writable_gis_downloads_dir() -> Path:
    """Return writable directory for downloaded China OSM & administrative boundary packs."""
    user_root = get_writable_data_root()
    dl = (user_root / "gis_downloads") if user_root else (DATA_DIR / "gis_downloads")
    dl.mkdir(parents=True, exist_ok=True)
    return dl

# Backward-compatible aliases
SHP_DIR = GIS_DIR

config = load_global_config()

def _get_conf_path(key: str, default: Path) -> Path:
    val = config.get("data", {}).get(key)
    if val:
        p = Path(val)
        return p if p.is_absolute() else ROOT_DIR / p
    return default

DATA_FILES = {
    "poi": _get_conf_path("poi_data", CSV_DIR / "Changchun_POI_Real.csv"),
    "poi_secondary": _get_conf_path("poi_secondary_data", CSV_DIR / "Changchun_POI_Baidu_New.csv"),
    "traffic": _get_conf_path("traffic_data", CSV_DIR / "Changchun_Traffic_Real.csv"),
    "nlp": _get_conf_path("nlp_raw_data", CSV_DIR / "CV_NLP_RawData.csv"),
    "gvi": _get_conf_path("gvi_results", CSV_DIR / "GVI_Results_Analysis.csv"),
    "points": _get_conf_path("precise_points", CSV_DIR / "Changchun_Precise_Points.xlsx"),
    "rag": _get_conf_path("rag_knowledge_path", DATA_DIR / "rag_knowledge.json"),
}

GIS_FILES = {
    "boundary": _get_conf_path("boundary_scope", GIS_DIR / "Boundary_Scope.geojson"),
    "plots": _get_conf_path("key_plots", GIS_DIR / "Key_Plots_District.json"),
    "buildings": _get_conf_path("building_footprints", GIS_DIR / "Building_Footprints.geojson"),
    "roads": _get_conf_path("roads", GIS_DIR / "road_clipped.geojson"),
    "rails": _get_conf_path("rails", GIS_DIR / "rail_clipped.geojson"),
    "landuse": _get_conf_path("landuse", GIS_DIR / "landuse_clipped.geojson"),
    "protected": _get_conf_path("protected_buildings", STATIC_DIR / "protected_buildings.geojson"),
}

# Backward-compatible alias
SHP_FILES = GIS_FILES

# ==========================================
# 🌐 Web Static Routing Configuration
# ==========================================
# IMPORTANT: Streamlit's static serving behavior varies between local, Docker, and Cloud.
# 1. Locally, it often serves at /static/.
# 2. In Docker/Cloud, it may serve at /app/static/.
# 3. We use /app/static/ as the base, but map3d_standalone.html now includes
#    an automatic 404 fallback to /static/ for maximum resilience on Streamlit Cloud.
STATIC_URL_PREFIX = "/app/static/"

def get_static_url(filename: str, cache_bust: bool = False) -> str:
    """
    Safely generates the internal URL routing path for a static asset.
    Example: get_static_url('buildings.geojson') -> '/app/static/buildings.geojson'
    When cache_bust=True, appends '?v={mtime}' so the browser reloads updated GeoJSONs.
    """
    base_url = f"{STATIC_URL_PREFIX}{filename}"
    if cache_bust:
        try:
            asset_path = STATIC_DIR / filename
            if asset_path.exists():
                mtime = int(asset_path.stat().st_mtime)
                return f"{base_url}?v={mtime}"
        except Exception:
            pass
    return base_url

# ==========================================
# 🧭 Single Source of Truth for Page Routes
# ==========================================
PAGE_ROUTES = {
    "00": "/01_全息空间诊断与数据沙盘?sub=assets",
    "01": "/01_全息空间诊断与数据沙盘?sub=assets",
    "02": "/01_全息空间诊断与数据沙盘?sub=assets",
    "03": "/01_全息空间诊断与数据沙盘?sub=assets",
    "04": "/01_全息空间诊断与数据沙盘?sub=diagnosis",
    "05": "/01_全息空间诊断与数据沙盘?sub=diagnosis",
    "06": "/02_多主体博弈与空间AIGC工坊?sub=strategy",
    "07": "/02_多主体博弈与空间AIGC工坊?sub=strategy",
    "08": "/02_多主体博弈与空间AIGC工坊?sub=master_plan",
    "09": "/03_数字图则与工程交付枢纽?sub=systems",
    "10": "/02_多主体博弈与空间AIGC工坊?sub=aigc",
    "11": "/03_数字图则与工程交付枢纽?sub=timing",
    "12": "/03_数字图则与工程交付枢纽?sub=guideline",
    "13": "/03_数字图则与工程交付枢纽?sub=delivery",
    "14": "/01_全息空间诊断与数据沙盘?sub=datav",
    "15": "/02_多主体博弈与空间AIGC工坊?sub=aigc_studio",
    "16": "/03_数字图则与工程交付枢纽?sub=skill",
}
