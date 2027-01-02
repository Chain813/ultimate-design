"""Read-only parcel observations. The render cache is not a source of evidence."""
import hashlib
import json
import math
from collections import Counter


SCHEMA = "parcel-intersections-v1"


class AmbiguousPlotID(ValueError):
    """A previously imported parcel layer cannot identify individual plots."""


def columns(db, table):
    return {r[0] for r in db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='main' AND table_name=?",
        [table],
    ).fetchall()}


def observations(db, tables, factors):
    """Aggregate separately: no cross products, neighbours, fallback means or imputed heights."""
    building = columns(db, "buildings")
    floor = "source_floor" if "source_floor" in building else "NULL::DOUBLE"
    height = "source_height" if "source_height" in building else "NULL::DOUBLE"
    hist = "source_hist" if "source_hist" in building else "NULL::BOOLEAN"
    traffic = "source_pair" in columns(db, "traffic")
    nlp = "score_origin" in columns(db, "nlp")
    syntax = {"geom", "int_rn"} <= columns(db, "road_syntax_v2")
    missing = [k for k in ("buildings", "poi", "gvi", "traffic") if not tables.get(k)]
    # All expressions, identifiers and predicates below are static, never supplied by a client.
    observations_sql = """
        SELECT p.plot_id, p.name, COALESCE(NULLIF(NULLIF(p.shape_area, 0), 500),
               ST_Area_Spheroid(ST_FlipCoordinates(p.geom))) area_m2,
               (p.min_lat+p.max_lat)/2 center_lat,
               sha256(ST_AsWKB(p.geom)) AS shape_id,
               (SELECT COUNT(*) FROM poi WHERE ST_Intersects(p.geom, poi.geom)) poi_count,
               b.*
        FROM plots p
        LEFT JOIN LATERAL (
            SELECT COUNT(*) bldg_count, SUM(a) footprint, COUNT(f) floor_samples,
                   AVG(f) avg_floor, SUM(f*a) gfa, AVG(h) existing_height_m,
                   COUNT(h) height_samples, COUNT(historical) hist_samples,
                   COUNT(*) FILTER (WHERE historical) hist_bldg_count
            FROM (
                SELECT ST_Area(ST_Intersection(p.geom,b.geom)) a, {floor} f,
                       {height} h, {hist} historical
                FROM buildings b WHERE ST_Intersects(p.geom,b.geom) AND NOT ST_Touches(p.geom,b.geom)
            ) inputs
        ) b ON true
        WHERE p.geom IS NOT NULL ORDER BY p.plot_id
    """
    query = observations_sql.format(floor=floor, height=height, hist=hist)
    cursor = db.execute(query)
    keys = [c[0] for c in cursor.description]
    rows = [dict(zip(keys, record, strict=True)) for record in cursor.fetchall()]
    by_id = {p["plot_id"]: p for p in rows}
    if len(by_id) != len(rows) or None in by_id:
        raise AmbiguousPlotID("地块编号重复或缺失，请修正 OBJECTID 后重新导入地块图层。")
    specs = {
        "gvi": {
            "gvi": "gvi", "svf": "svf", "enclosure": "enclosure", "clutter": "clutter",
        },
        "traffic": {
            "traffic_load": "CASE WHEN source_pair THEN volume*(1+congestion) END" if traffic else "NULL::DOUBLE",
        },
        "nlp": {
            "sentiment": "CASE WHEN score_origin='field' THEN sentiment END" if nlp else "NULL::DOUBLE",
        },
    }
    if syntax:
        specs["road_syntax_v2"] = {"syntax_int": "int_rn"}
    for table, metrics in specs.items():
        expr = []
        for key, value in metrics.items():
            condition = f"isfinite({value})"
            if key in ("gvi", "svf"):
                condition += f" AND {value} BETWEEN 0 AND 100"
            expr.extend(f"{op}({value}) FILTER (WHERE {condition})" for op in ("avg", "count"))
        result = db.execute(f"""
            SELECT p.plot_id, {', '.join(expr)} FROM plots p
            LEFT JOIN {table} s ON ST_Intersects(p.geom,s.geom)
            WHERE p.geom IS NOT NULL GROUP BY p.plot_id
        """).fetchall()
        for pid, *fields in result:
            for i, key in enumerate(metrics):
                sample = {"traffic_load": "traffic", "syntax_int": "syntax"}.get(key, key)
                by_id[pid][key+"_mean"] = fields[i*2]
                by_id[pid][sample+"_samples"] = fields[i*2+1]

    for p in rows:
        area = float(p["area_m2"])
        scale = factors(round(float(p.pop("center_lat")), 6))[2]
        fp, gfa = p.pop("footprint"), p.pop("gfa")
        count = p["bldg_count"]
        if "buildings" in missing:
            p["bldg_count"] = None
        if "poi" in missing:
            p["poi_count"] = None
        if not count or count != p["hist_samples"]:
            p["hist_bldg_count"] = None
        if not syntax:
            p.update(syntax_int_mean=None, syntax_samples=0)
        if not count or count != p["floor_samples"]:
            gfa = p["avg_floor"] = None
        p.update(
            area_m2=area, area_ha=area / 10000, missing_layers=missing, observation_schema=SCHEMA,
            poi_density=None if p["poi_count"] is None or area <= 0 else round(10000 * p["poi_count"]/area, 2),
            footprint_sum_m2=round(fp*scale, 2) if fp is not None else None,
            gfa_sum_m2=round(gfa*scale, 2) if gfa is not None else None,
            bcr=round(fp*scale/max(1.0, area), 4) if fp is not None else None,
            far=round(gfa*scale/max(1.0, area), 4) if gfa is not None else None,
            nlp_sentiment_mean=p["sentiment_mean"],
            provenance={"floor": "input_only" if "source_floor" in building else "unknown",
                        "height": "input_only" if "source_height" in building else "unknown",
                        "traffic": "input_only" if traffic else "unknown",
                        "sentiment": "input_only" if nlp else "unknown",
                        "syntax": "computed" if syntax else "unavailable"},
        )
        p["missing_metrics"] = [k for k in INPUTS if p[k] is None]
        p["missing_observations"] = list(p["missing_metrics"])
        p["observation_id"] = hashlib.sha256(json.dumps(p, sort_keys=True, allow_nan=False).encode()).hexdigest()
        p["plot_shape_id"] = p.pop("shape_id")
    return rows


