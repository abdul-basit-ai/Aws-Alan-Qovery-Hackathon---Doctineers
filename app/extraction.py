import hashlib
import logging
import re
from bisect import bisect_left
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

import pdfplumber
from pypdf import PdfReader

from .extraction_support.fields import page_fields
from .extraction_support.tables import extract_tables


for library_name in ("pypdf", "pdfplumber", "pdfminer"):
    library_logger = logging.getLogger(library_name)
    library_logger.addHandler(logging.NullHandler())
    library_logger.propagate = False


class ExtractionError(Exception):
    pass


def _bbox(obj):
    return [round(float(obj[key]), 3) for key in ("x0", "top", "x1", "bottom")]


def _lines_and_words(page):
    lines = []
    for row in page.extract_text_lines(return_chars=True):
        chars = row["chars"]
        fonts = {char["fontname"] for char in chars if char["text"].strip()}
        lines.append({
            "text": row["text"], "bbox": _bbox(row), "word_indices": [],
            "bold": bool(fonts) and all(re.search(r"bold|black|demi", font, re.I) for font in fonts),
            "font_size": round(max((char["size"] for char in chars), default=0), 2),
        })
    words = [{"text": word["text"], "bbox": _bbox(word)} for word in page.extract_words()]
    if lines:
        ordered = sorted(((line["bbox"][1] + line["bbox"][3]) / 2, n) for n, line in enumerate(lines))
        centers = [center for center, _ in ordered]
        for index, word in enumerate(words):
            midpoint = (word["bbox"][1] + word["bbox"][3]) / 2
            insertion = bisect_left(centers, midpoint)
            nearest = min(ordered[max(0, insertion - 1):insertion + 1],
                          key=lambda candidate: abs(candidate[0] - midpoint))
            lines[nearest[1]]["word_indices"].append(index)
    return lines, words


def _image_metadata(image):
    result = {"bbox": _bbox(image)}
    for key in ("name", "bits", "srcsize", "imagemask"):
        if image.get(key) is not None:
            result[key] = image[key]
    return result


def _rich_page(page, result):
    lines, words = _lines_and_words(page)
    result.update({
        "width": float(page.width), "height": float(page.height),
        "rotation": int(page.rotation), "lines": lines, "words": words,
        "images": [_image_metadata(image) for image in page.images],
        "text": "\n".join(line["text"] for line in lines),
    })
    result["layout_text"] = page.extract_text(layout=True)
    tables, observations, table_lines = extract_tables(page, lines, words)
    result["tables"] = tables
    return observations, table_lines


def _extract_page(number, geometry, reader):
    page = {
        "page": number, "text": "", "raw_text": "", "layout_text": "",
        "lines": [], "words": [], "tables": [], "images": [],
    }
    warnings = []
    observations = []
    table_lines = set()
    if reader is not None:
        try:
            raw_page = reader.pages[number - 1]
            page["width"] = float(raw_page.mediabox.width)
            page["height"] = float(raw_page.mediabox.height)
            page["raw_text"] = raw_page.extract_text() or ""
        except Exception:
            warnings.append("The independent raw-text pass was unavailable.")
    else:
        warnings.append("The independent raw-text pass was unavailable.")
    if geometry is not None:
        try:
            layout_page = geometry.pages[number - 1]
            observations, table_lines = _rich_page(layout_page, page)
            layout_page.close()
        except Exception:
            warnings.append("Layout extraction was incomplete. Review the original page.")
    else:
        warnings.append("Layout extraction was unavailable. Review the original page.")
    if not page["text"].strip() and page["raw_text"].strip():
        page["text"] = page["raw_text"]
        warnings.append("Canonical text was recovered from the raw-text pass.")
    if page["raw_text"] and Counter("".join(page["raw_text"].split())) != Counter("".join(page["text"].split())):
        warnings.append("The text engines returned different non-whitespace characters. Review both versions.")
    readable = bool(page["text"].strip())
    needs_ocr = not readable or bool(re.search(r"\(cid:\d+\)|\ufffd", page["text"]))
    if not readable:
        warnings.append("No selectable text was recovered. OCR or manual review is required.")
    elif needs_ocr:
        warnings.append("Unmapped glyphs were found. OCR or manual review is required.")
    if page["images"] and readable:
        warnings.append("Embedded images may contain additional information. Review the original page.")
        page_area = page["width"] * page["height"]
        if any((x1 - x0) * (y1 - y0) >= 0.5 * page_area
               for x0, y0, x1, y1 in (image["bbox"] for image in page["images"])):
            needs_ocr = True
    page["requires_review"] = bool(warnings)
    page["requires_ocr"] = needs_ocr
    patient, document, mentions, sections = page_fields(page, table_lines)
    page["patient"] = patient
    page["document"] = document
    return page, observations, mentions, sections, warnings


