"""
Medical Data De-Identification Tool
Requires: presidio-analyzer, presidio-anonymizer, spacy, flask
Install:
    pip install presidio-analyzer presidio-anonymizer spacy flask flask-cors
    python -m spacy download en_core_web_lg
"""

import re
import time
import json
import io
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import pandas as pd

# ── Presidio ──────────────────────────────────────────────────────────────────
PRESIDIO_IMPORT_ERROR = ""
try:
    from presidio_analyzer import AnalyzerEngine, PatternRecognizer, Pattern
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_anonymizer import AnonymizerEngine
    from presidio_anonymizer.entities import OperatorConfig
    PRESIDIO_AVAILABLE = True
except Exception as exc:
    PRESIDIO_AVAILABLE = False
    PRESIDIO_IMPORT_ERROR = str(exc)

    class Pattern:
        def __init__(self, name, regex, score):
            self.name = name
            self.regex = regex
            self.score = score

    class PatternRecognizer:
        def __init__(self, supported_entity, patterns):
            self.supported_entity = supported_entity
            self.patterns = patterns

    AnalyzerEngine = None
    NlpEngineProvider = None
    AnonymizerEngine = None
    OperatorConfig = None

app = Flask(__name__)
CORS(app)

# ── NLP engine (spaCy large model for best accuracy) ─────────────────────────
NLP_FALLBACK_ACTIVE = not PRESIDIO_AVAILABLE
if PRESIDIO_AVAILABLE:
    try:
        provider = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
        })
        nlp_engine = provider.create_engine()
        analyzer = AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])
    except Exception as exc:
        # Keep API available even if spaCy model/runtime is unavailable.
        print(f"[WARN] NLP engine unavailable; running regex-only mode: {exc}")
        analyzer = None
        NLP_FALLBACK_ACTIVE = True
else:
    print(f"[WARN] Presidio unavailable; running regex-only mode: {PRESIDIO_IMPORT_ERROR}")
    analyzer = None

anonymizer = AnonymizerEngine() if AnonymizerEngine is not None else None

# ── Extra regex-based recognisers ─────────────────────────────────────────────

