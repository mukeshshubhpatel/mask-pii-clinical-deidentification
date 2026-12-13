"""
HIPAA Safe Harbor de-identification (45 CFR 164.514(b)(2)).

Takes the spans found by the Mask-PII pipeline in app.py and rewrites the text with plain,
category-named placeholders such as [Name], [Address], [Date], [MRN], [Health Plan ID].
Every detected identifier is removed, whatever fields are ticked in the UI.
"""
import re

# The 18 Safe Harbor identifier categories and the placeholder(s) each one produces.
SAFE_HARBOR = [
    (1,  "Names",                                         ["Name"]),
    (2,  "Geographic subdivisions smaller than a state",  ["Address", "ZIP"]),
    (3,  "Dates (except year) and ages over 89",          ["Date", "Age 90+"]),
    (4,  "Telephone numbers",                             ["Phone"]),
    (5,  "Fax numbers",                                   ["Fax"]),
    (6,  "Email addresses",                               ["Email"]),
    (7,  "Social Security numbers",                       ["SSN"]),
    (8,  "Medical record numbers",                        ["MRN"]),
    (9,  "Health plan beneficiary numbers",               ["Health Plan ID"]),
    (10, "Account numbers",                               ["Account Number"]),
    (11, "Certificate / license numbers",                 ["License Number"]),
    (12, "Vehicle identifiers and license plates",        ["Vehicle ID"]),
    (13, "Device identifiers and serial numbers",         ["Device ID"]),
    (14, "Web URLs",                                      ["URL"]),
    (15, "IP addresses",                                  ["IP Address"]),
    (16, "Biometric identifiers",                         []),   # not present in text
    (17, "Full-face photographs",                         []),   # not present in text
    (18, "Any other unique identifying number or code",   ["ID"]),
]

# Placeholder produced by app.py -> Safe Harbor placeholder (IDs are refined by context below).
_BY_REPLACEMENT = {
    "[SSN_Anonymized]": "SSN",
    "[IP_Anonymized]": "IP Address",
    "[URL_Anonymized]": "URL",
    "[Email_Anonymized]": "Email",
    "[Zip_Anonymized]": "ZIP",
    "[Address_Anonymized]": "Address",
    "[Age_90Plus_Anonymized]": "Age 90+",
    "[Name_Anonymized]": "Name",
}
_BY_TYPE = {"Name": "Name", "Date": "Date", "Age": "Age 90+", "Address": "Address",
            "Email": "Email", "Phone": "Phone", "Patient ID": "ID"}

# Which kind of number an ID is, judged from the label written just before it.
_ID_LABELS = [
    ("Vehicle ID",     r"\b(?:vin|vehicle|license[ \t]+plate|plate)\b"),
    ("Device ID",      r"\b(?:serial|device|implant|pacemaker|udi)\b"),
    ("License Number", r"\b(?:licen[cs]e|passport|dea|npi|certificate)\b"),
    ("Health Plan ID", r"\b(?:member|subscriber|policy|group|insurance|health[ \t]+plan|beneficiary|"
                       r"medicare|medicaid|mbi|hicn|claim)\b"),
    ("Account Number", r"\b(?:account|acct|fin|csn|encounter|visit|admission|episode|billing)\b"),
    ("MRN",            r"\b(?:mrn|medical[ \t]+record|chart|hospital|patient|pid|empi|mpi|uhid|nhs|nhi|hin|phn)\b"),
]
_MBI_SHAPE = re.compile(r"\d[A-Z][A-Z0-9]\d-?[A-Z][A-Z0-9]\d-?[A-Z]{2}\d{2}")
_VIN_SHAPE = re.compile(r"[A-HJ-NPR-Z0-9]{17}")


def _label_before(text: str, start: int, floor: int) -> str:
    """Lower-cased text on the same line just before an identifier (not past the previous span)."""
    line_start = text.rfind("\n", 0, start) + 1
    return text[max(line_start, floor, start - 40):start].lower()


def _id_category(text: str, span: dict, floor: int) -> str:
    original = span["original"]
    if _MBI_SHAPE.fullmatch(original):
        return "Health Plan ID"
    if _VIN_SHAPE.fullmatch(original) and re.search(r"[A-Z]", original):
        return "Vehicle ID"
    context = _label_before(text, span["start"], floor)
    best, best_pos = "ID", -1
    for category, pattern in _ID_LABELS:
        for m in re.finditer(pattern, context):
            if m.end() > best_pos:          # the label closest to the value wins
                best, best_pos = category, m.end()
    return best


def category_for(text: str, span: dict, floor: int = 0) -> str:
    """Safe Harbor placeholder name for one span from app._deidentify_text."""
    replacement = span.get("replacement", "")
    if replacement in _BY_REPLACEMENT:
        return _BY_REPLACEMENT[replacement]
    field = span.get("type", "")
    if field == "Phone":
        return "Fax" if "fax" in _label_before(text, span["start"], floor) else "Phone"
    if field == "Patient ID":
        return _id_category(text, span, floor)
    return _BY_TYPE.get(field, "ID")


def relabel(text: str, highlights: list) -> dict:
    """Rewrite text with plain Safe Harbor placeholders. highlights must not overlap."""
    parts, counts, spans = [], {}, []
    cursor = 0
    for span in sorted(highlights, key=lambda s: s["start"]):
        label = category_for(text, span, floor=cursor)
        parts.append(text[cursor:span["start"]])
        parts.append(f"[{label}]")
        cursor = span["end"]
        counts[label] = counts.get(label, 0) + 1
        spans.append({"start": span["start"], "end": span["end"], "category": label})
    parts.append(text[cursor:])
    return {"text": "".join(parts), "counts": counts, "spans": spans}


def checklist(counts: dict) -> list:
    """The 18 categories with how many of each were removed, for display."""
    rows = []
    for number, name, labels in SAFE_HARBOR:
        rows.append({
            "number": number,
            "category": name,
            "removed": sum(counts.get(label, 0) for label in labels),
            "applies_to_text": bool(labels),
        })
    return rows
