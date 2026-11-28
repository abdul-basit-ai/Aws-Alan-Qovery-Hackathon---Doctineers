import hashlib
import math
import re
import unicodedata
from datetime import date, datetime, timezone

QUESTIONS = {
    "menopause": "Have your periods stopped for at least 12 consecutive months (menopause)?",
    "parental_hip_fracture": "Has your mother or father ever broken a hip?",
    "glucocorticoids_3_months": "Have you taken oral corticosteroids (such as prednisone) for 3 months or more?",
}
ANSWERS = {"yes", "no"}
DISCLAIMER = (
    "Decision support computed from extracted documents and patient answers. "
    "Every recommendation requires review by the treating physician before any action."
)
BONE_GUIDELINE = {
    "guideline_id": "HAS-osteodensitometrie",
    "citation": (
        "HAS, indications of bone densitometry (DXA): fragility fracture, oral glucocorticoids for 3 months "
        "or more, or a postmenopausal woman with a risk factor such as a first-degree relative's hip fracture. "
        "A T-score of -2.5 or lower defines osteoporosis (WHO)."
    ),
    "source_url": None,
}
LIVER_GUIDELINE = {
    "guideline_id": "EASL-EASD-EASO-2024-MASLD",
    "citation": (
        "FIB-4 = age x AST / (platelets x sqrt(ALT)). Below 1.30 (2.0 from age 65) advanced fibrosis is unlikely; "
        "from that threshold, perform vibration-controlled transient elastography (FibroScan); above 2.67, refer "
        "to hepatology. A liver stiffness below 8 kPa makes advanced fibrosis unlikely."
    ),
    "source_url": None,
}
_NEGATION = re.compile(r"\b(?:pas d|pas de|absence|aucun|aucune|sans|ni|non|nie|negati\w*|no|denies)\b")
_PARENT = re.compile(r"\b(?:mere|pere|parent|parents|mother|father)\b")
_LABS = {
    "ast": (re.compile(r"\b(?:asat|tgo|ast)\b"), "AST (ASAT)"),
    "alt": (re.compile(r"\b(?:alat|tgp|alt)\b"), "ALT (ALAT)"),
    "platelets": (re.compile(r"plaquette|platelet"), "Platelet count (complete blood count)"),
}
_DRUGS = r"prednison\w*|prednisolon\w*|cortancyl|solupred|corticoide\w*|corticotherapie|methylprednisolon\w*|dexamethason\w*|hydrocortison\w*"


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.replace("−", "-").casefold())
    return " ".join("".join(char for char in decomposed if not unicodedata.combining(char)).split())


def _number(text: str) -> float | None:
    match = re.search(r"-?\s?\d+(?:[.,]\d+)?", text or "")
    return float(match[0].replace(" ", "").replace(",", ".")) if match else None


def _document_date(artifact: dict) -> str | None:
    fields = artifact.get("document", {})
    for kind in ("collection_date", "exam_date", "report_date", "discharge_date", "admission_date"):
        value = fields.get(kind, {}).get("iso_date")
        if value:
            return value
    return None


def patient_key(name: str, birth_date: str) -> str:
    words = [word for word in re.findall(r"[a-z0-9'-]+", fold(name)) if word not in {"mme", "m", "mr", "mlle", "madame", "monsieur", "mrs", "ms"}]
    return hashlib.sha256(f"{' '.join(sorted(words))}|{birth_date}".encode()).hexdigest()[:16]


def _source(record: dict) -> dict:
    return {"document_id": record["id"], "filename": record["filename"], "date": record["date"]}


def _units(record: dict) -> list[dict]:
    artifact = record["artifact"]
    units = []
    for section in artifact.get("sections") or []:
        lines = [line for line in section["source_quote"].splitlines() if line.strip()]
        units.append({"page": section["source_page"], "lines": lines})
    if not units:
        for page in artifact.get("pages", []):
            for line in page["text"].splitlines():
                if line.strip():
                    units.append({"page": page["page"], "lines": [line]})
    for unit in units:
        unit["folded"] = [fold(line) for line in unit["lines"]]
        unit["text"] = " ".join(unit["folded"])
    return units


def _evidence(record: dict, page: int, quote: str) -> dict:
    return {**_source(record), "source_page": page, "source_quote": quote}


def _negated(folded_line: str, position: int) -> bool:
    window = re.split(r"[.;:]", folded_line[max(0, position - 45):position])[-1]
    return bool(_NEGATION.search(window))


