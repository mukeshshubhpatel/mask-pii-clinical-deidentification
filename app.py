"""
Medical Data De-Identification Tool
Requires: presidio-analyzer, presidio-anonymizer, spacy, flask
Install:
    pip install presidio-analyzer presidio-anonymizer spacy flask flask-cors
    python -m spacy download en_core_web_lg
"""

import os
import re
import time
import json
import io
from flask import Flask, request, jsonify, send_file, send_from_directory
from flask_cors import CORS
import pandas as pd

import hipaa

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


def _pick_spacy_model() -> str:
    """
    MASKPII_SPACY_MODEL wins if set. Otherwise use the most accurate model that is installed and
    fits: en_core_web_lg needs ~810 MB of RAM, too much for Render's free plan (512 MB), so on
    Render (which sets RENDER=true) the default is en_core_web_md (~420 MB).
    """
    if os.environ.get("MASKPII_SPACY_MODEL"):
        return os.environ["MASKPII_SPACY_MODEL"]
    order = ["en_core_web_md", "en_core_web_sm"] if os.environ.get("RENDER") else \
            ["en_core_web_lg", "en_core_web_md", "en_core_web_sm"]
    try:
        import spacy.util
        for name in order:
            if spacy.util.is_package(name):
                return name
    except Exception:
        pass
    return order[0]


SPACY_MODEL = _pick_spacy_model()
HERE = os.path.dirname(os.path.abspath(__file__))
# Uploads are capped so a large spreadsheet cannot exhaust a small server (Render free: 512 MB).
app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MASKPII_MAX_UPLOAD_MB", "5")) * 1024 * 1024


@app.errorhandler(413)
def too_large(_err):
    limit = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
    return jsonify({"error": f"File too large: the limit is {limit} MB. Split the file and try again."}), 413
# Only the local UI may call this API: opened as a file (Origin "null") or served on localhost.
CORS(app, origins=["null", r"http://localhost(:\d+)?", r"http://127\.0\.0\.1(:\d+)?"],
     expose_headers=["Content-Disposition", "X-Elapsed-Ms", "X-Entity-Total", "X-Fallback-Mode"])

# ── NLP engine (spaCy large model for best accuracy) ─────────────────────────
NLP_FALLBACK_ACTIVE = not PRESIDIO_AVAILABLE
if PRESIDIO_AVAILABLE:
    try:
        provider = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy",
            # en_core_web_lg is the most accurate; set MASKPII_SPACY_MODEL=en_core_web_sm on small
            # servers (the large model needs about 1 GB of RAM).
            "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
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

# ── Identifiers introduced by a label ("MRN: 123", "Account No. 99", "VIN 1HG…") ──
# Only the value is masked; the label stays so the note remains readable.
# Rules that keep these precise:
#   * the label must be a whole word (so "FINDINGS" never matches the FIN label);
#   * the value must contain a digit (so "Account Number pending" is left alone);
#   * label and value must be on the same line.
_NUM_SUFFIX = r"(?:[ \t]+(?:ID|No\.?|Number|Num|#))?"
ID_LABEL_WORDS = [  # matched case-insensitively
    r"Medical[ \t]+Record(?:[ \t]+(?:Number|No\.?|#))?", r"Patient[ \t]+(?:ID|Identifier|No\.?|Number)",
    r"Chart" + _NUM_SUFFIX, r"Hospital[ \t]+(?:Number|No\.?|ID)", r"Account" + _NUM_SUFFIX,
    r"Acct\.?" + _NUM_SUFFIX, r"Encounter" + _NUM_SUFFIX, r"(?:Visit|Admission|Episode|Order|Specimen|"
    r"Lab|Case|Record|Group|Insurance|Device|Certificate)[ \t]+(?:ID|Number|No\.?|#)",
    r"Accession" + _NUM_SUFFIX, r"Claim" + _NUM_SUFFIX, r"Policy" + _NUM_SUFFIX, r"Member" + _NUM_SUFFIX,
    r"Subscriber" + _NUM_SUFFIX, r"Health[ \t]+Plan" + _NUM_SUFFIX, r"Beneficiary" + _NUM_SUFFIX,
    r"Medicaid" + _NUM_SUFFIX, r"Medicare(?:[ \t]+(?:ID|No\.?|Number|#|MBI))?", r"NHS[ \t]+(?:Number|No\.?)",
    r"Driver'?s?[ \t]+Licen[cs]e" + _NUM_SUFFIX, r"Licen[cs]e[ \t]+(?:Number|No\.?|#)",
    r"License[ \t]+Plate" + _NUM_SUFFIX, r"Passport" + _NUM_SUFFIX, r"Serial" + _NUM_SUFFIX,
]
ID_LABEL_ACRONYMS = [  # matched as written (upper case), so ordinary words never trigger them
    "MRN", "mrn", "EMPI", "MPI", "PID", "FIN", "CSN", "MBI", "HICN", "NHI", "UHID", "HIN", "PHN",
    "DEA", "NPI", "VIN", r"ID(?=[ \t]*[:#])",
]
SSN_LABELS = r"(?:SSN|(?i:Social[ \t]+Security)(?:[ \t]+(?i:Number|No\.?|#))?)"

