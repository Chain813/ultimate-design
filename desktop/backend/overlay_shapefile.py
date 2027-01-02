"""Restricted ESRI 2D shape bundles for *display* only.

Parse bounded bytes, not archive paths or GDAL virtual file names. No extraction,
memo files, index rebuilding, best-effort CRS inference or geometry repairs.
"""

from datetime import date
from io import BytesIO
import math
import re
import stat
import struct
import unicodedata
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from desktop.backend.project_overlays import MAX_BYTES, MAX_FEATURES, MAX_POINTS, TooLarge


class BadShape(ValueError):
    """Only fixed, user-safe format errors; never include file data or paths."""


def _check(ok, reason="请检查 ZIP 目录、文件完整性及二维几何。"):
    if not ok:
        raise BadShape(reason)


def _bounded_member(raw, item, limit):
    """Verify the local header and exact stream end, including a possible descriptor."""
    at = item.header_offset
    _check(0 <= at < limit and item.volume == 0)
    header = struct.unpack_from("<4s5H3I2H", raw, at)
    sig, version, flags, method, _, _, crc, packed, size, n, m = header
    _check(sig == b"PK\x03\x04" and version == item.extract_version)
    _check(flags == item.flag_bits and method == item.compress_type)
    _check(not flags & 6 or method == ZIP_DEFLATED)
    start = at + 30 + n + m
    end = start + item.compress_size
    _check(end <= limit and m <= 4096)
    encoding = "utf-8" if flags & 0x800 else "cp437"
    _check(raw[at+30:at+30+n] == item.orig_filename.encode(encoding))
    expected = (item.CRC, item.compress_size, item.file_size)
    if flags & 8:
        _check((crc, packed, size) in ((0, 0, 0), expected))
        descriptor = struct.pack("<3I", *expected)
        _check(raw[end:limit] in (descriptor, b"PK\x07\x08" + descriptor))
    else:
        _check(end == limit and (crc, packed, size) == expected)
    compressed = raw[start:end]
    if method == ZIP_STORED:
        body = compressed
    else:
        # A declared ZIP length is not a bound on the bytes a raw stream emits.
        # One sentinel byte distinguishes legitimate completion from overflow.
        stream = zlib.decompressobj(-zlib.MAX_WBITS)
        body = stream.decompress(compressed, max_length=item.file_size + 1)
        _check(stream.eof and not stream.unused_data and not stream.unconsumed_tail)
    _check(len(body) == item.file_size and zlib.crc32(body) == item.CRC)
    return body


def _bundle(raw):
    caps = {"shp": MAX_BYTES, "shx": 100 + 8 * MAX_FEATURES, "dbf": MAX_BYTES, "prj": 4096, "cpg": 64}
    # Bound the central directory *before* ZipFile allocates one object per member.
    _check(22 <= len(raw) <= MAX_BYTES and raw.startswith(b"PK\x03\x04"))
    magic, disk, start, count, total, size, offset, comment = struct.unpack("<4s4H2IH", raw[-22:])
    _check(magic == b"PK\x05\x06" and disk == start == comment == 0 and count == total and count in (4, 5))
    _check(offset + size == len(raw) - 22 and size <= 8192 and raw[-42:-38] != b"PK\x06\x07")
    members = {}
    stem = None
    expanded = 0
    with ZipFile(BytesIO(raw)) as archive:
        _check(len(archive.infolist()) == count)
        for item in archive.infolist():
            name = item.orig_filename
            _check(0 < len(name) <= 160 and name == item.filename and not name.startswith((".", " ")))
            _check(not any(c in '/\\:<>"|?*' or unicodedata.category(c).startswith("C") for c in name))
            root, _, ext = unicodedata.normalize("NFC", name).casefold().rpartition(".")
            _check(root and root[-1] not in " ." and (stem is None or stem == root))
            _check(ext in caps and ext not in members)
            stem = root
            _check(stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG))
            _check(not item.external_attr & 0x410 and not item.flag_bits & ~0x80E)
            _check(item.compress_type in (ZIP_STORED, ZIP_DEFLATED) and item.extract_version <= 20)
            expanded += item.file_size
            if (item.file_size > caps[ext] or expanded > 2 * MAX_BYTES
                    or item.file_size > 250 * item.compress_size):
                raise TooLarge
            _check(item.file_size > 0)
            members[ext] = item
        _check({"shp", "shx", "dbf", "prj"} <= members.keys(), "请提供同名的 SHP、SHX、DBF 和 PRJ 文件。")
        starts = sorted(item.header_offset for item in members.values())
        _check(starts[0] == 0 and len(set(starts)) == count and starts[-1] < offset)
        ends = dict(zip(starts, [*starts[1:], offset]))
        return {ext: _bounded_member(raw, item, ends[item.header_offset]) for ext, item in members.items()}