def _metadata(metadata):
    return {str(key): str(value) for key, value in (metadata or {}).items() if value is not None}


def _open_sources(path, stack):
    try:
        stream = stack.enter_context(path.open("rb"))
        if not re.match(rb"%PDF-\d\.\d", stream.read(8)):
            raise ExtractionError("The file does not have a valid PDF signature.")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
    except OSError:
        raise ExtractionError("The original PDF could not be read. Check that it is available.") from None
    try:
        reader = PdfReader(stream)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("The PDF is password-protected. Supply an unlocked copy.")
        raw_count = len(reader.pages)
        metadata = _metadata(reader.metadata)
    except ExtractionError:
        raise
    except Exception:
        reader, raw_count, metadata = None, 0, {}
    try:
        geometry = stack.enter_context(pdfplumber.open(path))
        layout_count = len(geometry.pages)
        if not metadata:
            metadata = _metadata(geometry.metadata)
    except Exception:
        geometry, layout_count = None, 0
    count = max(raw_count, layout_count)
    if not count:
        raise ExtractionError("No PDF pages could be opened. Supply a readable, unlocked PDF.")
    return reader, geometry, {"filename": path.name, "sha256": digest, "page_count": count, "metadata": metadata}


def _shared_fields(pages, key):
    result = {}
    conflicts = set()
    for page in pages:
        for name, item in page[key].items():
            if name in result and result[name]["value"] != item["value"]:
                conflicts.add(name)
            else:
                result[name] = item
    for name in conflicts:
        result.pop(name, None)
    return result


def extract_pdf(path: Path) -> dict:
    pages = []
    observations = []
    sections = []
    mentions = []
    warnings = []
    with ExitStack() as stack:
        reader, geometry, source = _open_sources(Path(path), stack)
        for number in range(1, source["page_count"] + 1):
            page, rows, dates, narrative, notices = _extract_page(number, geometry, reader)
            pages.append(page)
            observations.extend(rows)
            mentions.extend(dates)
            sections.extend(narrative)
            warnings.extend(f"Page {number}: {notice}" for notice in notices)
    return {
        "schema_version": "1.0", "source": source, "pages": pages,
        "patient": _shared_fields(pages, "patient"), "document": _shared_fields(pages, "document"),
        "date_mentions": mentions, "sections": sections, "observations": observations,
        "quality": {
            "page_count": len(pages), "readable_pages": sum(bool(page["text"].strip()) for page in pages),
            "word_count": sum(len(page["words"]) for page in pages),
            "table_count": sum(len(page["tables"]) for page in pages),
            "observation_count": len(observations), "section_count": len(sections),
            "pages_requiring_ocr": [page["page"] for page in pages if page["requires_ocr"]],
            "pages_requiring_review": [page["page"] for page in pages if page["requires_review"]],
            "warnings": warnings,
        },
    }


def to_api_extraction(artifact: dict) -> dict:
    from pydantic import ValidationError

    from .schemas import Extraction

    fields = ("name", "value", "unit", "source_page", "source_quote")
    projected = {
        "schema_version": artifact["schema_version"],
        "pages": [{"page": page["page"], "text": page["text"]} for page in artifact["pages"]],
        "observations": [{key: item[key] for key in fields if key in item} for item in artifact["observations"]],
        "warnings": artifact["quality"]["warnings"],
    }
    try:
        Extraction.model_validate(projected)
    except ValidationError:
        raise ExtractionError("The full extraction could not fit the API schema or its evidence checks.") from None
    return projected
