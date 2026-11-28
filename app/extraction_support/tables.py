import re
import unicodedata
from bisect import bisect_right


def bounds(boxes):
    return [
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    ]


def _fold(text):
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if char.isalnum() and not unicodedata.combining(char))


def _header_columns(words):
    roles = {
        "name": {"analyse", "biomarqueur", "analyte", "test", "parametre"},
        "value": {"resultat", "resultats", "result", "value", "valeur"},
        "unit": {"unite", "unites", "unit", "units"},
        "reference_range": {"valeurs", "reference", "references", "intervalle", "normes", "range"},
    }
    columns = []
    for word in words:
        term = _fold(word["text"])
        role = next((key for key, terms in roles.items() if term in terms), None)
        if role and role not in [column["key"] for column in columns]:
            columns.append({"key": role, "x": word["bbox"][0]})
    if [column["key"] for column in columns][:2] == ["name", "value"] and len(columns) >= 3:
        return columns
    return []


def _cells(words, columns, line_box, right_edge):
    starts = [column["x"] - 2 for column in columns]
    grouped = [[] for _ in columns]
    for word in words:
        grouped[max(0, bisect_right(starts, word["bbox"][0]) - 1)].append(word)
    cells = []
    for index, group in enumerate(grouped):
        cell_box = [starts[index], line_box[1],
                    starts[index + 1] if index + 1 < len(starts) else right_edge, line_box[3]]
        cells.append({
            "column": columns[index]["key"],
            "text": " ".join(word["text"] for word in group),
            "bbox": bounds([word["bbox"] for word in group]) if group else cell_box,
        })
    return cells


def _observation(cells, line, page_number):
    values = {cell["column"]: cell["text"] for cell in cells}
    raw = values["value"]
    match = re.fullmatch(r"(.+?)\s*(\*+|[↑↓])", raw)
    result = {
        "name": values["name"],
        "value": match[1].rstrip() if match else raw,
        "value_raw": raw,
        "source_page": page_number,
        "source_quote": line["text"],
        "bbox": line["bbox"],
    }
    if match:
        result["flag"] = match[2]
    for key in ("unit", "reference_range"):
        if values.get(key):
            result[key] = values[key]
    return result


def extract_tables(page, lines, words):
    tables = []
    observations = []
    consumed = set()
    for index, header in enumerate(lines):
        header_words = [words[n] for n in header["word_indices"]]
        columns = _header_columns(header_words)
        if not columns:
            continue
        header_cells = _cells(header_words, columns, header["bbox"], page.width)
        rows = []
        for row_index in range(index + 1, len(lines)):
            line = lines[row_index]
            row_words = [words[n] for n in line["word_indices"]]
            if not row_words or line["bbox"][1] - lines[row_index - 1]["bbox"][3] > 2 * header["font_size"]:
                break
            if abs(row_words[0]["bbox"][0] - columns[0]["x"]) > header["font_size"]:
                break
            if not any(abs(word["bbox"][0] - columns[1]["x"]) <= 3 for word in row_words):
                break
            cells = _cells(row_words, columns, line["bbox"], page.width)
            if not cells[0]["text"] or not cells[1]["text"]:
                break
            rows.append({"cells": cells, "text": line["text"], "bbox": line["bbox"]})
            observations.append(_observation(cells, line, page.page_number))
            consumed.add(row_index)
        if rows:
            consumed.add(index)
            tables.append({
                "method": "aligned_columns",
                "bbox": bounds([header["bbox"], *(row["bbox"] for row in rows)]),
                "header": header_cells,
                "rows": rows,
            })
    for ruled in page.find_tables():
        box = list(ruled.bbox)
        if any(_overlap(box, table["bbox"]) for table in tables):
            continue
        rows = []
        for row, values in zip(ruled.rows, ruled.extract()):
            cells = [
                {"text": value or "", "bbox": list(cell) if cell else None}
                for cell, value in zip(row.cells, values)
            ]
            rows.append({"cells": cells, "bbox": list(row.bbox)})
        tables.append({"method": "ruled", "bbox": box, "rows": rows})
    return tables, observations, consumed


def _overlap(first, second):
    return (max(first[0], second[0]) < min(first[2], second[2])
            and max(first[1], second[1]) < min(first[3], second[3]))