# Same six score functions, units, thresholds and 65:35 blend as the original engine.
RULES = (
    ("far_gap", "土地开发潜力", ("area_m2", "far"),
     lambda area_m2, far: min(98.0, max(40.0, (max(0.2, 2.6 - min(2.4, far)) / 2.6 * 55.0) + min(1.0, area_m2 / 140000.0) * 43.0))),
    ("bldg_density", "建筑更新迫切度", ("bcr", "avg_floor"),
     lambda bcr, avg_floor: min(98.0, max(42.0, min(1.0, bcr / 0.55) * 45.0 + (max(0.2, 6.0 - min(5.5, avg_floor)) / 6.0) * 50.0))),
    ("poi_vitality", "商业业态活力", ("poi_count", "poi_density"),
     lambda poi_cnt, poi_den: min(98.0, max(45.0, min(1.0, poi_cnt / 45.0) * 52.0 + min(1.0, poi_den / 18.0) * 44.0))),
    ("green_quality", "绿视与微气候", ("gvi_mean", "svf_mean"),
     lambda gvi_mean, svf_mean: min(98.0, max(40.0, (1.0 - min(0.85, gvi_mean / 32.0)) * 62.0 + (1.0 - min(0.85, svf_mean / 75.0)) * 34.0))),
    ("traffic_access", "交通可达性", ("syntax_int_mean", "traffic_load_mean"),
     lambda syntax_mean, traffic_mean: min(98.0, max(45.0, min(1.0, syntax_mean / 1.8) * 54.0 + min(1.0, traffic_mean / 1100.0) * 42.0))),
    ("sentiment", "公众舆情期望", ("nlp_sentiment_mean", "hist_bldg_count"),
     lambda nlp_mean, hist_cnt: min(98.0, max(48.0, min(1.0, max(0.1, nlp_mean)) * 68.0 + min(1.0, (hist_cnt + 2.0) / 15.0) * 28.0))),
)
INPUTS = [key for _, _, keys, _ in RULES for key in keys]
ALIASES = {
    "land_potential": "far_gap", "spatial_potential": "far_gap",
    "urgency": "bldg_density", "building_urgency": "bldg_density", "w_soc": "bldg_density",
    "social_demand": "poi_vitality", "w_poi": "poi_vitality",
    "green_svf": "green_quality", "env_quality": "green_quality", "w_env": "green_quality",
    "syntax": "traffic_access", "syntax_access": "traffic_access",
}