PATIENT_ID_PATTERNS = [
    # Core patient identifiers
    ("PATIENT_ID_MRN_FULL", r"(?i)\bMedical\s*Record\s*Number\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.95),
    ("PATIENT_ID_MRN", r"(?i)\bMRN\s*(?:[:#-]|ID|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.95),
    ("PATIENT_ID_EMPI", r"(?i)\b(?:EMPI|MPI)\s*(?:[:#-]|ID|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.95),
    ("PATIENT_ID_PID", r"(?i)\b(?:Patient\s*ID|Patient\s*Identifier|PID)\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.95),
    ("PATIENT_ID_CHART", r"(?i)\b(?:Chart\s*Number|Hospital\s*Number)\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.9),

    # Encounter/financial system identifiers often tied to a patient chart
    ("PATIENT_ID_ACCOUNT", r"(?i)\b(?:Account\s*Number|Acct\s*No\.?|FIN)\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.9),
    ("PATIENT_ID_ENCOUNTER", r"(?i)\b(?:CSN|Encounter\s*ID|Visit\s*(?:ID|Number)|Admission\s*(?:ID|Number)|Episode\s*(?:ID|Number))\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.9),
    ("PATIENT_ID_ACCESSION", r"(?i)\b(?:Accession\s*(?:ID|Number)|Order\s*(?:ID|Number))\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.88),

    # Insurance/member identifiers frequently present in clinical notes
    ("PATIENT_ID_CLAIM", r"(?i)\b(?:Claim\s*(?:ID|Number)|Policy\s*(?:ID|Number)|Member\s*(?:ID|Number)|Subscriber\s*(?:ID|Number))\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.86),

    # National / regional healthcare identifiers
    ("PATIENT_ID_NATIONAL_NUMERIC", r"(?i)\b(?:NHS\s*Number|PHN|HIN)\s*(?:[:#-]|No\.?|Number)?\s*\d(?:[\d\s-]{6,20}\d)?\b", 0.93),
    ("PATIENT_ID_NATIONAL", r"(?i)\b(?:NHS\s*Number|NHI|UHID|HIN|PHN)\s*(?:[:#-]|No\.?|Number)?\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.9),

    # Legacy/general formats retained for compatibility
    ("PATIENT_ID_HASH", r"(?i)\bID\s*#\s*[A-Z0-9][A-Z0-9\-/]{2,24}\b", 0.85),
    ("PATIENT_ID_PLAIN", r"(?i)\bPatient\s+[A-Z]{1,4}\d{3,12}\b", 0.9),
    ("PATIENT_ID_ALPHA_NUM", r"\b[A-Z]{1,4}\d{4,12}\b", 0.8),
]

CUSTOM_ID_PATTERNS = [
    ("patient_id_exact", r"\bPatient\s+ID\s+[A-Z]\d{6}\b", 0.95),
    ("id_asterisk_exact", r"\b(?:ID|MR)\d{6}\*{5,}\b", 0.95),
    ("numbers_asterisk_exact", r"\b\d{5}\*{5,}\b", 0.95),
    ("exact_letter_number_pattern", r"\b[A-Z]{2}\d{6}[A-Z]{2}\b", 0.9),
    ("exact_mixed_pattern", r"\b\d{2}[A-Z]{2}\d{3}[A-Z]{2}\b", 0.9),
]

# Patient / Medical Record IDs  (e.g. P789012, MRN-00123, ID#4567)
patient_id_recognizer = PatternRecognizer(
    supported_entity="PATIENT_ID",
    patterns=[Pattern(name, regex, score) for name, regex, score in PATIENT_ID_PATTERNS],
)

custom_id_recognizer = PatternRecognizer(
    supported_entity="CUSTOM_ID",
    patterns=[Pattern(name, regex, score) for name, regex, score in CUSTOM_ID_PATTERNS],
)

# US Phone numbers
phone_recognizer = PatternRecognizer(
    supported_entity="PHONE_NUMBER",
    patterns=[
        Pattern("PHONE_US_PAREN",  r"\(\d{3}\)\s*\d{3}[-.\s]\d{4}",  0.9),
        Pattern("PHONE_US_DASH",   r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b", 0.85),
        Pattern("PHONE_US_PLAIN",  r"\b\d{10}\b",                      0.6),
    ],
)

# US Zip codes (keep separate so they can be toggled)
zip_recognizer = PatternRecognizer(
    supported_entity="ZIP_CODE",
    patterns=[Pattern("ZIP", r"\b\d{5}(?:-\d{4})?\b", 0.6)],
)

# Medical Record / Visit dates  (e.g. December 2, 2024 / 12/02/2024)
date_recognizer = PatternRecognizer(
    supported_entity="DATE_TIME",
    patterns=[
        Pattern("DATE_LONG",  r"\b(?:January|February|March|April|May|June|July|August|"
                              r"September|October|November|December)\s+\d{1,2},?\s+\d{4}\b", 0.9),
        Pattern("DATE_SHORT", r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", 0.8),
        Pattern("DATE_ISO_DOTTED", r"\b\d{4}[./-]\d{1,2}[./-]\d{1,2}\b", 0.9),
        Pattern("MONTH_DAY",  r"\b(?:January|February|March|April|May|June|July|August|"
                              r"September|October|November|December)\s+\d{1,2}\b", 0.75),
    ],
)

# Street addresses (simple heuristic)
address_recognizer = PatternRecognizer(
    supported_entity="ADDRESS",
    patterns=[
        Pattern("STREET_ADDR",
                r"\b\d+\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+"
                r"(?:Street|St|Avenue|Ave|Drive|Dr|Road|Rd|Lane|Ln|"
                r"Boulevard|Blvd|Court|Ct|Place|Pl|Way|Circle|Cir)\b",
                0.85),
    ],
)

# HIPAA age safe-harbor: redact ages 90 and above
age_hipaa_recognizer = PatternRecognizer(
    supported_entity="AGE_HIPAA",
    patterns=[
        Pattern("AGE_90_PLUS_YEAR_OLD", r"\b(?:9\d|[1-9]\d{2,})\s*[-\s]?year(?:s)?[-\s]?old\b", 0.95),
        Pattern("AGE_90_PLUS_YO", r"\b(?:9\d|[1-9]\d{2,})\s*(?:y/o|yo)\b", 0.9),
        Pattern("AGE_90_PLUS_PREFIX", r"\b(?:age|aged)\s*[:\-]?\s*(?:9\d|[1-9]\d{2,})\b", 0.9),
    ],
)

# Register all custom recognisers
if analyzer is not None:
    for rec in [patient_id_recognizer, custom_id_recognizer, phone_recognizer,
            zip_recognizer, date_recognizer, address_recognizer, age_hipaa_recognizer]:
        analyzer.registry.add_recognizer(rec)

# ── Entity → label mapping ────────────────────────────────────────────────────
ENTITY_MAP = {
    "PERSON":       ("Name",       "Name_Anonymized"),
    "PATIENT_ID":   ("Patient ID", "ID_Anonymized"),
    "CUSTOM_ID":    ("Patient ID", "ID_Anonymized"),
    "EMAIL_ADDRESS":("Email",      "Email_Anonymized"),
    "PHONE_NUMBER": ("Phone",      "Phone_Anonymized"),
    "ADDRESS":      ("Address",    "Address_Anonymized"),
    "LOCATION":     ("Address",    "Address_Anonymized"),
    "DATE_TIME":    ("Date",       "Date_Anonymized"),
    "AGE_HIPAA":    ("Age",        "Age_90Plus_Anonymized"),
    "ZIP_CODE":     ("Address",    "Zip_Anonymized"),
    "URL":          ("Email",      "URL_Anonymized"),
    "NRP":          ("Name",       "Name_Anonymized"),  # Nationality / Religion / Political
}

# Field-name → presidio entity types
FIELD_ENTITIES = {
    "Name":       ["PERSON", "NRP"],
    "Patient ID": ["PATIENT_ID", "CUSTOM_ID"],
    "Email":      ["EMAIL_ADDRESS", "URL"],
    "Phone":      ["PHONE_NUMBER"],
    "Address":    ["ADDRESS", "LOCATION", "ZIP_CODE"],
    "Date":       ["DATE_TIME"],
    "Age":        ["AGE_HIPAA"],
}


def _regex_pass(text: str, active_fields: list[str]) -> dict:
    """
    Supplement Presidio with a raw-regex pass for patterns it can miss
    in short clinical snippets.
    Returns {start: (end, label, replacement)} for injection.
    """
    spans = {}

    if "Patient ID" in active_fields:
        for _, pattern, _ in [*PATIENT_ID_PATTERNS, *CUSTOM_ID_PATTERNS]:
            for m in re.finditer(pattern, text):
                prev = spans.get(m.start())
                if prev is None or m.end() > prev[0]:
                    spans[m.start()] = (m.end(), "Patient ID", "[ID_Anonymized]")

    if "Name" in active_fields:
        # Catch lead-in patterns like: "Emily, Patient ID P567890"
        for m in re.finditer(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s*,\s*(?=Patient\s*ID|MRN|Medical\s*Record\s*Number)", text):
            spans[m.start(1)] = (m.end(1), "Name", "[Name_Anonymized]")

    if "Phone" in active_fields:
        for m in re.finditer(r"\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}", text):
            spans[m.start()] = (m.end(), "Phone", "[Phone_Anonymized]")

    if "Email" in active_fields:
        for m in re.finditer(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", text):
            spans[m.start()] = (m.end(), "Email", "[Email_Anonymized]")

    if "Date" in active_fields:
        months = ("January|February|March|April|May|June|July|August|"
                  "September|October|November|December")
        for m in re.finditer(
                rf"\b({months})\s+(\d{{1,2}}),?\s+(\d{{4}})\b", text):
            month_rep = f"[Month_Anonymized] [Day_Anonymized]"
            spans[m.start()] = (m.end(), "Date",
                                f"{month_rep}, {m.group(3)}")  # keep year readable
        for m in re.finditer(r"\b\d{4}[./-]\d{1,2}[./-]\d{1,2}\b", text):
            spans[m.start()] = (m.end(), "Date", "[Date_Anonymized]")

    return spans


def _deidentify_text(text: str, active_fields: list[str]) -> dict:
    """
    Run the existing de-identification pipeline for a single text input.
    """
    # 1. Build entity list from active fields
    entities_to_detect = []
    for f in active_fields:
        entities_to_detect.extend(FIELD_ENTITIES.get(f, []))
    entities_to_detect = list(set(entities_to_detect))

    # 2. Presidio analysis
    if analyzer is not None:
        results = analyzer.analyze(
            text=text,
            language="en",
            entities=entities_to_detect,
            score_threshold=0.5,
        )
    else:
        results = []

    # Prevent age expressions like "Age 98" from being labeled as DATE_TIME.
    filtered_results = []
    for r in results:
        if r.entity_type == "DATE_TIME":
            candidate = text[r.start:r.end]
            before = text[max(0, r.start - 12):r.start].lower()
            after = text[r.end:r.end + 12].lower()
            candidate_clean = candidate.strip().lower()

            # ZIP-like numeric tokens should not be interpreted as dates.
            if re.fullmatch(r"\d{5}(?:-\d{4})?", candidate_clean):
                continue

            # If the same span is already identified as ZIP_CODE, prefer ZIP over DATE.
            if any(
                other.entity_type == "ZIP_CODE" and other.start == r.start and other.end == r.end
                for other in results
            ):
                continue

            # If the DATE candidate itself contains age tokens, treat it as age context.
            if re.search(r"\bage(?:d)?\b", candidate_clean):
                continue

            # Drop DATE hits on explicit age chunks like "Age 98".
            if re.fullmatch(r"age(?:d)?\s*[:=]?\s*\d{1,3}", candidate_clean):
                continue

            # Drop DATE hits where only the number was detected after an age prefix.
            if re.fullmatch(r"(?i)age(?:d)?\s*[:=]?\s*\d{1,3}", candidate.strip()):
                continue
            if re.fullmatch(r"\d{1,3}", candidate.strip()) and re.search(r"\bage(?:d)?\s*[:=]?\s*$", before):
                continue

            # Drop DATE hits where only "age" / "aged" token was detected and a number follows.
            if re.fullmatch(r"age(?:d)?[:=]?", candidate_clean) and re.match(r"^\s*[:=]?\s*\d{1,3}\b", after):
                continue

            # Drop DATE hits on age-like expressions such as "62-year-old" where only the number is tagged.
            if re.fullmatch(r"\d{1,3}", candidate_clean) and re.match(r"^\s*[-\s]?year(?:s)?[-\s]?old\b", after):
                continue

            # Drop DATE hits that directly include "year-old" style age text.
            if re.search(r"\byear(?:s)?[-\s]?old\b", candidate_clean):
                continue
        filtered_results.append(r)
    results = filtered_results

    # 3. Build operator map so each entity type gets a clear placeholder
    operators = {}
    if OperatorConfig is not None:
        for entity_type in entities_to_detect:
            _, label = ENTITY_MAP.get(entity_type, (None, entity_type.replace("_", "_") + "_Anonymized"))
            operators[entity_type] = OperatorConfig("replace", {"new_value": f"[{label}]"})

    # 4. Anonymize via Presidio
    if anonymizer is not None and results:
        anonymized = anonymizer.anonymize(
            text=text,
            analyzer_results=results,
            operators=operators,
        )
        base_anonymized_text = anonymized.text
    else:
        base_anonymized_text = text

    # 5. Regex supplementary pass on the original text
    regex_spans = _regex_pass(text, active_fields)

    # Build a merged replacement view from both Presidio and regex spans.
    replacement_spans = []
    for r in results:
        _, label = ENTITY_MAP.get(r.entity_type, (None, r.entity_type + "_Anonymized"))
        replacement_spans.append({
            "start": r.start,
            "end": r.end,
            "replacement": f"[{label}]",
        })

    for start, (end, _, replacement) in regex_spans.items():
        replacement_spans.append({
            "start": start,
            "end": end,
            "replacement": replacement,
        })

    replacement_spans.sort(key=lambda s: (s["start"], -(s["end"] - s["start"])))
    merged = []
    for s in replacement_spans:
        if not merged:
            merged.append(s)
            continue
        last = merged[-1]
        if s["start"] < last["end"]:
            curr_len = s["end"] - s["start"]
            last_len = last["end"] - last["start"]
            if curr_len > last_len:
                merged[-1] = s
        else:
            merged.append(s)

    rebuilt = []
    cursor = 0
    for s in merged:
        if s["start"] < cursor:
            continue
        rebuilt.append(text[cursor:s["start"]])
        rebuilt.append(s["replacement"])
        cursor = s["end"]
    rebuilt.append(text[cursor:])
    anonymized_text = "".join(rebuilt) if merged else base_anonymized_text

    # 6. Build highlight annotations
    highlights = []
    for r in results:
        field, _ = ENTITY_MAP.get(r.entity_type, ("Unknown", ""))
        highlights.append({
            "start": r.start,
            "end": r.end,
            "type": field,
            "score": round(r.score, 3),
            "original": text[r.start:r.end],
        })

    presidio_ranges = {(h["start"], h["end"]) for h in highlights}
    for start, (end, field, _) in regex_spans.items():
        if (start, end) not in presidio_ranges:
            highlights.append({
                "start": start,
                "end": end,
                "type": field,
                "score": 0.9,
                "original": text[start:end],
                "source": "regex",
            })

    return {
        "anonymized_text": anonymized_text,
        "highlights": highlights,
        "entity_counts": _count_entities(highlights),
    }


@app.route("/deidentify", methods=["POST"])
def deidentify():
    payload      = request.json or {}
    text         = payload.get("text", "").strip()
    selected     = payload.get("fields", [])          # [] = anonymize all
    active_fields = selected if selected else list(FIELD_ENTITIES.keys())

    if not text:
        return jsonify({"error": "No text provided"}), 400

    t0 = time.time()
    result = _deidentify_text(text, active_fields)

    elapsed = round(time.time() - t0, 3)

    return jsonify({
        "anonymized_text": result["anonymized_text"],
        "highlights": result["highlights"],
        "elapsed_ms":      round(elapsed * 1000),
        "entity_counts": result["entity_counts"],
        "fallback_mode": NLP_FALLBACK_ACTIVE,
    })


@app.route("/deidentify-file", methods=["POST"])
def deidentify_file():
    uploaded_file = request.files.get("file")
    selected = request.form.getlist("fields")
    active_fields = selected if selected else list(FIELD_ENTITIES.keys())

    if uploaded_file is None or not uploaded_file.filename:
        return jsonify({"error": "No file uploaded"}), 400

    filename = uploaded_file.filename
    lower_name = filename.lower()

    if lower_name.endswith(".csv"):
        input_kind = "csv"
    elif lower_name.endswith(".xlsx") or lower_name.endswith(".xls"):
        input_kind = "excel"
    else:
        return jsonify({"error": "Unsupported file type. Upload CSV, XLSX, or XLS."}), 400

    try:
        if input_kind == "csv":
            df = pd.read_csv(uploaded_file, dtype=str, keep_default_na=False)
        else:
            df = pd.read_excel(uploaded_file, dtype=str, keep_default_na=False)
    except Exception as exc:
        return jsonify({"error": f"Failed to read file: {exc}"}), 400

    t0 = time.time()
    total_counts = {}

    for col in df.columns:
        for row_index, value in df[col].items():
            if not isinstance(value, str):
                continue
            raw_value = value.strip()
            if not raw_value:
                continue

            result = _deidentify_text(raw_value, active_fields)
            df.at[row_index, col] = result["anonymized_text"]

            for key, count in result["entity_counts"].items():
                total_counts[key] = total_counts.get(key, 0) + count

    elapsed_ms = round((time.time() - t0) * 1000)
    output_stem = filename.rsplit(".", 1)[0]

    if input_kind == "csv":
        csv_buffer = io.StringIO()
        df.to_csv(csv_buffer, index=False)
        file_buffer = io.BytesIO(csv_buffer.getvalue().encode("utf-8-sig"))
        output_name = f"{output_stem}_deidentified.csv"
        response = send_file(
            file_buffer,
            mimetype="text/csv",
            as_attachment=True,
            download_name=output_name,
        )
    else:
        file_buffer = io.BytesIO()
        with pd.ExcelWriter(file_buffer, engine="openpyxl") as writer:
            df.to_excel(writer, index=False)
        file_buffer.seek(0)
        output_name = f"{output_stem}_deidentified.xlsx"
        response = send_file(
            file_buffer,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=output_name,
        )

    response.headers["X-Elapsed-Ms"] = str(elapsed_ms)
    response.headers["X-Entity-Total"] = str(sum(total_counts.values()))
    return response


def _count_entities(highlights):
    counts = {}
    for h in highlights:
        counts[h["type"]] = counts.get(h["type"], 0) + 1
    return counts


if __name__ == "__main__":
    app.run(debug=True, port=5050)