_ID_VALUE = (r"(\d{3}[ ]\d{2,3}[ ]\d{4}\b"                      # spaced numbers: 943 476 5919
             r"|(?=[A-Za-z0-9\-/]*\d)[A-Za-z0-9][A-Za-z0-9\-/]{2,24}(?<![\-/]))")
LABELLED_ID_REGEX = re.compile(
    r"(?<![A-Za-z])(?:(?i:" + "|".join(ID_LABEL_WORDS) + r")|(?:" + "|".join(ID_LABEL_ACRONYMS) + r")"
    + _NUM_SUFFIX + r")(?![A-Za-z])[ \t]*[:#=\-]?[ \t]*" + _ID_VALUE
)
LABELLED_SSN_REGEX = re.compile(
    r"(?<![A-Za-z])" + SSN_LABELS + r"(?![A-Za-z])[ \t]*[:#=\-]?[ \t]*(\d{3}[- ]?\d{2}[- ]?\d{4})\b"
)

# ── Identifiers recognisable by their shape alone ────────────────────────────
SSN_REGEX = r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"
BARE_ID_PATTERNS = [
    r"\b[A-Z]{1,4}\d{4,12}\b",                                  # P789012, AB123456
    r"\b(?:ID|MR)\d{6}\*{5,}",                                  # masked-source style IDs
    r"\b\d{5}\*{5,}",
    r"\b[A-Z]{2}\d{6}[A-Z]{2}\b",
    r"\b\d{2}[A-Z]{2}\d{3}[A-Z]{2}\b",
    r"\b\d[A-Z][A-Z0-9]\d-?[A-Z][A-Z0-9]\d-?[A-Z]{2}\d{2}\b",   # Medicare MBI: 1EG4-TE5-MK73
    r"\b(?=[A-HJ-NPR-Z0-9]*\d)(?=[A-HJ-NPR-Z0-9]*[A-Z])[A-HJ-NPR-Z0-9]{17}\b",  # vehicle VIN
]
IP_REGEX = r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"

US_STATES = ("AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|"
             "NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY")

# HIPAA safe harbor: ages 90 and above
AGE_90_PATTERNS = [
    ("AGE_90_PLUS_YEAR_OLD", r"\b(?:9\d|[1-9]\d{2,})\s*[-\s]?year(?:s)?[-\s]?old\b", 0.95),
    ("AGE_90_PLUS_YO", r"\b(?:9\d|[1-9]\d{2,})\s*(?:y/o|yo)\b", 0.9),
    ("AGE_90_PLUS_PREFIX", r"(?i)\b(?:age|aged)\s*[:\-]?\s*(?:9\d|[1-9]\d{2,})\b", 0.9),
]