_SUPPORTED_EPSG_CODES: tuple[int, ...] = (
    4326,  # WGS 84
    3857,  # Web Mercator
    4490,  # CGCS2000 Geographic
    *range(4491, 4555),  # CGCS2000 Gauss-Kruger 6° (4491-4512) & 3° (4513-4554) zones
    4610,  # Xi'an 1980 Geographic
    *range(2327, 2391),  # Xi'an 1980 Gauss-Kruger 6° & 3° zones
    4214,  # Beijing 1954 Geographic
    *range(2401, 2443),  # Beijing 1954 3° Gauss-Kruger zones
    *range(21413, 21424),  # Beijing 1954 6° Gauss-Kruger zones (zone prefix)
    *range(21453, 21464),  # Beijing 1954 6° Gauss-Kruger zones (no zone prefix)
)
_GEOGRAPHIC_EPSG_CODES: frozenset[int] = frozenset({4326, 4490, 4610, 4214})
_WKT_TO_EPSG_CACHE: dict[str, int] | None = None
_TRANSFORMER_CACHE: dict[int, object] = {}


def _wkt_key(value: str) -> str:
    return "".join(value.split()).upper()


def _known_wkt_map() -> dict[str, int]:
    global _WKT_TO_EPSG_CACHE
    if _WKT_TO_EPSG_CACHE is None:
        from pyproj import CRS

        mapping: dict[str, int] = {}
        for code in _SUPPORTED_EPSG_CODES:
            try:
                crs = CRS.from_epsg(code)
            except Exception:
                continue
            for variant in ("WKT1_ESRI", "WKT1_GDAL", "WKT2_2019"):
                try:
                    mapping.setdefault(_wkt_key(crs.to_wkt(variant)), code)
                except Exception:
                    continue
        _WKT_TO_EPSG_CACHE = mapping
    return _WKT_TO_EPSG_CACHE


def _transformer_to_wgs84(code: int):
    transformer = _TRANSFORMER_CACHE.get(code)
    if transformer is None:
        from pyproj import CRS, Transformer

        transformer = Transformer.from_crs(CRS.from_epsg(code), CRS.from_epsg(4326), always_xy=True)
        _TRANSFORMER_CACHE[code] = transformer
    return transformer


def _projection(raw):
    # Only recognize known definitions generated locally. Never feed supplied WKT,
    # grids or external paths into a native CRS parser.
    text = _wkt_key(raw.decode("utf-8-sig"))
    code = _known_wkt_map().get(text)
    if code is not None:
        return code
    raise BadShape(
        "无法识别 PRJ。支持 WGS84 (EPSG:4326)、Web Mercator (EPSG:3857)、"
        "CGCS2000 (EPSG:4490 / 4491–4554)、西安80 及北京54 标准坐标系，请检查后重新导出。"
    )


