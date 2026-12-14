"""Bounded local text previews, not OCR, RAG, Office automation or a document renderer."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
import ntpath
import re
import stat
import threading
from typing import Literal
import unicodedata
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from pydantic import BaseModel, ConfigDict, Field

MAX_BYTES = 20 * 1024**2
MAX_MEMBERS = 1024
MAX_INFLATED = 64 * 1024**2
MAX_XML = 8 * 1024**2
MAX_PAGES = 200
MAX_PARAGRAPHS = 2000
MAX_CHARS = 200_000
# MuPDF is not safe to use concurrently from multiple worker threads.
_PDF_LOCK = threading.Lock()

Kind = Literal["pdf", "docx", "pptx"]
ParseStatus = Literal["parsed", "partial", "needs_ocr", "no_text", "failed"]


class InvalidDocument(Exception):
    pass


class TooLarge(Exception):
    pass


class Block(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    number: int = Field(ge=1, le=MAX_PARAGRAPHS)
    text: str = Field(min_length=1, max_length=MAX_CHARS)
    heading: bool = False


@dataclass
class Extraction:
    total_units: int
    processed_units: int = 0
    image_units: int = 0
    failed_units: int = 0
    character_count: int = 0
    truncated: bool = False
    blocks: list[Block] = field(default_factory=list)
    raster_folio: bool = False

    def add(self, text: str, image=False, *, heading=False, failed=False):
        self.processed_units += 1
        text = text.replace("\x00", "").strip()
        if failed or (text and not text.replace("\ufffd", "").strip()):
            self.failed_units += 1
        elif text:
            remaining = MAX_CHARS - self.character_count
            self.truncated |= len(text) > remaining
            text = text[:remaining]
            self.character_count += len(text)
            self.blocks.append(Block(number=self.processed_units, text=text, heading=heading))
        elif image:
            self.image_units += 1

    def stop(self, limit: int) -> bool:
        if self.processed_units >= limit or self.character_count >= MAX_CHARS:
            self.truncated = True
            return True
        return False

    @property
    def status(self) -> ParseStatus:
        if self.blocks:
            incomplete = self.truncated or self.failed_units or self.image_units or self.raster_folio
            return "partial" if incomplete else "parsed"
        if self.failed_units:
            return "failed"
        return "needs_ocr" if self.image_units else "no_text"


def file_kind(name: str, raw: bytes) -> Kind:
    # Display name only. The filesystem never receives this string as a path.
    if not isinstance(name, str) or not 1 <= len(name) <= 160 or name.strip() != name or not raw:
        raise InvalidDocument
    if len(raw) > MAX_BYTES:
        raise TooLarge
    if (
        ntpath.basename(name) != name
        or ntpath.isreserved(name)
        or ":" in name
        or any(unicodedata.category(ch).startswith("C") for ch in name)
    ):
        raise InvalidDocument
    stem, _, ext = name.rpartition(".")
    kind = ext.lower()
    if not stem.strip(". ") or kind not in ("pdf", "docx", "pptx"):
        raise InvalidDocument
    if not raw.startswith(b"%PDF-" if kind == "pdf" else b"PK\x03\x04"):
        raise InvalidDocument
    return kind


def _raster_folio(page, text: str, page_no: int) -> bool:
    """Only signal limited text extraction; never discard the folio or assert that a drawing is a scan."""
    label = text.strip()
    if not re.fullmatch(r"[0-9]{1,4}", label) or int(label) != page_no or page.rotation:
        return False
    try:
        w, h = page.rect.width, page.rect.height
        words = page.get_text("words")
        if (
            not w
            or not h
            or len(words) != 1
            or words[0][1] < 0.9 * h
            or not 0 < words[0][3] - words[0][1] <= min(24, 0.03 * h)
        ):
            return False
        for image in page.get_image_info():
            x0, y0, x1, y1 = image["bbox"]
            dx, dy = min(w, x1) - max(0, x0), min(h, y1) - max(0, y0)
            if dx >= 0.75 * w and dy >= 0.60 * h and dx * dy >= 0.55 * w * h:
                return True
    except (IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return False  # Do not turn readable text into an extraction failure on optional image inspection.
    return False


def _pdf(raw: bytes) -> Extraction:
    import pymupdf

    with _PDF_LOCK, pymupdf.open(stream=raw, filetype="pdf") as doc:
        if not doc.is_pdf or doc.is_repaired or doc.needs_pass or not doc.page_count:
            raise InvalidDocument
        result = Extraction(doc.page_count)
        for index in range(doc.page_count):
            if result.stop(MAX_PAGES):
                break
            try:
                page = doc.load_page(index)
                text = page.get_text("text", sort=True)
                image = not text.strip() and bool(page.get_image_info())
                if not result.raster_folio and _raster_folio(page, text, index + 1):
                    result.raster_folio = True
            except (ValueError, RuntimeError, IndexError):
                result.add("", failed=True)
            else:
                result.add(text, image)
        return result


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"


def _xml(archive: ZipFile, name: str):
    from defusedxml.ElementTree import fromstring

    if archive.getinfo(name).file_size > MAX_XML:
        raise TooLarge
    return fromstring(archive.read(name), forbid_dtd=True, forbid_entities=True, forbid_external=True)


def _relationships(archive: ZipFile, name: str, kind: str) -> dict[str, str]:
    # Never follow external links. Locate only the main document or sibling slide parts.
    root = _xml(archive, name)
    if root.tag != _REL + "Relationships":
        raise InvalidDocument
    result = {}
    for node in root.findall(_REL + "Relationship"):
        if node.get("Type") != _R + "/" + kind:
            continue
        key = node.attrib["Id"]
        if key in result or node.get("TargetMode", "Internal") != "Internal":
            raise InvalidDocument
        result[key] = node.attrib["Target"]
    return result


def _paragraph_text(paragraph, ns: str) -> str:
    # Adjacent styled runs form a word. Real tabs and line breaks must not join numeric values.
    # Do not read tab-stop settings as text or double-count nested text-box paragraphs.
    chunks = []
    stack = list(reversed(paragraph))
    while stack:
        node = stack.pop()
        if node.tag == ns + "t":
            chunks.append(node.text or "")
        elif node.tag in (ns + "tab", ns + "ptab"):
            chunks.append("\t")
        elif node.tag in (ns + "br", ns + "cr"):
            chunks.append("\n")
        elif node.tag not in (ns + "p", ns + "pPr", ns + "rPr"):
            stack.extend(reversed(node))
    return "".join(chunks)


def _office(raw: bytes, kind: Kind) -> Extraction:
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS or sum(m.file_size for m in members) > MAX_INFLATED:
            raise TooLarge
        seen = set()
        for member in members:
            name = member.filename.casefold()
            if (
                member.orig_filename != member.filename
                or name in seen
                or "\\" in name
                or ":" in name
                or any(part in ("", ".", "..") for part in name.removesuffix("/").split("/"))
                or stat.S_ISLNK(member.external_attr >> 16)
                or member.flag_bits & 1
                or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                or name.endswith("vbaproject.bin")
            ):
                raise InvalidDocument
            seen.add(name)
            if member.file_size > max(1024**2, 200 * member.compress_size):
                raise TooLarge
        if archive.testzip() is not None:
            raise InvalidDocument
        main, media = (
            ("word/document.xml", "wordprocessingml.document")
            if kind == "docx"
            else ("ppt/presentation.xml", "presentationml.presentation")
        )
        roots = _relationships(archive, "_rels/.rels", "officeDocument")
        if len(roots) != 1 or next(iter(roots.values())).removeprefix("/") != main:
            raise InvalidDocument
        content = _xml(archive, "[Content_Types].xml")
        types = [
            node.get("ContentType") for node in content.findall(_CT + "Override") if node.get("PartName") == "/" + main
        ]
        if types != ["application/vnd.openxmlformats-officedocument." + media + ".main+xml"]:
            raise InvalidDocument
        doc = _xml(archive, main)
        if kind == "docx":
            body = doc.find(_W + "body")
            if doc.tag != _W + "document" or body is None:
                raise InvalidDocument
            paragraphs = list(body.iter(_W + "p"))
            result = Extraction(len(paragraphs))
            for paragraph in paragraphs:
                if result.stop(MAX_PARAGRAPHS):
                    break
                style = paragraph.find(_W + "pPr/" + _W + "pStyle")
                label = style.get(_W + "val", "") if style is not None else ""
                text = _paragraph_text(paragraph, _W)
                image = any(node.tag in (_W + "drawing", _W + "pict") for node in paragraph.iter())
                result.add(text, image, heading=label.lower().startswith(("heading", "title", "标题")))
            return result

        if doc.tag != _P + "presentation":
            raise InvalidDocument
        slides = doc.findall(_P + "sldIdLst/" + _P + "sldId")
        targets = _relationships(archive, "ppt/_rels/presentation.xml.rels", "slide")
        paths = []
        for slide in slides:
            target = targets[slide.attrib["{" + _R + "}id"]]
            if not re.fullmatch(r"(?:/ppt/)?slides/slide[0-9]+\.xml", target):
                raise InvalidDocument
            path = "ppt/" + target.removeprefix("/ppt/")
            if path in paths or path not in archive.NameToInfo:
                raise InvalidDocument
            paths.append(path)
        result = Extraction(len(paths))
        for path in paths:  # Actual presentation order, not ZIP member or filename order.
            if result.stop(MAX_PAGES):
                break
            slide = _xml(archive, path)
            if slide.tag != _P + "sld":
                raise InvalidDocument
            text = "\n".join(_paragraph_text(p, _A) for p in slide.iter(_A + "p"))
            result.add(text, next(slide.iter(_P + "pic"), None) is not None)
        return result


def parse(kind: Kind, raw: bytes) -> Extraction:
    try:
        return _pdf(raw) if kind == "pdf" else _office(raw, kind)
    except (TooLarge, ImportError, InvalidDocument, MemoryError):
        raise
    except Exception as exc:
        # Parser errors can include private filenames or XML. Do not echo them in API responses.
        raise InvalidDocument from exc