STREET_ADDRESS_REGEX = (r"\b\d{1,6}[ \t]+(?:(?:[NSEW]|NE|NW|SE|SW|North|South|East|West)\.?[ \t]+)?"
                        r"(?:[A-Z][a-z]+|\d+(?:st|nd|rd|th))(?:[ \t]+[A-Z][a-z]+)*[ \t]+"
                        r"(?:Street|St|Avenue|Ave|Drive|Dr|Road|Rd|Lane|Ln|Boulevard|Blvd|Court|Ct|"
                        r"Place|Pl|Way|Circle|Cir|Terrace|Ter|Parkway|Pkwy|Highway|Hwy|Pike|Square|Sq)\b\.?"
                        r"(?:,?[ \t]+(?:Apt|Apartment|Unit|Suite|Ste|#)\.?[ \t]*[A-Z0-9-]+\b)?")
PO_BOX_REGEX = r"(?i)\bP\.?[ \t]*O\.?[ \t]*Box[ \t]+\d+\b"
# City before a state abbreviation: "Reading, PA 19601" / "Denver, CO"
# "MD" counts as Maryland only when a ZIP follows; otherwise it is the credential ("Jennifer Wu, MD").
CITY_STATE_REGEX = (r"\b([A-Z][a-z]+(?:[ \t]+[A-Z][a-z]+){0,2}),[ \t]+(?:"
                    + US_STATES.replace("MD|", "") + r"|MD(?=[ \t]+\d{5}))\b")
# ZIP only with context, so lab values and CPT codes (99213) are never taken for ZIPs
ZIP_REGEX = (r"(?:\b(?:" + US_STATES + r")[ \t]+|(?i:\bzip(?:[ \t]*code)?|\bpostal[ \t]*code)[ \t]*[:#]?[ \t]*)"
             r"(\d{5}(?:-\d{4})?)\b")

# ── Clinical vocabulary that NLP models mistake for names ────────────────────
# A lone word from this list is dropped as a name unless a title (Dr., Mrs., Nurse…) precedes it.
# Eponyms that are also common surnames (Wells, Clark, Graves…) are deliberately left out:
# they are only spared when a clinical noun follows ("Graves disease"), see CLINICAL_NOUNS.
EPONYM_WORDS = {
    "foley", "cushing", "parkinson", "alzheimer", "crohn", "hodgkin", "hashimoto", "huntington",
    "raynaud", "sjogren", "sjögren", "tourette", "guillain", "barre", "barré", "wernicke", "korsakoff",
    "babinski", "kaposi", "swan-ganz", "apgar", "wilms", "meniere", "ménière", "kawasaki", "marfan",
    "hirschsprung", "duchenne", "kussmaul", "korotkoff", "heimlich", "trendelenburg", "valsalva",
    "doppler", "holter", "coombs", "gleason", "breslow", "child-pugh",
}
TITLE_BEFORE_RE = re.compile(r"(?i)\b(?:dr|mr|mrs|ms|miss|prof|nurse|rn|np)\.?[ \t]*$")
CLINICAL_NOUNS = {
    "disease", "syndrome", "catheter", "sign", "test", "maneuver", "manoeuvre", "palsy", "lymphoma",
    "sarcoma", "tumor", "tumour", "criteria", "score", "scale", "procedure", "operation", "tube",
    "fracture", "ulcer", "reflex", "disorder", "phenomenon", "triad", "classification", "stage",
    "method", "technique", "block", "position", "needle", "forceps", "incision", "repair",
    "anastomosis", "breathing", "respiration", "monitor", "ultrasound", "grade", "virus", "nodes",
}
_MONTH_RE = r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?(?![a-z])"


def _looks_like_date(s: str) -> bool:
    """True for real calendar dates; False for vitals, durations, times and ranges."""
    s = s.lower()
    if re.search(_MONTH_RE, s) and re.search(r"\d", s):
        return True
    if re.search(r"\b\d{1,4}[/.-]\d{1,2}[/.-]\d{2,4}\b", s):
        return True
    return bool(re.search(r"\b(?:19|20)\d{2}\b", s))

