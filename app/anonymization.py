import re
import unicodedata
from dataclasses import dataclass
from datetime import date

import pymupdf


class AnonymizationError(Exception):
    def __init__(self):
        super().__init__("This PDF requires manual anonymization before it can be shared.")


_NAME_LABEL = r"(?:patient(?:e)?(?:['’]s)?(?:\s+(?:full\s+)?name)?|(?:full\s+)?name(?:\s+of\s+patient)?|nom(?:\s+(?:du\s+patient|de\s+naissance|de\s+famille))?|prenom)"
_DOB_LABEL = r"(?:d\.?o\.?b\.?|date\s+(?:of\s+birth|de\s+naissance)|birth\s*date|born(?:\s+on)?|ne(?:e)?\s+le)"
_ID_LABEL = r"(?:ssn|ins|nir|social\s+security(?:\s+(?:number|no\.?))?|(?:numero|n[°ºo])\s+(?:de\s+)?securite\s+sociale)"
_NEXT_FIELD = rf"(?:{_DOB_LABEL}|{_ID_LABEL}|age|sexe?|gender|poids|weight|taille|height|date|result|rapport|report|ref\.?|address|adresse|\d)"
_NAME_LINE = re.compile(rf"\b{_NAME_LABEL}[ \t]*[:=][ \t]*(?:\n[ \t]*)?(?P<value>[^\n|;:()]+?)(?=[ \t,]+{_NEXT_FIELD}\b|[|;:()\n]|$)")
_MONTHS = (
    ("january", "janvier", "janv", "jan"), ("february", "fevrier", "fevr", "feb"),
    ("march", "mars", "mar"), ("april", "avril", "avr", "apr"), ("may", "mai"),
    ("june", "juin", "jun"), ("july", "juillet", "juil", "jul"), ("august", "aout", "aug"),
    ("september", "septembre", "sept", "sep"), ("october", "octobre", "oct"),
    ("november", "novembre", "nov"), ("december", "decembre", "dec"),
)
_MONTH = "(?:" + "|".join(word for words in _MONTHS for word in words) + ")"
_DATE = rf"(?:\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}|\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}|\d{{1,2}}(?:er|st|nd|rd|th)?[ -]+{_MONTH}\.?[ ,.-]+\d{{4}}|{_MONTH}\.?[ -]+\d{{1,2}}(?:st|nd|rd|th)?[ ,.-]+\d{{4}})"
_DOB = re.compile(rf"\b{_DOB_LABEL}\s*[:=]?\s*(?P<value>{_DATE})(?!\d)")
_IDENTIFIER = re.compile(rf"\b{_ID_LABEL}\b[ \t:=%°#.-]*(?P<value>\d(?:[ .-]?[0-9ab]){{8,14}})(?!\d)")
_GENERIC_ID = re.compile(r"(?<!\d)(?:\d{3}[ -]\d{2}[ -]\d{4}|[12][ .-]?\d{2}[ .-]?\d{2}[ .-]?(?:\d{2}|2[ab])[ .-]?\d{3}[ .-]?\d{3}(?:[ .-]?\d{2})?)(?!\d)")
_HONORIFICS = {"mme", "m", "mr", "mrs", "ms", "miss", "mlle", "monsieur", "madame", "dr"}
_PRIVATE_FIELDS = {"username", "patient_name", "full_name", "date_of_birth", "birth_date", "dob",
                   "social_security_number", "ssn", "ins", "nir"}


def _fold(text):
    return "".join(char for char in unicodedata.normalize("NFKD", text.casefold().replace("’", "'"))
                   if not unicodedata.combining(char))


def _mapped(text):
    pieces = [_fold(char) for char in text]
    positions = [index for index, piece in enumerate(pieces) for _ in piece]
    return "".join(pieces), positions


def _labels(text):
    for expression, field in ((_NAME_LINE, "name"), (_DOB, "birth"), (_IDENTIFIER, "id")):
        for match in expression.finditer(text):
            if match["value"].strip():
                yield field, match