def _attribute(field, kind, scale, encoding):
    if kind == "C":
        return field.rstrip(b" ").decode(encoding)
    value = field.strip().decode("ascii")
    if not value:
        return None
    if kind == "D":
        if value == "00000000":
            return None
        _check(len(value) == 8 and value.isdigit())
        return date(int(value[:4]), int(value[4:6]), int(value[6:])).isoformat()
    if kind == "L":
        _check(value.upper() in ("T", "Y", "F", "N", "?"))
        return None if value == "?" else value.upper() in ("T", "Y")
    if value == "*" * len(field):
        return None
    _check(re.fullmatch(r"[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?", value))
    number = int(value) if kind == "N" and not scale else float(value)
    _check(math.isfinite(number))
    return number


def _records(dbf, cpg, count):
    encoding = "ascii"
    if cpg is not None:
        label = cpg.decode("utf-8-sig").strip().upper()
        encoding = {"UTF-8": "utf8", "UTF8": "utf8", "65001": "utf8", "GBK": "gbk",
                    "CP936": "gbk", "936": "gbk", "GB18030": "gb18030", "GB2312": "gb2312"}.get(label)
        _check(encoding, "CPG 须注明 UTF-8 或支持的中文编码。")
    _check(len(dbf) >= 33 and dbf[0] == 3)
    rows, header, width = struct.unpack_from("<IHH", dbf, 4)
    _check(rows == count and 33 <= header <= len(dbf) and (header-33) % 32 == 0 and dbf[header-1] == 13)
    _check(header <= 33 + 128 * 32 and header + width * count <= len(dbf))
    _check(dbf[header + width * count:] in (b"", b"\x1a"))
    fields, keys = [], set()
    pos = 1
    for i in range(32, header-1, 32):
        name = dbf[i:i+11].split(b"\0", 1)[0].decode(encoding)
        kind, length, scale = chr(dbf[i+11]), dbf[i+16], dbf[i+17]
        _check(name and name.casefold() not in keys and kind in "CNFDL" and length)
        _check((kind != "D" or length == 8) and (kind != "L" or length == 1))
        keys.add(name.casefold())
        fields.append((name, pos, pos+length, kind, scale))
        pos += length
    _check(pos == width)
    for row in range(header, header + count * width, width):
        _check(dbf[row] == 32, "不支持含删除记录的 DBF，请先整理图层。")
        yield {name: _attribute(dbf[row+a:row+b], kind, scale, encoding)
               for name, a, b, kind, scale in fields}


def _lonlat(x, y, code):
    _check(math.isfinite(x) and math.isfinite(y), "坐标包含非有限数值，请核对 PRJ。")
    if code == 4326:
        _check(abs(x) <= 180 and abs(y) <= 90, "坐标超出 WGS84 经纬度范围，请核对 PRJ。")
        return [x, y]
    if code == 3857:
        _check(max(abs(x), abs(y)) <= 20037508.34279, "坐标超出 Web Mercator 范围。")
        return [max(-180.0, min(180.0, math.degrees(x / 6378137))), math.degrees(math.atan(math.sinh(y / 6378137)))]
    if code in _GEOGRAPHIC_EPSG_CODES:
        _check(abs(x) <= 180 and abs(y) <= 90, "坐标超出地理坐标系经纬度范围，请核对 PRJ。")
    else:
        _check(abs(x) <= 1e8 and abs(y) <= 1e8, "投影坐标超出合理范围，请核对 PRJ。")
    lon, lat = _transformer_to_wgs84(code).transform(x, y)
    _check(
        math.isfinite(lon) and math.isfinite(lat) and abs(lon) <= 180 and abs(lat) <= 90,
        "重投影后的坐标超出 WGS84 范围，请核对 PRJ。",
    )
    return [float(lon), float(lat)]


def _polygon(rings):
    # ESRI outer rings are clockwise. A hole belongs to the smallest shell
    # containing it, independent of part order; final topology is validated again.
    from shapely.geometry import Polygon

    shells, holes = [], []
    for ring in rings:
        _check(len(ring) >= 4 and ring[0] == ring[-1])
        poly = Polygon(ring)
        _check(poly.is_valid and not poly.is_empty)
        if poly.exterior.is_ccw:
            holes.append((poly, ring))
        else:
            shells.append((poly, [ring]))
    _check(shells, "缺少符合 Shapefile 方向要求的外环。")
    for hole, ring in holes:
        owner = min((item for item in shells if item[0].contains(hole)), key=lambda item: item[0].area, default=None)
        _check(owner is not None)
        owner[1].append(ring)
    groups = [group for _, group in shells]
    return ("Polygon", groups[0]) if len(groups) == 1 else ("MultiPolygon", groups)


