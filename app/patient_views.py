from collections import defaultdict
from datetime import date, datetime, timezone

from . import prevention


FIELDS = ("name", "age", "sex", "date_of_birth")
SEX_VALUES = {
    "f": "female", "female": "female", "femme": "female", "feminin": "female",
    "m": "male", "male": "male", "homme": "male", "masculin": "male",
    "other": "other", "autre": "other", "unknown": "unknown", "inconnu": "unknown",
}


def _age(birth):
    try:
        born = date.fromisoformat(birth)
    except (TypeError, ValueError):
        return None
    today = date.today()
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return years if 0 <= years <= 120 else None


def _identity_value(field, value):
    if field == "name":
        return prevention.patient_key(value, "")
    return value


def _sources(inputs):
    return {
        record["id"]: {
            "filename": record["filename"],
            "pages": {page["page"]: " ".join(page["text"].split()) for page in record["artifact"].get("pages", [])},
        }
        for record in inputs
    }


def _citation(sources, document_id, evidence, day):
    source = sources.get(document_id)
    page = evidence.get("source_page")
    quote = evidence.get("source_quote")
    if not source or type(page) is not int or page < 1 or not isinstance(quote, str) or not quote.strip():
        return None
    if " ".join(quote.split()) not in source["pages"].get(page, ""):
        return None
    return {"document_id": document_id, "filename": source["filename"], "source_page": page,
            "source_quote": quote, "date": day}


def _identities(artifact):
    return [artifact.get("patient") or {}, *(page["patient"] for page in artifact.get("pages", []) if page.get("patient"))]


def _identity_values(inputs, sources):
    detected = defaultdict(dict)
    identifiers = set()
    anchors = defaultdict(set)
    for record in inputs:
        artifact = record["artifact"]
        day = artifact.get("document", {}).get("report_date", {}).get("iso_date")
        for identity in _identities(artifact):
            for field in ("name", "date_of_birth", "sex", "ins"):
                item = identity.get(field) or {}
                value = item.get("iso_date" if field == "date_of_birth" else "value")
                if not value:
                    continue
                citation = _citation(sources, record["id"], item, day)
                if not citation:
                    continue
                if field == "ins":
                    identifiers.add("".join(value.split()))
                    continue
                if field == "sex":
                    value = SEX_VALUES.get(prevention.fold(value))
                if not value or (field == "date_of_birth" and _age(value) is None):
                    continue
                proof = {"field": field, "value": value, **citation}
                key = _identity_value(field, value)
                if field in {"name", "date_of_birth"}:
                    anchors[record["id"]].add((field, key))
                previous = detected[field].get(key)
                if not previous or (day or "") > (previous["date"] or ""):
                    detected[field][key] = proof
    return detected, identifiers, anchors


def _profile(inputs, sources, saved):
    profile = {field: saved.get(field) for field in FIELDS}
    manual = set(saved.get("manual_fields") or ())
    origins = {field: "manual" for field in FIELDS if field in manual}
    detected, identifiers, anchors = _identity_values(inputs, sources)
    warnings = []
    mixed = len(identifiers) > 1
    if mixed:
        warnings.append("Reports contain different patient identifiers. Verify their ownership.")
    for field in ("name", "date_of_birth", "sex"):
        choices = detected[field]
        label = field.replace("_", " ")
        if len(choices) > 1:
            warnings.append(f"Reports contain conflicting patient {label} values.")
            mixed |= field in {"name", "date_of_birth"}
        if choices and field in manual and profile[field] and _identity_value(field, profile[field]) not in choices:
            warnings.append(f"The saved {label} differs from the reports.")
            mixed |= field in {"name", "date_of_birth"}
    saved_anchors = {(field, _identity_value(field, profile[field])) for field in ("name", "date_of_birth")
                     if field in manual and profile[field]}
    eligible = detected
    if not mixed and (saved_anchors or len(inputs) > 1):
        known = set().union(*anchors.values())
        if saved_anchors and known and not known.intersection(saved_anchors):
            mixed = True
        if len(known) > 1 and not any(known.issubset(values) for values in anchors.values()):
            mixed = True
        linked = [record for record in inputs if anchors.get(record["id"])]
        if mixed or len(linked) != len(inputs):
            warnings.append("Some reports lack enough shared identity evidence to fill the profile.")
        if len(linked) != len(inputs):
            eligible = _identity_values(linked, sources)[0]
    for field, choices in eligible.items():
        if not mixed and len(choices) == 1 and field not in manual and not profile[field]:
            profile[field] = next(iter(choices.values()))["value"]
            origins[field] = "document"
    suggestions = [item for choices in detected.values() for item in choices.values()]
    for proof in detected["date_of_birth"].values():
        suggestions.append({**proof, "field": "age", "value": _age(proof["value"])})
    age = _age(profile["date_of_birth"])
    if age is not None:
        if profile["age"] is None and "age" not in manual:
            profile["age"] = age
            origins["age"] = origins.get("date_of_birth", "manual")
        elif profile["age"] is not None and profile["age"] != age:
            warnings.append("The saved age differs from the current age calculated from the birth date.")
    return {**profile, "manual_fields": sorted(manual), "field_sources": origins,
            "suggestions": suggestions, "warnings": warnings}