def _birth_patterns(value):
    value = _fold(value.strip())
    patterns = {re.escape(value)}
    parts = re.findall(r"\d+|[a-z]+", value)
    numbers = [int(part) for part in parts if part.isdigit()]
    try:
        if len(numbers) == 3:
            first, second, third = numbers
            if first > 999:
                born = date(first, second, third)
            else:
                born = date(third, second, first) if second <= 12 else date(third, first, second)
        elif len(numbers) == 2:
            month = next(i for i, words in enumerate(_MONTHS, 1) if any(part in words for part in parts))
            born = date(max(numbers), month, min(numbers))
        else:
            return patterns
    except (ValueError, StopIteration):
        return patterns
    day, month, year = f"0?{born.day}" if born.day < 10 else str(born.day), f"0?{born.month}" if born.month < 10 else str(born.month), born.year
    month_name = "(?:" + "|".join(_MONTHS[born.month - 1]) + ")"
    separator = r"[./ -]"
    patterns.update((rf"{day}{separator}{month}{separator}(?:{year}|{year % 100:02d})",
                     rf"{month}{separator}{day}{separator}(?:{year}|{year % 100:02d})",
                     rf"{year}{separator}{month}{separator}{day}",
                     rf"{day}(?:er|st|nd|rd|th)?[ -]+{month_name}\.?[ ,.\-]+{year}",
                     rf"{month_name}\.?[ -]+{day}(?:st|nd|rd|th)?[ ,.\-]+{year}",
                     f"{born:%Y%m%d}", f"{born:%d%m%Y}"))
    return patterns


@dataclass(frozen=True, repr=False)
class RedactionContext:
    patterns: frozenset
    expression: re.Pattern


def _context(patterns):
    expression = "|".join(sorted(patterns, key=len, reverse=True)) or "(?!)"
    return RedactionContext(frozenset(patterns), re.compile(rf"(?<![^\W_])(?:{expression})(?![^\W_])"))


def _add_value(patterns, field, value):
    if not isinstance(value, str) or not value.strip():
        return
    value = _fold(value.strip())
    if field == "name":
        parts = re.findall(r"[^\W\d_]+", value)
        patterns.update(re.escape(word) for word in parts if word not in _HONORIFICS and len(word) > 1)
        if value not in _HONORIFICS:
            patterns.add(re.escape(value))
    elif field == "birth":
        patterns.update(_birth_patterns(value))
    elif field == "id":
        parts = re.findall(r"[0-9ab]", value)
        if len(parts) >= 9:
            patterns.add(r"[\s.\-]*".join(parts))
    else:
        patterns.add(re.escape(value))


def _with_labels(context, texts):
    patterns = set(context.patterns)
    for text in texts:
        for field, match in _labels(_fold(text)):
            _add_value(patterns, field, match["value"])
    return _context(patterns) if patterns != context.patterns else context


def build_context(profile: dict, artifacts: list[dict]) -> RedactionContext:
    patterns = set()
    texts = []
    for person in [profile, *(artifact.get("patient", {}) for artifact in artifacts),
                   *(page.get("patient", {}) for artifact in artifacts for page in artifact.get("pages", []))]:
        for key, field in (("name", "name"), ("username", "username"), ("date_of_birth", "birth"),
                           ("birth_date", "birth"), ("ssn", "id"), ("ins", "id"), ("nir", "id")):
            value = person.get(key)
            if isinstance(value, dict):
                value = value.get("iso_date") or value.get("value")
            _add_value(patterns, field, value)
    for artifact in artifacts:
        texts.extend(page.get("text", "") for page in artifact.get("pages", []))
    return _with_labels(_context(patterns), texts)