def _geometry(rec, code, kind, budget):
    _check(struct.unpack_from("<I", rec)[0] == kind)
    if kind == 1:
        n, start, parts = 1, 4, 0
    else:
        low_x, low_y, high_x, high_y = struct.unpack_from("<4d", rec, 4)
        _check(low_x <= high_x and low_y <= high_y)
        _lonlat(low_x, low_y, code)
        _lonlat(high_x, high_y, code)
        if kind == 8:
            n, start, parts = struct.unpack_from("<I", rec, 36)[0], 40, 0
        else:
            parts, n = struct.unpack_from("<II", rec, 36)
            _check(1 <= parts <= min(n, 256), "每条线或面记录最多支持 256 个部分。")
            start = 44 + parts*4
    if n > budget:
        raise TooLarge
    _check(n and start + n*16 == len(rec))
    points = [_lonlat(x, y, code) for x, y in struct.iter_unpack("<dd", rec[start:])]
    if kind == 1:
        return "Point", points[0], n
    if kind == 8:
        return "MultiPoint", points, n
    offsets = [*struct.unpack_from(f"<{parts}I", rec, 44), n]
    _check(offsets[0] == 0 and all(a+2 <= b for a, b in zip(offsets, offsets[1:])))
    paths = [points[a:b] for a, b in zip(offsets, offsets[1:])]
    if kind == 3:
        return ("LineString", paths[0], n) if parts == 1 else ("MultiLineString", paths, n)
    return (*_polygon(paths), n)


def _decode(raw):
    files = _bundle(raw)
    code = _projection(files["prj"])
    shp, shx = files["shp"], files["shx"]
    for data in (shp, shx):
        _check(len(data) >= 100 and struct.unpack_from(">I", data)[0] == 9994)
        _check(struct.unpack_from(">I", data, 24)[0] * 2 == len(data))
        _check(struct.unpack_from("<I", data, 28)[0] == 1000)
        _check(all(math.isfinite(v) for v in struct.unpack_from("<8d", data, 36)))
    kind = struct.unpack_from("<I", shp, 32)[0]
    _check(shp[32:36] == shx[32:36] and kind in (1, 3, 5, 8), "仅支持二维点、多点、线或面图层。")
    count, extra = divmod(len(shx)-100, 8)
    _check(not extra and 0 < count <= MAX_FEATURES)
    features, cursor, budget = [], 100, MAX_POINTS
    for i, properties in enumerate(_records(files["dbf"], files.get("cpg"), count)):
        offset, size = struct.unpack_from(">II", shx, 100 + i*8)
        _check(offset*2 == cursor and cursor + 8 + size*2 <= len(shp))
        _check(struct.unpack_from(">II", shp, cursor) == (i+1, size))
        end = cursor + 8 + size*2
        name, points, used = _geometry(shp[cursor+8:end], code, kind, budget)
        budget -= used
        cursor = end
        features.append({"type": "Feature", "geometry": {"type": name, "coordinates": points},
                         "properties": properties})
    _check(cursor == len(shp))
    return {"type": "FeatureCollection", "features": features}


def decode(raw: bytes) -> dict:
    from shapely.errors import GEOSException

    try:
        return _decode(raw)
    except BadShape:
        raise
    except UnicodeError as exc:
        raise BadShape("请核对编码；非 ASCII 属性须附带正确的 UTF-8 或中文 CPG。") from exc
    except (BadZipFile, EOFError, OSError, RuntimeError, ValueError, struct.error, zlib.error, GEOSException) as exc:
        raise BadShape("请检查 ZIP 完整性和 Shapefile 文件格式。") from exc