def score(rows, defaults, weights=None, overrides=None):
    requested = defaults if weights is None else weights
    mapped = {}
    for name, v in requested.items():
        key = ALIASES.get(name, name)
        if (key not in defaults or key in mapped or isinstance(v, bool)
                or not math.isfinite(float(v)) or float(v) < 0):
            raise ValueError("存在无效、重复或未知权重。")
        mapped[key] = float(v)
    total = sum(mapped.values())
    if not math.isfinite(total) or total <= 0:
        raise ValueError("权重合计必须大于零。")
    w = {k: mapped.get(k, 0.0) / total for k in defaults}
    overrides = overrides or {}
    if set(overrides) - {str(p["plot_id"]) for p in rows}:
        raise ValueError("仿真地块不属于当前工程。")
    simulated = any(overrides.values())
    ranking, incomplete = [], []
    for p in rows:
        values = dict(p)
        for key, v in overrides.get(str(p["plot_id"]), {}).items():
            if (key not in ("gvi", "far", "bcr") or isinstance(v, bool) or not isinstance(v, (float, int))
                    or not math.isfinite(v) or v < 0 or (key != "far" and v > 1)):
                raise ValueError("仿真参数无效。")
            name = "gvi_mean" if key == "gvi" else key
            if p[name] is not None:
                values[name] = v*100 if key == "gvi" else v
        parts, radar, missing = {}, {}, []
        for dim, label, keys, fn in RULES:
            required = "traffic_access" if dim == "sentiment" else dim
            invalid = [k for k in keys if values[k] is None or not math.isfinite(values[k])]
            if invalid:
                if w[required] > 0:
                    missing.extend(invalid)
                continue
            parts[dim] = fn(*(values[k] for k in keys))
            radar[label] = round(parts[dim], 1)
        row = {**p, "missing_metrics": missing, "radar": radar, "simulated": simulated,
               "comparable": False, "rank": None, "mpi_score": None, "component_scores": dict(parts)}
        if missing or p["missing_layers"]:
            incomplete.append(row)
            continue
        if w["traffic_access"]:
            parts["traffic_access"] = 0.65*parts["traffic_access"] + 0.35*parts["sentiment"]
        row.update(mpi_score=round(sum(v*parts[k] for k, v in w.items() if v), 1),
                   comparable=not simulated)
        ranking.append(row)
    ranking.sort(key=lambda p: (-p["mpi_score"], p["plot_id"]))
    eligible = []
    if incomplete:
        eligible, ranking = ranking, []
        for row in eligible:
            row.update(comparable=False, priority="数据未齐，暂不排名")
    names = Counter(p["name"] for p in ranking)
    for i, p in enumerate(ranking, 1):
        p["rank"] = i
        p["priority"] = ("P1 优先更新" if i == 1 or p["mpi_score"] >= 80 else
                         "P2 重点更新" if p["mpi_score"] >= 70 else "P3 渐进更新")
    return {
        "ranking": ranking, "eligible_scores": eligible, "incomplete": incomplete,
        "weights": w, "simulated": simulated,
        "weights_source": "preset" if weights is None else "provided",
        "sentiment_policy": "field_only" if not simulated else "simulation",
        "missing_metrics": sorted({k for p in incomplete for k in p["missing_metrics"]}),
        "missing_layers": sorted({k for p in incomplete for k in p["missing_layers"]}),
        "top_plot": ranking[0] if ranking else {}, "top_score": ranking[0]["mpi_score"] if ranking else None,
        "radar_by_plot": {p["name"]: p["radar"] for p in ranking if names[p["name"]] == 1},
        "radar_by_plot_id": {str(p["plot_id"]): p["radar"] for p in ranking},
    }