def profile_view(store, saved_profile):
    inputs = store.assessment_inputs()
    return _profile(inputs, _sources(inputs), saved_profile)


def _assessment_groups(inputs, warnings):
    groups = defaultdict(list)
    for record in inputs:
        artifact = record["artifact"]
        patient = artifact.get("patient") or {}
        name = patient.get("name", {}).get("value")
        birth = patient.get("date_of_birth", {}).get("iso_date")
        if name and _age(birth) is not None:
            groups[prevention.patient_key(name, birth)].append(record)
        else:
            warnings.append(f"{record['filename']}: a patient name and valid birth date are required for assessment.")
        notices = artifact.get("quality", {}).get("warnings") or artifact.get("warnings", [])
        warnings.extend(f"{record['filename']}: {notice}" for notice in notices)
    return groups.values()


def _report_links(item, sources, warnings):
    links = {}
    for criterion in item["criteria"]:
        for evidence in criterion.get("evidence", []):
            if evidence.get("source") == "patient_answer":
                continue
            link = _citation(sources, evidence.get("document_id"), evidence, evidence.get("date"))
            if link:
                links[(link["document_id"], link["source_page"], link["source_quote"])] = link
            else:
                warnings.append("A source reference could not be verified against its extracted page.")
    return list(links.values())


def dashboard_view(store, saved_profile):
    inputs = store.assessment_inputs()
    sources = _sources(inputs)
    profile = _profile(inputs, sources, saved_profile)
    warnings = list(profile["warnings"])
    answers = store.answers()
    recommendations = []
    questions = []
    for group in _assessment_groups(inputs, warnings):
        detected, identifiers, _ = _identity_values(group, sources)
        if len(identifiers) > 1 or any(len(detected[field]) > 1 for field in ("name", "date_of_birth")):
            warnings.append("Assessment withheld for reports with conflicting identity evidence.")
            continue
        try:
            assessment = prevention.assess(group, answers)
        except (ArithmeticError, ValueError):
            warnings.append(f"Assessment is unavailable for {group[0]['filename']} and its related reports. "
                            "Review the extracted dates and measurements.")
            continue
        for patient in assessment["patients"]:
            person = {"patient_key": patient["patient_key"], "patient_name": patient["identity"]["name"]}
            for item in patient["recommendations"]:
                severity = "review" if item["critical"] else (
                    "information" if item["status"] == "needs_information" else "routine")
                links = _report_links(item, sources, warnings)
                has_report_evidence = links or any(evidence.get("document_id") for criterion in item["criteria"]
                                                   for evidence in criterion.get("evidence", []))
                context_documents = [] if has_report_evidence else [
                    {"document_id": record["id"], "filename": record["filename"]} for record in group
                ]
                recommendations.append({**item, **person, "severity": severity, "confidence": item.get("confidence"),
                                        "sources": links, "context_documents": context_documents})
            questions.extend({**question, **person} for question in patient["questions"])
            warnings.extend(f"{person['patient_name']}: missing {entry['item']}." for entry in patient["missing_data"])
    return {
        "profile": profile, "summary": {
            "documents_total": len(store.list()), "documents_extracted": len(inputs),
            "recommendations": len(recommendations), "needs_review": sum(r["severity"] == "review" for r in recommendations),
        },
        "recommendations": recommendations, "questions": questions, "warnings": list(dict.fromkeys(warnings)),
        "generated_at": datetime.now(timezone.utc).isoformat(), "disclaimer": prevention.DISCLAIMER,
    }
