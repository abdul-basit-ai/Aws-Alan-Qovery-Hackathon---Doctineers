import re
from datetime import datetime

from .tables import bounds


_DATE = r"(?:\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})"
_REPORT_DATE = rf"\b(?:date(?:\s+du\s+rapport)?|report date)\s*:\s*({_DATE})"
_IDENTITY = {
    "name": r"\b(?:patient[e]?|nom(?: du patient)?)\s*:\s*([^|\n]+)",
    "date_of_birth": rf"\b(?:né[e]?\s+le|date de naissance|date of birth)\s*:?\s*({_DATE})",
    "age": r"\((\d{1,3})\s*(?:ans|years)\)",
    "sex": r"\b(?:sexe|sex)\s*:\s*([^|\s]+)",
    "ins": r"\bINS\s*:\s*([\d][\d ]*\d)",
}
_DOCUMENT = {
    "report_date": _REPORT_DATE,
    "collection_date": rf"\b(?:prélevé[e]? le|date de prélèvement|collection date)\s*:?\s*({_DATE})",
    "exam_date": rf"\b(?:examen du|consultation du)\s*:?\s*({_DATE})",
    "admission_date": rf"\b(?:entrée|séjour du|passage du)\s*:?\s*({_DATE})",
    "discharge_date": rf"\b(?:sortie\s*:|séjour du\s*{_DATE}\s+au)\s*({_DATE})",
    "record_reference": r"\b(?:réf[.]?\s*dossier|référence du dossier)\s*:\s*([^|\s]+)",
    "prescriber": r"\bprescripteur\s*:\s*([^|·\n]+)",
    "provider_identifier": r"\bRPPS\s*:\s*(\d+)",
}
_TITLE = re.compile(r"^(?:compte[ -]rendu|certificat|courrier|rapport|report)\b", re.I)
_SIGNER = re.compile(r"^(?:Dr|Pr|Docteur|Professeur)\.?\s+\S", re.I)
_MENTION = re.compile(
    rf"(?<!\d)(?:{_DATE}|\d{{2}}/\d{{4}}|"
    r"(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre)"
    r"\s+(?:19|20)\d{2})(?!\d)", re.I
)


def _evidence(value, page, quote):
    return {"value": value.strip(), "source_page": page, "source_quote": quote}


def _date_evidence(value, page, quote):
    item = _evidence(value, page, quote)
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            item["iso_date"] = datetime.strptime(value, fmt).date().isoformat()
            break
        except ValueError:
            continue
    return item


def _fields(target, patterns, text, page):
    spans = []
    for key, pattern in patterns.items():
        match = re.search(pattern, text, re.I)
        if match:
            builder = _date_evidence if "date" in key else _evidence
            target.setdefault(key, builder(match[1], page, text))
            spans.append((key, match.span(1)))
    return spans


def page_fields(page, table_lines):
    number = page["page"]
    lines = page["lines"]
    patient = {}
    document = {}
    mentions = []
    metadata_lines = set()
    for index, line in enumerate(lines):
        text = line["text"]
        spans = []
        identity_line = re.search(
            r"(?:patient[e]?|nom|INS|né[e]? le|date de naissance|date of birth|sexe)\s*:", text, re.I
        )
        if identity_line:
            spans.extend(_fields(patient, _IDENTITY, text, number))
        spans.extend(_fields(document, _DOCUMENT, text, number))
        for match in _MENTION.finditer(text):
            role = next((key for key, span in spans if match.span() == span), "mentioned_date")
            mentions.append({**_date_evidence(match[0], number, text), "role": role})
        is_header = index < 10 and (identity_line or re.match(
            r"^(?:réf[.]?\s*dossier|RPPS|prescripteur|date|examen du|séjour du|prélevé[e]? le)\b", text, re.I
        ))
        if spans and (is_header or re.match(r"^RPPS\s*:", text, re.I)):
            metadata_lines.add(index)
        report_match = re.search(_REPORT_DATE, text, re.I)
        if report_match and index < 3:
            masthead = text[:report_match.start()].strip()
            if masthead and masthead.isupper():
                document["provider"] = _evidence(masthead, number, text)
                metadata_lines.add(index)
                if index + 1 < len(lines) and not lines[index + 1]["bold"]:
                    next_text = lines[index + 1]["text"]
                    document["provider_details"] = _evidence(next_text, number, next_text)
                    metadata_lines.add(index + 1)
        if _TITLE.search(text) and index < 10 and "title" not in document:
            document["title"] = _evidence(text, number, text)
            metadata_lines.add(index)
            category = re.search(
                r"(?:^certificat|cardiologique|virologie|échographie|urgences|consultation|"
                r"analyses|hospitalisation|imagerie|microbiologie|ostéodensitométrie|élastométrie|"
                r"IRM|radiographie|suivi gynécologique)", text, re.I
            )
            if category:
                document["category"] = _evidence(category[0], number, text)
        if _SIGNER.match(text) and index + 1 < len(lines) and re.match(r"RPPS\s*:", lines[index + 1]["text"], re.I):
            document["signed_by"] = _evidence(text, number, text)
            metadata_lines.add(index)
        if re.match(r"Document médical synthétique\b", text, re.I):
            metadata_lines.add(index)
    sections = _sections(lines, metadata_lines, table_lines, number)
    return patient, document, mentions, sections


def _sections(lines, metadata_lines, table_lines, number):
    sections = []
    current = []
    heading = ""
    for index, line in enumerate(lines):
        if index in metadata_lines:
            if current:
                sections.append(_section(current, heading, number))
                current = []
                heading = ""
            continue
        text = line["text"]
        is_heading = index not in table_lines and line["bold"] and text.isupper()
        if is_heading:
            if current:
                sections.append(_section(current, heading, number))
            heading = text
            current = []
        current.append(line)
    if current:
        sections.append(_section(current, heading, number))
    return sections


def _section(lines, heading, number):
    body = lines[1:] if heading else lines
    return {
        "heading": heading,
        "text": "\n".join(line["text"] for line in body),
        "source_page": number,
        "source_quote": "\n".join(line["text"] for line in lines),
        "bbox": bounds([line["bbox"] for line in lines]),
    }
