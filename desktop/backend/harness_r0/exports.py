"""R0 local, revision-bound geometry exports. No model calls or workspace edits."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from shapely.geometry import mapping, shape


EXPORT_FORMATS = ("gpkg", "png", "geojson")
MAX_FEATURES = 10000
MAX_BYTES = 64 * 1024 * 1024
MANIFEST_VERSION = "ultimate-design.harness-package.v1"


def _json(data):
    return json.dumps(data, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _features(collection):
    if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection":
        raise ValueError("Expected FeatureCollection")
    items = collection.get("features")
    if not isinstance(items, list) or len(items) > MAX_FEATURES:
        raise ValueError("Exceeded feature budget")
    rows = []
    for row in items:
        if not isinstance(row, dict) or row.get("type") != "Feature":
            raise ValueError("Expected valid Feature")
        ge = shape(row["geometry"])
        if ge.is_empty or not ge.is_valid:
            raise ValueError("Empty or invalid geometry")
        if not (-180 <= ge.bounds[0] <= ge.bounds[2] <= 180 and -90 <= ge.bounds[1] <= ge.bounds[3] <= 90):
            raise ValueError("Expected longitude/latitude WGS84")
        props = row.get("properties") or {}
        if not isinstance(props, dict):
            raise ValueError("Expected properties dictionary")
        rows.append((ge, props, row.get("id")))
    return rows


def _fc(rows):
    result = []
    for g, p, fid in rows:
        row = {"type": "Feature", "geometry": mapping(g), "properties": p}
        if fid is not None:
            row["id"] = fid
        result.append(row)
    return {"type": "FeatureCollection", "features": result}


def _groups(collections, boundary):
    for label, col in collections.items():
        if label not in ("A", "B", "C", "D"):
            raise ValueError("Unexpected variant")
        yield label, _features(col)
    if boundary is not None:
        yield "boundary", _features({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"role": "study_boundary"}, "geometry": boundary}
        ]})


def _manifest(receipt, source_mode):
    if source_mode not in ("manual", "fixture", "configured_model"):
        raise ValueError("Unknown source mode")
    # Keep source references, not a local path, prompt, original narrative or API credential.
    return {
        "schema": MANIFEST_VERSION,
        "snapshot_ref": receipt["snapshot_ref"],
        "artifact_ref": receipt["artifact_ref"],
        "scope_ref": receipt["scope_ref"],
        "action_set_sha256": receipt.get("action_set_sha256"),
        "metrics_rev": receipt.get("metrics_rev"),
        "ruleset_rev": receipt.get("ruleset_rev"),
        "evidence_refs": list(receipt.get("evidence_refs") or ()),
        "crs": "OGC:CRS84",
        "coordinate_order": ["longitude", "latitude"],
        "source_mode": source_mode,
        "synthetic": source_mode == "fixture",
        "notice": "Conceptual planning only; not an approval or land survey.",
    }


def gpkg_package(receipt, collections, boundary, source_mode):
    import geopandas as gpd
    import pyogrio

    if "w" not in pyogrio.list_drivers().get("GPKG", ""):
        raise ValueError("GDAL GeoPackage driver unavailable")
    meta = _manifest(receipt, source_mode)
    layers = []
    with TemporaryDirectory(prefix="ud-r0-export-") as folder:
        path = Path(folder) / "proposal.gpkg"
        for label, rows in _groups(collections, boundary):
            by_type = defaultdict(list)
            for i, (g, props, fid) in enumerate(rows):
                by_type[g.geom_type].append((i, g, _json(props), _json(fid)))
            for kind, members in sorted(by_type.items()):
                layer = f"{label.lower()}_{kind.lower()}"
                frame = gpd.GeoDataFrame({
                    "ud_order": [r[0] for r in members],
                    "ud_properties_json": [r[2] for r in members],
                    "ud_feature_id_json": [r[3] for r in members],
                }, geometry=[r[1] for r in members], crs="EPSG:4326")
                pyogrio.write_dataframe(frame, path, layer=layer, driver="GPKG")
                # Semantic round-trip includes type, coordinates, ordered IDs, JSON values and nulls.
                readback = pyogrio.read_dataframe(path, layer=layer).sort_values("ud_order")
                if (readback.crs is None or readback.crs.to_epsg() != 4326 or len(readback) != len(frame)
                        or list(readback.ud_order) != list(frame.ud_order)
                        or list(readback.ud_properties_json) != list(frame.ud_properties_json)
                        or list(readback.ud_feature_id_json) != list(frame.ud_feature_id_json)
                        or any(not old.equals_exact(new, 1e-9, normalize=True)
                               for old, new in zip(frame.geometry, readback.geometry, strict=True))):
                    raise ValueError(f"GeoPackage round-trip failed: {layer}")
                layers.append({"layer": layer, "variant": label, "geometry": kind, "count": len(frame)})
        if not layers:
            raise ValueError("No exportable geometry")
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Export exceeds 64 MiB")
        data = path.read_bytes()
        meta["entries"] = {"proposal.gpkg": {"sha256": sha256(data).hexdigest(), "size": len(data)}}
        meta["layers"] = layers
        canvas = BytesIO()
        with ZipFile(canvas, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("proposal.gpkg", data)
            archive.writestr("manifest.json", _json(meta).encode("utf-8"))
        return canvas.getvalue()


def read_gpkg_package(payload):
    """Only re-open our two-member package. No arbitrary archive extraction."""
    import pyogrio

    if len(payload) > MAX_BYTES:
        raise ValueError("Export exceeds 64 MiB")
    with ZipFile(BytesIO(payload)) as archive:
        files = archive.infolist()
        if (len(files) != 2 or {x.filename for x in files} != {"proposal.gpkg", "manifest.json"}
                or any(x.file_size > MAX_BYTES or x.flag_bits & 1 for x in files)
                or archive.getinfo("manifest.json").file_size > 128000):
            raise ValueError("Invalid Harness package")
        m = json.loads(archive.read("manifest.json"))
        b = archive.read("proposal.gpkg")
    if m.get("schema") != MANIFEST_VERSION or m.get("crs") != "OGC:CRS84":
        raise ValueError("Invalid Harness package metadata")
    if m.get("entries", {}).get("proposal.gpkg") != {"sha256": sha256(b).hexdigest(), "size": len(b)}:
        raise ValueError("GeoPackage SHA-256 mismatch")
    with TemporaryDirectory(prefix="ud-r0-read-") as folder:
        path = Path(folder) / "proposal.gpkg"
        path.write_bytes(b)
        listed = set(pyogrio.list_layers(path)[:, 0])
        declared = m["layers"]
        if len(declared) > 24 or len(declared) != len(listed) or {d["layer"] for d in declared} != listed:
            raise ValueError("Unexpected GeoPackage layers")
        by_label = defaultdict(list)
        for info in declared:
            layer = pyogrio.read_dataframe(path, layer=info["layer"], max_features=MAX_FEATURES + 1)
            if not layer.crs or layer.crs.to_epsg() != 4326 or len(layer) != info["count"] or len(layer) > MAX_FEATURES:
                raise ValueError("Layer CRS or count mismatch")
            by_label[info["variant"]].extend((int(i), geom, json.loads(props), json.loads(fid))
                for i, geom, props, fid in zip(layer.ud_order, layer.geometry, layer.ud_properties_json,
                                              layer.ud_feature_id_json, strict=True))
        unpacked = {}
        for label, rows in by_label.items():
            if len(rows) > MAX_FEATURES or sorted(x[0] for x in rows) != list(range(len(rows))):
                raise ValueError("Feature order invalid")
            fc = _fc((g, p, fid) for _, g, p, fid in sorted(rows, key=lambda row: row[0]))
            _features(fc)
            unpacked[label] = fc
        return {"manifest": m, "collections": unpacked}


def _paint_diagnostic(draw, x0, rows, paint):
    """Give priority checks the last stroke at crossings. Missing observations are not zero."""
    from PIL import ImageFont

    groups = [[], [], []]
    for geom, props, _ in rows:
        key = 0 if props.get("status") != "ok" else (2 if props.get("priority") is True else 1)
        groups[key].append(geom)
    try:
        font = ImageFont.truetype("msyh.ttc", 15)
        labels = ("待补测", "已测 · 非优先", "优先核查")
    except OSError:
        font = ImageFont.load_default(size=14)
        labels = ("Missing", "Measured", "Priority check")
    for i, (color, width) in enumerate((("#ca7000", 3), ("#527499", 4), ("#d14234", 7))):
        for geom in groups[i]:
            paint(geom, color, width=width)
        x = x0 + 364 + 178*i
        draw.line([(x, 37), (x+21, 37)], fill=color, width=width)
        draw.text((x+27, 26), f"{labels[i]} ({len(groups[i])})", fill="#153352", font=font)


def _png(receipt, collections, boundary, source_mode):
    from PIL import Image, ImageDraw, PngImagePlugin

    panels = dict(_groups(collections, boundary))
    reference = [g for g, _, _ in panels.pop("boundary", [])]
    if "D" in panels:
        # The diagnostic join is computed in a metric CRS. Use its axes for
        # drawing too; treating a longitude degree like a latitude degree
        # visibly stretches the result away from the equator.
        from .spatial import _plane

        if not panels["D"]:
            raise ValueError("Missing street evidence")
        # Use the same first-street anchor as spatial_join_nearest. Automatic
        # UTM permits small cross-belt blocks; the saved CRS must still match.
        plane = _plane("EPSG:4326", panels["D"][0][0])
        if plane.dst.to_string() != receipt["metrics"]["analysis_crs"]:
            raise ValueError("Street projection does not match the saved analysis")
        reference = [plane.project(g) for g in reference]
        panels["D"] = [(plane.project(g), props, fid) for g, props, fid in panels["D"]]
    all_geoms = reference + [g for row in panels.values() for g, _, _ in row]
    if not all_geoms:
        raise ValueError("No exportable geometry")
    left = min(g.bounds[0] for g in all_geoms)
    right = max(g.bounds[2] for g in all_geoms)
    bottom = min(g.bounds[1] for g in all_geoms)
    top = max(g.bounds[3] for g in all_geoms)
    captions = list(sorted(panels)) or ["C"]
    panel_width, height = 920, 745
    image = Image.new("RGB", (panel_width * len(captions), height), "#f4f7fb")
    draw = ImageDraw.Draw(image)
    scale = min(820 / max(right-left, 1e-6), 580 / max(top-bottom, 1e-6))
    colors = {"A": "#0e7490", "B": "#7c3aed", "C": "#0369a1", "D": "#b45309"}

    for i, caption in enumerate(captions):
        x0 = i * panel_width
        def xy(p):
            return x0 + 460 + (p[0] - (left+right)/2)*scale, 402 - (p[1] - (bottom+top)/2)*scale
        def paint(g, color, ref=False, width=4):
            kind = g.geom_type
            if kind == "Polygon":
                draw.polygon([xy(p) for p in g.exterior.coords], fill=None if ref else "#dbeafe",
                             outline=color, width=3)
                for inner in g.interiors:
                    draw.polygon([xy(p) for p in inner.coords], fill="#f4f7fb", outline=color, width=2)
            elif kind == "LineString":
                draw.line([xy(p) for p in g.coords], fill=color, width=width)
            elif kind == "Point":
                x, y = xy((g.x, g.y))
                draw.ellipse((x-5,y-5,x+5,y+5), fill=color)
            elif hasattr(g, "geoms"):
                for child in g.geoms:
                    paint(child, color, ref, width)
        draw.rectangle((x0+21, 74, x0+899, 716), outline="#cad5e1", width=2)
        data_label = " | SYNTHETIC" if source_mode == "fixture" else ""
        draw.text((x0+31, 22), f"UltimateDESIGN | {caption}{data_label}", fill="#153352")
        draw.text((x0+31, 51), "Conceptual map / shared viewport / not for surveying", fill="#334155")
        for g in reference:
            paint(g, "#64748b", True)
        if caption == "D":
            _paint_diagnostic(draw, x0, panels[caption], paint)
        else:
            for g, _, _ in panels.get(caption, []):
                paint(g, colors[caption])
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Harness", _json(_manifest(receipt, source_mode)))
    buffer = BytesIO()
    image.save(buffer, "PNG", pnginfo=meta, optimize=True)
    return buffer.getvalue()


def encode_export(kind, receipt, collections, boundary, source_mode):
    if kind == "png":
        return _png(receipt, collections, boundary, source_mode), "image/png", "harness-plan.png"
    if kind == "gpkg":
        return gpkg_package(receipt, collections, boundary, source_mode), "application/zip", "harness-gpkg.zip"
    if kind == "geojson":
        groups = list(_groups(collections, boundary))
        rows = [(g, {**p, "harness_variant": label}, fid)
                for label, source_rows in groups for g, p, fid in source_rows]
        out = {**_fc(rows), "ud_harness": _manifest(receipt, source_mode)}
        return _json(out).encode("utf-8"), "application/geo+json", "harness-plan.geojson"
    raise ValueError("Unknown export format")