# US Phone numbers
phone_recognizer = PatternRecognizer(
    supported_entity="PHONE_NUMBER",
    patterns=[
        Pattern("PHONE_US_PAREN",  r"\(\d{3}\)\s*\d{3}[-.\s]\d{4}",  0.9),
        Pattern("PHONE_US_DASH",   r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b", 0.85),
        Pattern("PHONE_US_PLAIN",  r"\b\d{10}\b",                      0.6),
    ],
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
        Pattern("STREET_ADDR", STREET_ADDRESS_REGEX, 0.85),
    ],
)

# HIPAA age safe-harbor: redact ages 90 and above
age_hipaa_recognizer = PatternRecognizer(
    supported_entity="AGE_HIPAA",
    patterns=[Pattern(name, regex, score) for name, regex, score in AGE_90_PATTERNS],
)

# Register custom recognisers. IDs, SSNs and ZIPs are handled only by _regex_pass, which can
# mask just the value (not its label) and uses context to avoid false positives.
if analyzer is not None:
    # Street addresses are left to _regex_pass too: Presidio compiles patterns case-insensitively,
    # which turns "2025 by Dr." into a street address.
    for rec in [phone_recognizer, date_recognizer, age_hipaa_recognizer]:
        analyzer.registry.add_recognizer(rec)

# ── Entity → label mapping ────────────────────────────────────────────────────
ENTITY_MAP = {
    "PERSON":       ("Name",       "Name_Anonymized"),
    "PATIENT_ID":   ("Patient ID", "ID_Anonymized"),
    "CUSTOM_ID":    ("Patient ID", "ID_Anonymized"),
    "SSN":          ("Patient ID", "SSN_Anonymized"),
    "US_SSN":       ("Patient ID", "SSN_Anonymized"),
    "IP_ADDRESS":   ("Patient ID", "IP_Anonymized"),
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
    "Patient ID": ["US_SSN", "IP_ADDRESS"],   # labelled/shaped IDs come from _regex_pass
    "Email":      ["EMAIL_ADDRESS", "URL"],
    "Phone":      ["PHONE_NUMBER"],
    "Address":    ["ADDRESS", "LOCATION"],
    "Date":       ["DATE_TIME"],
    "Age":        ["AGE_HIPAA"],
}