def _ranges(text, context):
    folded, indices = _mapped(text)
    matches = [m.span("value") for _, m in _labels(folded)]
    matches.extend(m.span() for expression in (context.expression, _GENERIC_ID) for m in expression.finditer(folded))
    merged = []
    for start, end in sorted(matches):
        start, end = indices[start], indices[end - 1] + 1
        while end < len(text) and unicodedata.combining(text[end]):
            end += 1
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def sanitize_text(text: str, context: RedactionContext) -> str:
    for start, end in reversed(_ranges(text, _with_labels(context, [text]))):
        text = text[:start] + "[redacted]" + text[end:]
    return text


def sanitize_payload(value, context):
    if isinstance(value, dict):
        return {key: None if str(key).casefold() in _PRIVATE_FIELDS else sanitize_payload(item, context)
                for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_payload(item, context) for item in value]
    return sanitize_text(value, context) if isinstance(value, str) else value


def _page_lines(page):
    if (page.rotation or max(page.rect.width, page.rect.height) > 1800 or page.get_image_info()
            or page.get_images() or any(font[2] == "Type3" for font in page.get_fonts())):
        raise AnonymizationError()
    drawings = page.get_drawings()
    items = [item for drawing in drawings for item in drawing["items"]]
    if len(items) > 64 or any(item[0] not in {"re", "l"} for item in items):
        raise AnonymizationError()
    lines = []
    for block in page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            if tuple(line["dir"]) != (1.0, 0.0):
                raise AnonymizationError()
            chars = [c for span in line["spans"] for c in span["chars"]]
            if chars:
                lines.append(chars)
    text = "\n".join("".join(c["c"] for c in chars) for chars in lines)
    if not text.strip() or "\ufffd" in text or len(text) > 200000:
        raise AnonymizationError()
    return lines, text


def _redact_page(page, lines, context):
    characters = []
    boxes = []
    for line in lines:
        for char in line:
            characters.append(char["c"])
            boxes.extend([char["bbox"]] * len(char["c"]))
        characters.append("\n")
        boxes.append(None)
    for start, end in _ranges("".join(characters), context):
        rect = None
        for box in boxes[start:end] + [None]:
            if not box:
                if rect:
                    page.add_redact_annot(rect, fill=(0.12, 0.12, 0.14), cross_out=False)
                rect = None
            else:
                part = pymupdf.Rect(box)
                inset = part.height * 0.32
                part.y0 += inset
                part.y1 -= inset
                rect = rect | part if rect else part
    page.apply_redactions(images=0, graphics=0, text=0)


def _write_clean_page(clean, page, font):
    target = clean.new_page(width=page.rect.width, height=page.rect.height)
    pixels = page.get_pixmap(dpi=125, colorspace=pymupdf.csRGB, alpha=False, annots=False)
    target.insert_image(target.rect, pixmap=pixels)
    writer = pymupdf.TextWriter(target.rect)
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["text"].strip() and span.get("alpha", 255):
                    writer.append(span["origin"], span["text"], font=font, fontsize=span["size"])
    writer.write_text(target, render_mode=3)


def anonymize_pdf(content: bytes, context: RedactionContext) -> bytes:
    try:
        with pymupdf.open(stream=content, filetype="pdf") as original, pymupdf.open() as working:
            if original.is_encrypted or original.is_repaired or not 1 <= len(original) <= 1000 or original.get_ocgs():
                raise AnonymizationError()
            working.insert_pdf(original, links=False, annots=False, widgets=False)
            pages = [_page_lines(page) for page in working]
            context = _with_labels(context, [text for _, text in pages])
            for page, (lines, _) in zip(working, pages):
                _redact_page(page, lines, context)
            working.scrub(metadata=True, xml_metadata=True, hidden_text=True)
            with pymupdf.open() as clean:
                font = pymupdf.Font("helv")
                for page in working:
                    if _ranges(page.get_text(), context):
                        raise AnonymizationError()
                    _write_clean_page(clean, page, font)
                return clean.tobytes(garbage=4, deflate=True, clean=True)
    except Exception:
        raise AnonymizationError() from None