def _find(records: list[dict], pattern: str, line_filter=None, document_filter=None) -> list[dict]:
    found = []
    expression = re.compile(pattern)
    for record in records:
        if document_filter and not document_filter(" ".join(unit["text"] for unit in record["units"])):
            continue
        for unit in record["units"]:
            for original, folded in zip(unit["lines"], unit["folded"]):
                match = expression.search(folded)
                if not match or _negated(folded, match.start()) or (line_filter and not line_filter(folded)):
                    continue
                found.append({"record": record, "unit": unit, "match": match, "evidence": _evidence(record, unit["page"], original)})
                break
    return found


def _fact(name: str, hits: list[dict], answers: dict, question: str | None = None) -> dict:
    if hits:
        return {"name": name, "status": "met", "evidence": [hit["evidence"] for hit in hits]}
    answer = answers.get(question) if question else None
    if answer:
        status = "met" if answer["answer"] == "yes" else "not_met"
        evidence = [{"source": "patient_answer", "question_id": question, "answer": answer["answer"], "answered_at": answer["answered_at"]}]
        return {"name": name, "status": status, "evidence": evidence}
    return {"name": name, "status": "unknown", "evidence": []}


def _glucocorticoids(records: list[dict], answers: dict) -> dict:
    hits = _find(records, _DRUGS)
    long_term = []
    for hit in hits:
        months = [int(value) for value in re.findall(r"(\d+)\s*(?:mois|months)", hit["unit"]["text"])]
        if months and max(months) >= 3:
            long_term.append(hit)
    fact = _fact("Oral glucocorticoids for 3 months or more", long_term, answers, "glucocorticoids_3_months")
    if fact["status"] == "unknown" and hits:
        fact["evidence"] = [hit["evidence"] for hit in hits]
        fact["note"] = "Corticosteroid treatment is documented, but its duration could not be established."
    return fact


def _t_scores(records: list[dict]) -> list[dict]:
    results = []
    for record in records:
        lowest = None
        for unit in record["units"]:
            for original, folded in zip(unit["lines"], unit["folded"]):
                for match in re.finditer(r"t-?score\s*[=:]?\s*(-?\s?\d+(?:[.,]\d+)?)", folded):
                    value = _number(match[1])
                    if value is not None and (lowest is None or value < lowest["value"]):
                        lowest = {"value": value, "date": record["date"], "evidence": _evidence(record, unit["page"], original)}
        if lowest:
            results.append(lowest)
    return sorted(results, key=lambda item: item["date"] or "")


def _bone(identity: dict, records: list[dict], answers: dict) -> tuple[dict, list[str]]:
    female = fold(identity.get("sex") or "") in {"f", "femme", "feminin", "female", "woman"}
    age = identity.get("age")
    fragility = _fact("Fragility fracture", _find(
        records, r"\bfracture",
        line_filter=lambda line: not _PARENT.search(line),
        document_filter=lambda text: bool(re.search(r"faible energie|propre hauteur|fragilite|low[- ]energy|standing height", text)),
    ), answers)
    parental = _fact("Parent's hip fracture", _find(
        records, r"\bfracture",
        line_filter=lambda line: bool(_PARENT.search(line) and re.search(r"col femoral|col du femur|hanche|femur|hip", line)),
    ), answers, "parental_hip_fracture")
    menopause = _fact("Postmenopausal", _find(
        records, r"menopaus\w*|post-?menopaus\w*",
        line_filter=lambda line: not re.search(r"\b(?:pre|peri|non)[ -]?menopaus", line),
    ), answers, "menopause")
    steroids = _glucocorticoids(records, answers)
    criteria = [fragility, steroids, menopause, parental]
    indicated = fragility["status"] == "met" or steroids["status"] == "met" or (menopause["status"] == "met" and parental["status"] == "met")
    questions = []
    if female and menopause["status"] == "unknown" and (age is None or age >= 40):
        questions.append("menopause")
    if parental["status"] == "unknown" and (not female or menopause["status"] != "not_met"):
        questions.append("parental_hip_fracture")
    if steroids["status"] == "unknown" and steroids.get("note"):
        questions.append("glucocorticoids_3_months")
    scores = _t_scores(records)
    recommendation = {"id": "bone-density-dxa", "criteria": criteria, "evidence": [BONE_GUIDELINE]}
    if scores:
        latest = scores[-1]
        recommendation["computed"] = {"t_score": latest["value"], "measured_on": latest["date"]}
        recommendation["criteria"] = criteria + [{"name": "Bone densitometry result", "status": "met", "evidence": [latest["evidence"]]}]
        if latest["value"] <= -2.5:
            recommendation.update(status="action_recommended", critical=True, title="Osteoporosis on DXA: discuss treatment",
                                  rationale=f"The latest densitometry reports a T-score of {latest['value']:g}, at or below -2.5. Review fracture risk and treatment with the physician.")
        else:
            label = "osteopenia" if latest["value"] < -1 else "normal bone density"
            recommendation.update(status="completed", critical=False, title="Bone densitometry already performed",
                                  rationale=f"The latest densitometry reports a T-score of {latest['value']:g} ({label}). Follow the physician's monitoring plan.")
        return recommendation, []
    if indicated:
        reasons = [item["name"].lower() for item in criteria if item["status"] == "met"]
        recommendation.update(status="action_recommended", critical=True, title="Prescribe a bone densitometry (DXA)",
                              rationale="Indication found across the documents: " + ", ".join(reasons) + ". No densitometry result was found.")
        return recommendation, [question for question in questions if question != "glucocorticoids_3_months"]
    if questions:
        recommendation.update(status="needs_information", critical=False, title="Bone health: information needed",
                              rationale="No DXA indication is established yet. Mo needs the answers below to complete the assessment.")
    else:
        recommendation.update(status="not_indicated", critical=False, title="No DXA indication found",
                              rationale="None of the checked indications were found in the documents or answers.")
    return recommendation, questions