def _regex_pass(text: str, active_fields: list[str]) -> list:
    """
    Rule-based detection that supplements Presidio (and is the safety net in regex-only mode).
    Returns a list of (start, end, field, replacement, priority); lower priority wins ties.
    """
    spans = []

    def add(start, end, field, replacement, priority=1):
        spans.append((start, end, field, replacement, priority))

    if "Patient ID" in active_fields:
        for m in LABELLED_SSN_REGEX.finditer(text):
            add(m.start(1), m.end(1), "Patient ID", "[SSN_Anonymized]", 0)
        for m in re.finditer(SSN_REGEX, text):
            add(m.start(), m.end(), "Patient ID", "[SSN_Anonymized]", 0)
        for m in LABELLED_ID_REGEX.finditer(text):
            add(m.start(1), m.end(1), "Patient ID", "[ID_Anonymized]", 0)
        for pattern in BARE_ID_PATTERNS:
            for m in re.finditer(pattern, text):
                add(m.start(), m.end(), "Patient ID", "[ID_Anonymized]", 0)
        for m in re.finditer(IP_REGEX, text):
            add(m.start(), m.end(), "Patient ID", "[IP_Anonymized]", 0)

    if "Name" in active_fields:
        # Catch lead-in patterns like: "Emily, Patient ID P567890"
        for m in re.finditer(r"\b([A-Z][a-z]+(?:[ \t]+[A-Z][a-z]+)?)[ \t]*,[ \t]*(?=Patient[ \t]*ID|MRN|Medical[ \t]*Record)", text):
            add(m.start(1), m.end(1), "Name", "[Name_Anonymized]")
        # Everything after a title is a name: "Dr. Hope Martinez" (NLP may only find "Martinez").
        for m in re.finditer(r"\b(?:Dr|Mr|Mrs|Ms|Miss|Prof|Nurse)\.?[ \t]+"
                             r"([A-Z][A-Za-z'’\-]+(?: [A-Z][A-Za-z'’\-]+){0,2})", text):  # single spaces only:
            # a wide gap means the next column ("Dr. Alan Whitfield    Date of service")
            add(m.start(1), m.end(1), "Name", "[Name_Anonymized]")

    if "Age" in active_fields:
        for _, pattern, _ in AGE_90_PATTERNS:
            for m in re.finditer(pattern, text):
                add(m.start(), m.end(), "Age", "[Age_90Plus_Anonymized]")

    if "Address" in active_fields:
        for m in re.finditer(STREET_ADDRESS_REGEX, text):
            add(m.start(), m.end(), "Address", "[Address_Anonymized]")
        for m in re.finditer(PO_BOX_REGEX, text):
            add(m.start(), m.end(), "Address", "[Address_Anonymized]")
        for m in re.finditer(CITY_STATE_REGEX, text):
            add(m.start(1), m.end(1), "Address", "[Address_Anonymized]")
        for m in re.finditer(ZIP_REGEX, text):
            add(m.start(1), m.end(1), "Address", "[Zip_Anonymized]")
        # UK postcode: NW1 6XE, SW1A 1AA
        for m in re.finditer(r"\b[A-Z]{1,2}\d[A-Z\d]?[ \t]+\d[A-Z]{2}\b", text):
            add(m.start(), m.end(), "Address", "[Zip_Anonymized]")

    if "Phone" in active_fields:
        for m in re.finditer(r"(?:\+?1[ \t.\-]?)?\(?\b\d{3}\)?[ \t.\-]\d{3}[ \t.\-]\d{4}\b", text):
            add(m.start(), m.end(), "Phone", "[Phone_Anonymized]")
        # International: +44 20 7946 0958, +91-98765-43210
        for m in re.finditer(r"\+\d{1,3}(?:[ \t.\-]?\(?\d{1,5}\)?){2,5}\b", text):
            if len(re.sub(r"\D", "", m.group())) >= 9:
                add(m.start(), m.end(), "Phone", "[Phone_Anonymized]")
        # 10-digit number with no separators, only when introduced as a phone/fax.
        for m in re.finditer(r"(?i)\b(?:phone|tel|cell|mobile|fax|ph|pager)\.?[ \t]*(?:no\.?|number|#)?[ \t]*[:#]?[ \t]*(\d{10})\b", text):
            add(m.start(1), m.end(1), "Phone", "[Phone_Anonymized]")

    if "Email" in active_fields:
        for m in re.finditer(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]*[a-zA-Z0-9]", text):
            add(m.start(), m.end(), "Email", "[Email_Anonymized]")
        for m in re.finditer(r"(?i)\b(?:https?://|www\.)[^\s<>\"')]+", text):
            add(m.start(), m.end(), "Email", "[URL_Anonymized]")

    if "Date" in active_fields:
        months = ("January|February|March|April|May|June|July|August|"
                  "September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec")
        for m in re.finditer(rf"\b(?:{months})\.?[ \t]+\d{{1,2}}(?:st|nd|rd|th)?,?[ \t]+(\d{{4}})\b", text):
            add(m.start(), m.end(), "Date", f"[Month_Anonymized] [Day_Anonymized], {m.group(1)}")  # keep year
        for m in re.finditer(rf"\b\d{{1,2}}(?:st|nd|rd|th)?[ \t\-]+(?:of[ \t]+)?(?:{months})\.?[ \t\-,]+(\d{{4}})\b", text):
            add(m.start(), m.end(), "Date", f"[Day_Anonymized] [Month_Anonymized] {m.group(1)}")
        for m in re.finditer(r"\b\d{4}[./-]\d{1,2}[./-]\d{1,2}\b", text):
            add(m.start(), m.end(), "Date", "[Date_Anonymized]")
        for m in re.finditer(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", text):
            add(m.start(), m.end(), "Date", "[Date_Anonymized]")

    return spans


def _clean_result(text: str, r):
    """Fix or reject a Presidio/spaCy detection. Returns the result, or None to drop it."""
    seg = text[r.start:r.end]
    # Trim surrounding whitespace so masking never swallows the spaces between words.
    lead = len(seg) - len(seg.lstrip())
    r.start += lead
    r.end = r.start + len(seg.strip())
    seg = text[r.start:r.end]
    if not seg:
        return None
    # Detections never cross a line break (otherwise table rows and headers get glued together).
    if "\n" in seg:
        first = seg.split("\n")[0].rstrip()
        if not first.strip():
            return None
        r.end = r.start + len(first)
        seg = first

    if r.entity_type == "DATE_TIME":
        # Vitals (HR 88), durations (3 weeks), times (0700) and ranges (70-99) are not dates.
        if not _looks_like_date(seg):
            return None
        if re.search(r"(?i)\baged?\b|years?[-\s]?old", seg):
            return None

    elif r.entity_type == "PERSON":
        # Eponyms: "Foley catheter", "Cushing syndrome", "Foley d/c'd".
        after = re.match(r"(?:'s|’s)?[ \t]+([A-Za-z]+)", text[r.end:])
        if after and after.group(1).lower() in CLINICAL_NOUNS:
            return None
        # Units glued to the next word ("ng/mL.\nEmail") are not names.
        if re.search(r"(?i)(?:^|[\s/])(?:ml|mg|dl|kg|mcg|meq|mmhg|mmol|iu|units?)\b", seg):
            return None
        # Ignore numbers and plurals: "Apgars 8" -> ["apgar"].
        words = [re.sub(r"s$", "", w) if re.sub(r"s$", "", w) in EPONYM_WORDS else w
                 for w in re.sub(r"(?:'s|’s)\b", "", seg).lower().split() if not w.isdigit()]
        if words and all(w in EPONYM_WORDS for w in words) \
                and not TITLE_BEFORE_RE.search(text[max(0, r.start - 12):r.start]):
            return None

    elif r.entity_type == "LOCATION":
        # Two-letter tokens are state codes (allowed under HIPAA Safe Harbor) or credentials (MD, RN).
        if re.fullmatch(r"[A-Z]{2}", seg.strip()):
            return None

    return r


def _deidentify_text(text: str, active_fields: list[str], hipaa_mode: bool = False) -> dict:
    """
    Run the existing de-identification pipeline for a single text input.
    hipaa_mode: detect only HIPAA Safe Harbor identifiers. Nationality/religion/political
    groups (Presidio "NRP") are not among them and stay clinically useful, so they are kept.
    """
    # 1. Build entity list from active fields
    entities_to_detect = []
    for f in active_fields:
        entities_to_detect.extend(FIELD_ENTITIES.get(f, []))
    entities_to_detect = list(set(entities_to_detect))
    if hipaa_mode:
        entities_to_detect = [e for e in entities_to_detect if e != "NRP"]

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

    results = [r for r in (_clean_result(text, r) for r in results) if r is not None]

    # 3. Rule-based pass on the original text
    regex_spans = _regex_pass(text, active_fields)

    # 4. Merge Presidio and regex detections. Regex wins ties (priority 0/1 vs 2),
    #    because its rules are specific to clinical identifiers.
    candidates = []
    for r in results:
        field, label = ENTITY_MAP.get(r.entity_type, ("Unknown", r.entity_type + "_Anonymized"))
        candidates.append({"start": r.start, "end": r.end, "replacement": f"[{label}]",
                           "type": field, "score": round(r.score, 3), "source": "presidio", "priority": 2})
    for start, end, field, replacement, priority in regex_spans:
        candidates.append({"start": start, "end": end, "replacement": replacement,
                           "type": field, "score": 0.9, "source": "regex", "priority": priority})

    candidates.sort(key=lambda s: (s["start"], -(s["end"] - s["start"]), s["priority"]))
    merged = []
    for s in candidates:
        if merged and s["start"] < merged[-1]["end"]:
            last = merged[-1]
            # Overlapping detections: mask their union so no part of either is left visible,
            # labelled by the longer of the two.
            if s["end"] > last["end"]:
                winner = s if (s["end"] - s["start"]) > (last["end"] - last["start"]) else last
                merged[-1] = {**winner, "start": last["start"], "end": s["end"]}
            continue
        merged.append(dict(s))

    rebuilt = []
    cursor = 0
    for s in merged:
        rebuilt.append(text[cursor:s["start"]])
        rebuilt.append(s["replacement"])
        cursor = s["end"]
    rebuilt.append(text[cursor:])
    anonymized_text = "".join(rebuilt)

    # 5. Highlight annotations from the merged spans, so each masked piece of text
    #    is counted once and labelled exactly as in the output.
    highlights = []
    for s in merged:
        s.pop("priority", None)
        highlights.append({**s, "original": text[s["start"]:s["end"]]})

    return {
        "anonymized_text": anonymized_text,
        "highlights": highlights,
        "entity_counts": _count_entities(highlights),
    }


@app.route("/")
def home():
    """Serve the UI from the API itself (used on Render; locally it also works at http://127.0.0.1:5050/)."""
    return send_from_directory(HERE, "index.html")


@app.route("/health")
def health():
    return jsonify({"status": "ok", "spacy_model": SPACY_MODEL, "fallback_mode": NLP_FALLBACK_ACTIVE})


@app.route("/deidentify", methods=["POST"])
def deidentify():
    payload      = request.json or {}
    # Do not strip: highlight offsets must match the text exactly as the client sent it.
    text         = payload.get("text", "")
    selected     = payload.get("fields", [])          # [] = anonymize all
    active_fields = selected if selected else list(FIELD_ENTITIES.keys())

    if not isinstance(text, str) or not text.strip():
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


def _hipaa_text(text: str) -> dict:
    """All Safe Harbor identifiers removed, with plain placeholders: [Name], [Address], [MRN]…"""
    result = _deidentify_text(text, list(FIELD_ENTITIES.keys()), hipaa_mode=True)
    return hipaa.relabel(text, result["highlights"])


@app.route("/deidentify-hipaa", methods=["POST"])
def deidentify_hipaa():
    payload = request.get_json(silent=True) or {}
    text = payload.get("text", "")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "No text provided"}), 400

    t0 = time.time()
    out = _hipaa_text(text)
    return jsonify({
        "deidentified_text": out["text"],
        "counts": out["counts"],
        "checklist": hipaa.checklist(out["counts"]),
        "elapsed_ms": round((time.time() - t0) * 1000),
        "fallback_mode": NLP_FALLBACK_ACTIVE,
    })


