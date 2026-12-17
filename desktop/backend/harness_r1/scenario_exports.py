"""Portable GIS interchange: one editable layer per kind, both alternatives."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely.geometry import shape

from .scenarios import ScenarioError, _json


def _readable_fields(record, variant, feature):
    props = feature["properties"]
    metrics = record["variants"][variant]["receipt"].get("metrics") or {}
    stamp = record["stamp"]
    attrs = {
        "run_id": record["run_id"], "variant": variant, "revision": record["revision"],
        "feature_ref": feature["id"], "kind": props["kind"],
        "candidate_ref": props["candidate_ref"], "source_ref": props["source_ref"],
        "mode": props.get("mode", ""), "evidence_refs": _json(props["evidence_refs"]),
        "input_digest": stamp["input_digest"], "rule_set_id": stamp["rule_set_id"],
        "boundary_revision": stamp["boundary_revision"], "project_version": stamp["project_version"],
        "snapshot_sha256": record["digest"], "adopted": record["adopted_variant"] == variant,
        "planning_only": True,
    }
    # Copy the GIS receipt's projected measurements exactly. Do not substitute
    # a different CRS/geodesic algorithm or silently coerce missing data to zero.
    if metrics.get("analysis_crs"):
        attrs["analysis_crs"] = metrics["analysis_crs"]
    if props["kind"] == "service_use" and metrics.get("service_use_area_m2") is not None:
        attrs["area_m2"] = metrics["service_use_area_m2"]
    if props["kind"] == "walk_link" and metrics.get("proposed_walk_m") is not None:
        attrs["length_m"] = metrics["proposed_walk_m"]
    if props["kind"] == "walk_link" and "path_origin" in props:
        attrs["path_origin"] = props["path_origin"]
    coverage = metrics.get("coverage") or {}
    for key in ("basis", "total", "covered", "unknown", "ratio"):
        if coverage.get(key) is not None:
            attrs["coverage_" + key] = coverage[key]
    for name in ("width_m", "height_m", "capacity"):
        if type(props.get(name)) in (float, int):
            attrs[name] = props[name]
    return attrs


def _gpkg(rows):
    import geopandas as gpd
    import pyogrio

    with TemporaryDirectory(prefix="ud-r1-vector-") as temp:
        path = Path(temp) / "scenarios.gpkg"
        for layer in ("entrance", "walk_link", "service_use"):
            selected = [(f, a) for f, a in rows if a["kind"] == layer]
            frame = gpd.GeoDataFrame(
                [{**a, "properties_json": _json(f["properties"])} for f, a in selected],
                geometry=[shape(f["geometry"]) for f, _ in selected],
                crs="EPSG:4326",
            )
            mixed = frame.geom_type.nunique() > 1
            pyogrio.write_dataframe(frame, path, layer=layer, driver="GPKG",
                                    promote_to_multi=False, geometry_type="Unknown" if mixed else None)
        if path.stat().st_size > 64 * 1024 * 1024:
            raise ScenarioError("EXPORT_TOO_LARGE", 413)
        # Round-trip *after* every layer has been written so accidental layer replacement fails.
        for layer in ("entrance", "walk_link", "service_use"):
            df = pyogrio.read_dataframe(path, layer=layer).sort_values("variant")
            expected = [(f, a) for f, a in rows if a["kind"] == layer]
            if not df.crs or df.crs.to_epsg() != 4326 or len(df) != len(expected):
                raise ScenarioError("GPKG_READBACK_FAILED", 500)
            for item, (feature, attrs) in zip(df.itertuples(), expected, strict=True):
                if (any(getattr(item, key) != v for key, v in attrs.items())
                        or json.loads(item.properties_json) != feature["properties"]
                        or not item.geometry.normalize().equals_exact(shape(feature["geometry"]).normalize(), 1e-9)):
                    raise ScenarioError("GPKG_READBACK_FAILED", 500)
        return path.read_bytes()


def export_pair(record, format="gpkg"):
    """Return raw GIS files; local survey, model trace and credentials are never embedded."""
    rows = [(feature, _readable_fields(record, variant, feature))
            for variant in ("A", "B") for feature in record["variants"][variant]["features"]["features"]]
    if format == "geojson":
        return _json({"type": "FeatureCollection", "features": [
            {**f, "properties": {**f["properties"], **attrs, "evidence_refs": f["properties"]["evidence_refs"]}}
            for f, attrs in rows
        ]}).encode("utf-8")
    if format != "gpkg":
        raise ScenarioError("UNSUPPORTED_EXPORT")
    return _gpkg(rows)