def _lab_values(records: list[dict]) -> dict:
    values = {}
    for record in records:
        for observation in record["artifact"].get("observations", []):
            name = fold(observation["name"])
            for key, (pattern, _) in _LABS.items():
                if not pattern.search(name) or "fib" in name:
                    continue
                value = _number(observation["value"])
                if value is None:
                    continue
                unit = fold(observation.get("unit") or "")
                if key == "platelets" and (value > 2000 or "mm" in unit):
                    value = value / 1000
                current = values.get(key)
                if current is None or (record["date"] or "") >= (current["date"] or ""):
                    values[key] = {"value": value, "date": record["date"], "evidence": _evidence(record, observation["source_page"], observation["source_quote"])}
    return values


def _age_at(identity: dict, on: str | None) -> int | None:
    birth = identity.get("date_of_birth")
    if birth and on:
        born, seen = date.fromisoformat(birth), date.fromisoformat(on)
        return seen.year - born.year - ((seen.month, seen.day) < (born.month, born.day))
    return identity.get("age")


def _elastography(records: list[dict]) -> dict | None:
    latest = None
    for record in records:
        for observation in record["artifact"].get("observations", []):
            name = fold(observation["name"])
            unit = fold(observation.get("unit") or "")
            if ("kpa" in unit or re.search(r"elasticite|lsm|stiffness", name)) and _number(observation["value"]) is not None:
                if latest is None or (record["date"] or "") >= (latest["date"] or ""):
                    latest = {"value": _number(observation["value"]), "date": record["date"], "evidence": _evidence(record, observation["source_page"], observation["source_quote"])}
    return latest


