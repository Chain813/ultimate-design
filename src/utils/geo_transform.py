import math

X_PI = 3.14159265358979324 * 3000.0 / 180.0
PI = 3.1415926535897932384626
A = 6378245.0
EE = 0.00669342162296594323


def _transformlat(lng, lat):
    ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat + 0.1 * lng * lat + 0.2 * math.sqrt(abs(lng))
    ret += (20.0 * math.sin(6.0 * lng * PI) + 20.0 * math.sin(2.0 * lng * PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lat * PI) + 40.0 * math.sin(lat / 3.0 * PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(lat / 12.0 * PI) + 320 * math.sin(lat * PI / 30.0)) * 2.0 / 3.0
    return ret


def _transformlng(lng, lat):
    ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + 0.1 * lng * lat + 0.1 * math.sqrt(abs(lng))
    ret += (20.0 * math.sin(6.0 * lng * PI) + 20.0 * math.sin(2.0 * lng * PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lng * PI) + 40.0 * math.sin(lng / 3.0 * PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(lng / 12.0 * PI) + 300.0 * math.sin(lng / 30.0 * PI)) * 2.0 / 3.0
    return ret


def bd09_to_gcj02(bd_lon, bd_lat):
    x = bd_lon - 0.0065
    y = bd_lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * X_PI)
    gg_lng = z * math.cos(theta)
    gg_lat = z * math.sin(theta)
    return gg_lng, gg_lat


def gcj02_to_wgs84(lng, lat):
    dlat = _transformlat(lng - 105.0, lat - 35.0)
    dlng = _transformlng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * PI
    magic = math.sin(radlat)
    magic = 1 - EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((A * (1 - EE)) / (magic * sqrtmagic) * PI)
    dlng = (dlng * 180.0) / (A / sqrtmagic * math.cos(radlat) * PI)
    mglat = lat + dlat
    mglng = lng + dlng
    return lng * 2 - mglng, lat * 2 - mglat


def bd09_to_wgs84(bd_lon, bd_lat):
    lon, lat = bd09_to_gcj02(bd_lon, bd_lat)
    return gcj02_to_wgs84(lon, lat)


def out_of_china_gcj02(lng: float, lat: float) -> bool:
    """Return True when coordinates lie outside Mainland China's GCJ-02 obfuscation envelope.

    Excludes Taiwan main island (120.0-122.4E, 21.7-25.6N), Penghu archipelago
    (119.25-119.75E, 23.1-23.85N — safely clear of Mainland Fujian coast like Pingtan/Fuqing),
    and distant South China Sea reefs below 18.0N.
    """
    if not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271):
        return True
    # Taiwan main island & eastern islets (avoid Mainland Fujian coast west of 120.0E north of 24.0N)
    if 120.0 <= lng <= 122.4 and 21.7 <= lat <= 25.6:
        return True
    # Penghu archipelago in Taiwan Strait (clear of Mainland Fujian)
    if 119.25 <= lng <= 119.75 and 23.1 <= lat <= 23.85:
        return True
    # Distant South China Sea reefs / ten-dash line segments south of Hainan
    if lat < 18.0:
        return True
    return False


def gcj02_to_wgs84_safe(lng: float, lat: float) -> tuple[float, float]:
    """Convert GCJ-02 to WGS-84 while preserving unshifted Taiwan and distant maritime coords."""
    if out_of_china_gcj02(float(lng), float(lat)):
        return float(lng), float(lat)
    w_lng, w_lat = gcj02_to_wgs84(float(lng), float(lat))
    return float(w_lng), float(w_lat)


def _transform_coord_tree(coords):
    """Recursively convert nested GeoJSON coordinate arrays from GCJ-02 to WGS-84 safely."""
    if not isinstance(coords, (list, tuple)) or not coords:
        return coords
    first = coords[0]
    if isinstance(first, (int, float)) and len(coords) >= 2:
        w_lng, w_lat = gcj02_to_wgs84_safe(float(coords[0]), float(coords[1]))
        if len(coords) > 2:
            return [round(w_lng, 7), round(w_lat, 7), *coords[2:]]
        return [round(w_lng, 7), round(w_lat, 7)]
    return [_transform_coord_tree(item) for item in coords]


def transform_geojson_gcj02_to_wgs84(geojson_obj: dict) -> dict:
    """Return a deep-converted copy of a GeoJSON FeatureCollection/Feature in WGS-84."""
    import copy

    out = copy.deepcopy(geojson_obj)

    def _convert_geom(geom: dict | None) -> None:
        if not isinstance(geom, dict):
            return
        gtype = geom.get("type")
        if gtype == "GeometryCollection":
            for sub in geom.get("geometries") or []:
                _convert_geom(sub)
        elif "coordinates" in geom:
            geom["coordinates"] = _transform_coord_tree(geom["coordinates"])

    def _convert_feature(feat: dict) -> None:
        if not isinstance(feat, dict):
            return
        props = feat.get("properties")
        # Taiwan (710000) is already WGS-84 in DataV; preserve untouched including outer islets
        if isinstance(props, dict) and str(props.get("adcode") or "").startswith("71"):
            return
        _convert_geom(feat.get("geometry"))
        if isinstance(props, dict):
            for key in ("center", "centroid"):
                val = props.get(key)
                if isinstance(val, (list, tuple)) and len(val) >= 2 and isinstance(val[0], (int, float)):
                    w_lng, w_lat = gcj02_to_wgs84_safe(float(val[0]), float(val[1]))
                    props[key] = [round(w_lng, 6), round(w_lat, 6)]

    if out.get("type") == "FeatureCollection":
        for feat in out.get("features") or []:
            _convert_feature(feat)
    elif out.get("type") == "Feature":
        _convert_feature(out)
    elif "coordinates" in out or out.get("type") == "GeometryCollection":
        _convert_geom(out)
    return out