@app.route("/deidentify-file", methods=["POST"])
def deidentify_file():
    uploaded_file = request.files.get("file")
    selected = request.form.getlist("fields")
    active_fields = selected if selected else list(FIELD_ENTITIES.keys())
    hipaa_mode = request.form.get("mode") == "hipaa"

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

            if hipaa_mode:
                out = _hipaa_text(raw_value)
                df.at[row_index, col] = out["text"]
                cell_counts = out["counts"]
            else:
                result = _deidentify_text(raw_value, active_fields)
                df.at[row_index, col] = result["anonymized_text"]
                cell_counts = result["entity_counts"]

            for key, count in cell_counts.items():
                total_counts[key] = total_counts.get(key, 0) + count

    elapsed_ms = round((time.time() - t0) * 1000)
    output_stem = filename.rsplit(".", 1)[0] + ("_hipaa" if hipaa_mode else "")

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
    response.headers["X-Fallback-Mode"] = "1" if NLP_FALLBACK_ACTIVE else "0"
    return response


def _count_entities(highlights):
    counts = {}
    for h in highlights:
        counts[h["type"]] = counts.get(h["type"], 0) + 1
    return counts


if __name__ == "__main__":
    # The Werkzeug debugger allows running code from the browser: keep it off unless asked for.
    app.run(host="127.0.0.1", port=5050, debug=os.environ.get("MASKPII_DEBUG") == "1")