def _liver(identity: dict, records: list[dict]) -> tuple[dict, list[str]]:
    labs = _lab_values(records)
    diabetes = _fact("Metabolic risk factor (type 2 diabetes)", _find(records, r"diabete de type 2|diabete type 2|type 2 diabetes|\bdt2\b"), {})
    criteria = [diabetes] + [
        {"name": label, "status": "met" if key in labs else "unknown", "evidence": [labs[key]["evidence"]] if key in labs else []}
        for key, (_, label) in _LABS.items()
    ]
    recommendation = {"id": "liver-fibrosis-fib4", "criteria": criteria, "evidence": [LIVER_GUIDELINE]}
    missing = [label for key, (_, label) in _LABS.items() if key not in labs]
    if missing:
        recommendation.update(status="needs_information", critical=False, title="FIB-4 liver score: missing results",
                              rationale="FIB-4 cannot be computed yet. Missing: " + ", ".join(missing) + ".")
        return recommendation, missing
    reference = max(labs[key]["date"] or "" for key in labs) or None
    latest = next(record for record in records if record["id"] == max(labs.values(), key=lambda lab: lab["date"] or "")["evidence"]["document_id"])
    printed = _number(latest["artifact"].get("patient", {}).get("age", {}).get("value"))
    age = int(printed) if printed is not None else _age_at(identity, reference)
    if age is None:
        recommendation.update(status="needs_information", critical=False, title="FIB-4 liver score: age unknown",
                              rationale="The patient's age or date of birth was not found in the documents.")
        return recommendation, ["Patient age or date of birth"]
    score = round(age * labs["ast"]["value"] / (labs["platelets"]["value"] * math.sqrt(labs["alt"]["value"])), 2)
    low = 2.0 if age >= 65 else 1.3
    recommendation["computed"] = {"fib4": score, "age": age, "ast": labs["ast"]["value"], "alt": labs["alt"]["value"],
                                  "platelets": labs["platelets"]["value"], "low_threshold": low, "high_threshold": 2.67}
    sources = {labs[key]["evidence"]["document_id"] for key in labs}
    origin = f"combining {len(sources)} documents" if len(sources) > 1 else "from one document"
    caveat = " FIB-4 is less reliable before age 35." if age < 35 else ""
    if score < low:
        recommendation.update(status="not_indicated", critical=False, title=f"FIB-4 {score:g}: low fibrosis risk",
                              rationale=f"FIB-4 computed {origin} is below {low:g}. Repeat according to metabolic risk.{caveat}")
        return recommendation, []
    stiffness = _elastography(records)
    if stiffness and (stiffness["date"] or "") >= (reference or ""):
        recommendation["computed"]["liver_stiffness_kpa"] = stiffness["value"]
        recommendation["criteria"] = criteria + [{"name": "Liver elastography (FibroScan)", "status": "met", "evidence": [stiffness["evidence"]]}]
        if stiffness["value"] >= 8:
            recommendation.update(status="action_recommended", critical=True, title="Liver stiffness elevated: refer to hepatology",
                                  rationale=f"FIB-4 {score:g} and liver stiffness {stiffness['value']:g} kPa (8 kPa or more).{caveat}")
        else:
            recommendation.update(status="completed", critical=False, title="FibroScan done: advanced fibrosis unlikely",
                                  rationale=f"FIB-4 {score:g} ({origin}) led to elastography: {stiffness['value']:g} kPa, below 8 kPa.{caveat}")
        return recommendation, []
    if score > 2.67:
        recommendation.update(status="action_recommended", critical=True, title=f"FIB-4 {score:g}: refer to hepatology",
                              rationale=f"FIB-4 computed {origin} is above 2.67, indicating a high risk of advanced fibrosis.{caveat}")
    else:
        recommendation.update(status="action_recommended", critical=True, title=f"FIB-4 {score:g}: order a FibroScan",
                              rationale=f"FIB-4 computed {origin} is between {low:g} and 2.67. Elastography is recommended to rule out advanced fibrosis.{caveat}")
    return recommendation, []


def _identity(records: list[dict]) -> dict:
    patient = records[-1]["artifact"].get("patient", {})
    ages = [_number(record["artifact"]["patient"].get("age", {}).get("value")) for record in records]
    ages = [int(age) for age in ages if age is not None]
    return {
        "name": patient["name"]["value"],
        "date_of_birth": patient["date_of_birth"]["iso_date"],
        "sex": next((record["artifact"]["patient"]["sex"]["value"] for record in reversed(records) if "sex" in record["artifact"]["patient"]), None),
        "age": ages[-1] if ages else None,
    }


def assess(inputs: list[dict], answers: dict) -> dict:
    groups = {}
    unassigned = []
    for item in inputs:
        artifact = item["artifact"]
        patient = artifact.get("patient") or {}
        name = patient.get("name", {}).get("value")
        birth = patient.get("date_of_birth", {}).get("iso_date")
        if not name or not birth:
            unassigned.append({"document_id": item["id"], "filename": item["filename"], "reason": "Patient name or date of birth not found."})
            continue
        record = {**item, "date": _document_date(artifact)}
        record["units"] = _units(record)
        groups.setdefault(patient_key(name, birth), []).append(record)
    patients = []
    for key, records in groups.items():
        records.sort(key=lambda record: (record["date"] or "", record["filename"]))
        identity = _identity(records)
        identity["age"] = _age_at(identity, date.today().isoformat())
        own = {question: value for (owner, question), value in answers.items() if owner == key}
        bone, bone_questions = _bone(identity, records, own)
        liver, missing = _liver(identity, records)
        recommendations = []
        for item in (bone, liver):
            item["review_status"] = "pending" if item["critical"] else "not_required"
            recommendations.append(item)
        questions = [{"id": question, "text": QUESTIONS[question], "rule_id": bone["id"], "answer": own.get(question, {}).get("answer")}
                     for question in bone_questions]
        answered = [{"id": question, "text": QUESTIONS[question], "rule_id": bone["id"], "answer": value["answer"]}
                    for question, value in own.items() if question in QUESTIONS and question not in bone_questions]
        patients.append({
            "patient_key": key, "identity": identity, "document_count": len(records),
            "recommendations": recommendations, "questions": questions + answered,
            "missing_data": [{"rule_id": liver["id"], "item": item} for item in missing],
        })
    return {
        "schema_version": "1.0", "generated_at": datetime.now(timezone.utc).isoformat(), "disclaimer": DISCLAIMER,
        "patients": patients, "unassigned_documents": unassigned,
    }
