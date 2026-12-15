"""Publish actual Stage 12/13 files with project-scoped, independently verifiable receipts."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from uuid import uuid4

from fastapi import HTTPException

from desktop.backend.project_layer_settings import LayerConflict, _active_dir
from src.core.runtime_adapter import get_active_project_id
from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID

_EXT = {"dxf": ".dxf", "drawing": ".png", "a3": ".png", "report": ".docx", "guideline": ".docx"}


def _dxf_metadata(path: Path) -> dict[str, Any]:
    """Read the exported group-code stream strictly under its declared $ACADVER/$DWGCODEPAGE encoding."""
    from src.utils.vector_exporter import STANDARD_GB_LAYERS, read_dxf_with_declared_encoding

    declared_ver, declared_cp, codec, decoded_text = read_dxf_with_declared_encoding(path)
    counts = dict.fromkeys(STANDARD_GB_LAYERS, 0)
    colors: dict[str, int] = {}
    section = record = layer = header = version = encoding = ""
    finished = thickness = False
    lines = decoded_text.splitlines()
    if len(lines) % 2 != 0:
        raise ValueError("Truncated or trailing DXF content")
    for idx in range(0, len(lines), 2):
        code = int(lines[idx])
        value = lines[idx + 1].strip()
        if record == "EOF":
            raise ValueError("Truncated or trailing DXF content")
        if code == 0:
            if section == "ENTITIES" and record != "SECTION" and not layer:
                raise ValueError("Entity without a layer")
            record, layer = value, ""
            if record == "ENDSEC":
                finished |= section == "ENTITIES"
                section = ""
            elif section == "ENTITIES" and record not in {"POINT", "TEXT", "LWPOLYLINE"}:
                raise ValueError("Unexpected DXF entity")
        elif record == "SECTION" and not section and code == 2:
            section = value
        elif section == "HEADER":
            if code == 9:
                header = value
            elif header == "$ACADVER" and code == 1:
                version = value
            elif header == "$DWGCODEPAGE" and code == 3:
                encoding = value
        elif section == "TABLES" and record == "LAYER":
            if code == 2:
                layer = value
            elif code == 62 and layer in counts:
                colors[layer] = int(value)
        elif section == "ENTITIES":
            if code == 8:
                if layer or value not in counts:
                    raise ValueError("Unrecognized DXF layer")
                layer = value
                counts[layer] += 1
            elif code == 39:
                thickness |= float(value) > 0
    if not (finished and record == "EOF" and version and encoding and colors.keys() == counts.keys()):
        raise ValueError("Incomplete DXF")
    if version != declared_ver or encoding != declared_cp:
        raise ValueError("Inconsistent DXF header encoding metadata")
    if not any(counts.values()):
        raise HTTPException(422, "输出文件中没有可用图元，未记录 DXF。")
    return {
        "layers": list(counts), "acad_version": version, "codepage": encoding, "encoding": codec,
        "entity_counts": counts, "layer_aci": colors, "extrusion_thickness_39": thickness,
        "active_layers_exported": [key for key in counts if counts[key]],
        "missing_layers": [key for key in counts if not counts[key]],
    }


def _details(path: Path, kind: str) -> dict[str, Any]:
    if kind == "dxf":
        return _dxf_metadata(path)
    if _EXT[kind] == ".docx":
        with zipfile.ZipFile(path) as doc:
            if not doc.read("word/document.xml") or "[Content_Types].xml" not in doc.namelist():
                raise ValueError("Invalid Word document")
        return {}
    from PIL import Image
    with Image.open(path) as image:
        if image.format != "PNG":
            raise ValueError("Invalid image")
        image.verify()
        return {"width": image.width, "height": image.height}


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _folder(path: Path) -> Path:
    if path.is_symlink() or path.is_junction() or path.resolve() != path or (path.exists() and not path.is_dir()):
        raise HTTPException(409, "工程成果目录无效。")
    return path


class DeliveryScope:
    """The FastAPI middleware pins a request. The unbound registry also has to match at commit."""

    def __init__(self, output: Path, requested: str | None, plot_id: str | int | None = None):
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        self.project = get_active_project_id()
        if (requested is not None and self.project != requested) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.project):
            raise HTTPException(409, "工程已切换，请重新确认输出。")
        self.engine = get_spatial_engine_v2()
        self.plot = None if plot_id is None else str(plot_id)
        self.root = _folder(output.resolve() / "deliverables")
        # Keep the legacy flat folder for the sample, including its public URL.
        self.folder = self.root if self.project == DEFAULT_PROJECT_ID else _folder(self.root / self.project)
        self.report_folder = _folder(self.root / self.project)
        self.check()

    def _current_dir(self) -> Path:
        # Registry membership does not imply an initialized GIS workspace.
        try:
            with self.engine._lock:
                current = _folder(_active_dir(self.engine, self.project))
                stamp = (current.parent / "registry.json").stat().st_mtime_ns
                if getattr(self, "_registry_stamp", stamp) != stamp:
                    raise LayerConflict("Project registry changed during export")
                self._registry_stamp = stamp
                return current
        except (LayerConflict, ValueError, OSError, KeyError, TypeError) as exc:
            raise HTTPException(409, "当前工程已变化，请刷新后导出。") from exc

    def check(self) -> str:
        current = self._current_dir()
        ledger = _folder(current / "delivery-receipts")
        if getattr(self, "ledger", ledger) != ledger:
            raise HTTPException(409, "工程目录已切换。")
        self.ledger = ledger
        if self.plot is not None:
            from src.engines.site_diagnostic_engine import get_plot_diagnostics

            self._check_lock()
            if not self.plot.strip() or sum(
                row.get("plot_id") is not None and str(row["plot_id"]) == self.plot
                for row in get_plot_diagnostics()
            ) != 1:
                raise HTTPException(409, "当前工程没有唯一对应的目标地块，请重新选择。")
        return self.project

    def _check_lock(self) -> None:
        if self.plot is None:
            return
        if self.project == DEFAULT_PROJECT_ID:
            from src.workflow.stage_data_bus import load_stage_output
            target = load_stage_output("04", "target_plot", None)
        else:
            target = self.engine.load_stage_bus_flat(self.project).get("04_target_plot")
        locked = None
        if target:
            if not isinstance(target, dict) or target.get("plot_id") is None:
                raise HTTPException(409, "锁定地块缺少有效编号，请重新选择。")
            locked = str(target["plot_id"]).strip()
        if (locked is not None and locked != self.plot) or getattr(self, "_initial_lock", locked) != locked:
            raise HTTPException(409, "工程锁定地块已变化，请刷新后重新导出。")
        self._initial_lock = locked

    @staticmethod
    def safe_file(path: Path) -> bool:
        try:
            return (not path.is_symlink() and not path.is_junction() and path.resolve() == path
                    and path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size > 0)
        except OSError:
            return False

    def check_image(self, path: Path) -> None:
        # A file chosen by the native picker can be outside the app. Internal outputs must be ours.
        if (not path.is_absolute() or path.anchor.startswith("\\\\")
                or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
                or not self.safe_file(path)):
            raise HTTPException(422, "请选择有效的本机底图文件。")
        if path.is_relative_to(self.root.parent) and path.parent != self.folder:
            raise HTTPException(409, "不能使用其他工程或未核验的输出底图。")

    def _path(self, filename: str, kind: str) -> Path:
        if (not isinstance(filename, str) or not filename.lower().endswith(_EXT[kind])
                or filename.startswith(".") or re.search(r'[:/\\\x00-\x1f]', filename)
                or Path(filename).name != filename or (os.name == "nt" and os.path.isreserved(filename))):
            raise HTTPException(400, "成果文件名无效。")
        return _folder(self.report_folder if kind == "report" else self.folder) / filename

    def _receipt(self, path: Path, item: dict, details: dict) -> dict:
        url = "/output/deliverables/" + quote(path.relative_to(self.root).as_posix())
        return {**item, **details, "status": "ok", "file_path": str(path), "output_path": str(path),
                "download_url": url}

    def publish(self, path: Path, kind: str, write: Callable, *, begin: Callable | None = None,
                after: Callable | None = None) -> dict:
        if self._path(path.name, kind) != path:
            raise HTTPException(409, "成果输出路径与当前工程不匹配。")
        self._current_dir()
        path.parent.mkdir(parents=True, exist_ok=True)
        key = uuid4().hex
        temp = path.with_name(f".{key}.tmp{path.suffix}")
        marker = self.ledger / f"{time.time_ns()}-{key}.json"
        pending = self.ledger / f".{key}.tmp"
        try:
            write(temp)
            if not self.safe_file(temp):
                raise HTTPException(422, "未生成有效的成果文件。")
            try:
                details = _details(temp, kind)
            except (ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
                raise HTTPException(422, "成果内容不完整，未记录为成功。") from exc
            item = {"project_id": self.project, "kind": kind, "filename": path.name, "target_plot_id": self.plot,
                    "size_bytes": temp.stat().st_size, "sha256": _digest(temp), "created_at": time.time()}
            self.check()
            # Match the project-bus write order and verify again inside the commit boundary.
            with self.engine._get_project_lock(self.project), self.engine._lock:
                current = self._current_dir()
                self._check_lock()
                if self._path(path.name, kind) != path or os.path.lexists(path):
                    raise HTTPException(409, "成果文件已存在或目标已变化，请换一个文件名。")
                # Only create these two fixed levels under the checked registry root on publication.
                if current != self.ledger.parent:
                    raise HTTPException(409, "工程目录已切换。")
                current.mkdir(exist_ok=True)
                _folder(current)
                _folder(self.ledger).mkdir(exist_ok=True)
                _folder(self.ledger)
                pending.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
                if begin:
                    begin()
                temp.replace(path)
                try:
                    pending.replace(marker)
                    if after:
                        after()
                except Exception:
                    marker.unlink(missing_ok=True)
                    path.unlink(missing_ok=True)
                    raise
            return self._receipt(path, item, details)
        except LayerConflict as exc:
            raise HTTPException(409, "项目已切换，未发布成果。") from exc
        finally:
            temp.unlink(missing_ok=True)
            pending.unlink(missing_ok=True)

    def history(self, target_plot_id: str | None = None) -> dict:
        if target_plot_id and getattr(self, "_initial_lock", None) != target_plot_id:
            raise HTTPException(409, "地块锁定状态已变化，请重新核对交付记录。")
        # Do not scan for arbitrary exports, infer success from jobs, or trust a stored absolute path.
        files, seen = [], set()
        invalid = 0
        candidates = sorted(self.ledger.glob("*.json"), reverse=True)[:100]
        for marker in candidates:
            if not re.fullmatch(r"\d+-[a-f0-9]{32}\.json", marker.name):
                continue
            try:
                if not self.safe_file(marker) or marker.stat().st_size > 4096:
                    raise ValueError
                record = json.loads(marker.read_text(encoding="utf-8"))
                if not isinstance(record, dict) or record["project_id"] != self.project:
                    raise ValueError
                # Missing scope is the overview. An explicit empty scope means no locked plot.
                plot = record["target_plot_id"]
                if plot is not None and (not isinstance(plot, str) or not plot.strip()):
                    raise ValueError
                if target_plot_id is not None and plot != (target_plot_id or None):
                    continue
                kind = record["kind"]
                if kind in seen:
                    continue
                path = self._path(record["filename"], kind)
                if not self.safe_file(path) or path.stat().st_size != record["size_bytes"] or _digest(path) != record["sha256"]:
                    raise ValueError
                fields = ("project_id", "kind", "filename", "target_plot_id", "size_bytes", "sha256", "created_at")
                item = {key: record[key] for key in fields}
                files.append(self._receipt(path, item, _details(path, kind)))
                seen.add(kind)
            except (HTTPException, ValueError, TypeError, KeyError, OSError, zipfile.BadZipFile):
                invalid += 1
        return {"status": "ok", "project_id": self.check(), "artifacts": files, "invalid_count": invalid}
