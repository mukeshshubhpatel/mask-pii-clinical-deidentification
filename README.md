# Mask-PII — Clinical Data De-Identification Tool

## Summary

**The problem:** Health data is valuable for research, but clinical notes and spreadsheets are full of names, IDs, phone numbers and dates that identify patients. Removing them by hand is slow and error-prone. Any single automated method misses things.

**What this project does:** Mask-PII scans text or entire CSV/Excel files and replaces personal identifiers with labelled placeholders (for example `[Name_Anonymized]`). It combines three detectors (pattern rules, spaCy's language model and Microsoft Presidio), so each one catches what the others miss. A simple web page shows the results colour-coded, so non-technical staff can use it.

**Results:** 97% precision, 95% recall and 96% F1, better than any of the three methods alone. Published at IEEE ICHI 2026.

**Built with:** Python, Flask, spaCy, Microsoft Presidio, pandas, HTML/JavaScript.

A full-stack PHI (Protected Health Information) de-identification tool using
**Microsoft Presidio**, **spaCy NLP**, and **custom regex patterns**. It removes
names, patient IDs, emails, phone numbers, addresses, dates and HIPAA-protected
ages from free-text clinical notes and from whole CSV/XLSX files, and shows
color-coded results in the browser.

> 📄 **Published:** M.K. Patel, J.M. Alizadeh, C.C. Tan, H. Wu.
> *Mask-PII: A Hybrid System for Anonymizing Personally Identifiable Information in Health Data.*
> 2026 IEEE 14th International Conference on Healthcare Informatics (ICHI).
> DOI: [10.1109/ICHI69079.2026.00107](https://doi.org/10.1109/ICHI69079.2026.00107)

## Why a hybrid?

Each method is good at different things. Regex is precise for structured
identifiers (IDs, phones, emails) but misses context. spaCy NER finds names and
dates in free text but confuses clinical terms such as drug names with people.
Presidio adds context-aware scoring and pluggable recognizers. Mask-PII runs all
three and merges their spans, so each covers the others' blind spots.

## Results (from the paper)

| Method | Precision | Recall | F1 |
| --- | --- | --- | --- |
| **Mask-PII (integrated)** | **0.97** | **0.95** | **0.96** |

In a user evaluation, 97% of participants reported no residual PII in the
output and 95% saw no clinically significant over-redaction.

> ⚠️ Research software. Always review de-identified output before sharing real
> patient data, and follow your institution's HIPAA and IRB policies.

---

## Stack

| Layer     | Tech                                          |
|-----------|-----------------------------------------------|
| NER / NLP | spaCy `en_core_web_lg`                        |
| PII Engine| Microsoft Presidio Analyzer + Anonymizer      |
| Regex     | Python `re` — custom patterns (IDs, phones…)  |
| API       | Flask + flask-cors                            |
| Frontend  | Vanilla HTML/CSS/JS (single file, zero deps)  |

---

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_lg
```

### 2. Start the Flask API

```bash
python app.py
# → running on http://localhost:5050
```

### 2.1 Quick API test (Windows PowerShell, policy-safe)

If your environment blocks `Invoke-RestMethod`, use `curl.exe` with PowerShell stop-parsing:

```powershell
curl.exe --% -s -X POST http://127.0.0.1:5050/deidentify -H "Content-Type: application/json" -d "{\"text\":\"Alice Brown, Patient ID P789012, alice@example.com\",\"fields\":[\"Name\",\"Patient ID\",\"Email\"]}"
```

### 3. Open the frontend

```bash
# Simply open in your browser:
open index.html
# or serve it:
python -m http.server 8080
```

### 4. De-identify CSV/XLSX files

1. Open the UI and optionally choose specific anonymization fields from the left panel.
2. Click `Upload CSV/XLSX` and select a `.csv`, `.xlsx`, or `.xls` file.
3. Click `De-Identify Data`.
4. A de-identified file is generated and downloaded automatically.

Notes:

- The pipeline processes all cells across all rows and columns.
- Output filename is suffixed with `_deidentified`.

---

## Entity Types Detected

| Field       | Method(s)                                   | Colour    |
| ----------- | ------------------------------------------- | --------- |
| Name        | spaCy PERSON + Presidio                     | 🟠 Orange |
| Patient ID  | Regex (P789012, MRN-001, ID#4567…)          | 🟢 Green  |
| Email       | Presidio EMAIL_ADDRESS + regex              | 🔴 Red    |
| Phone       | Presidio + regex (US formats)               | 🔵 Blue   |
| Address     | Presidio LOCATION + regex street patterns   | 🩵 Cyan   |
| Date        | Presidio DATE_TIME + regex (Dec 2, 2024)    | 🟣 Purple |
| Age (HIPAA) | Custom HIPAA-safe-harbor regex (90+)        | 🟧 Amber  |

### HIPAA Age Rule

The app follows HIPAA Safe Harbor for age handling:

- Ages under 90 are not de-identified by the Age rule.
- Ages 90 and above are de-identified and replaced with `[Age_90Plus_Anonymized]`.

---

## HIPAA Safe Harbor De-identification

The **HIPAA De-identification** button in the left panel removes every identifier covered by the
HIPAA Safe Harbor method (45 CFR 164.514(b)(2)), whatever fields are ticked. The output is plain
text with no colour highlighting. Each identifier is replaced by its category in brackets:

```text
Patient: [Name], [Name]    MRN: [MRN]    DOB: [Date]    Acct: [Account Number]
Attending: Dr. [Name]    Date of service: [Date]
She lives at [Address], [Address], PA [ZIP] and can be reached at [Phone] or [Email].
Meds: Metformin 1000 mg BID. Vitals: BP 148/92, HR 104.
```

| # | Safe Harbor identifier | Placeholder |
| --- | --- | --- |
| 1 | Names | `[Name]` |
| 2 | Geographic subdivisions smaller than a state | `[Address]`, `[ZIP]` |
| 3 | Dates (except year) and ages over 89 | `[Date]`, `[Age 90+]` |
| 4 | Telephone numbers | `[Phone]` |
| 5 | Fax numbers | `[Fax]` |
| 6 | Email addresses | `[Email]` |
| 7 | Social Security numbers | `[SSN]` |
| 8 | Medical record numbers | `[MRN]` |
| 9 | Health plan beneficiary numbers | `[Health Plan ID]` |
| 10 | Account numbers | `[Account Number]` |
| 11 | Certificate / license numbers | `[License Number]` |
| 12 | Vehicle identifiers and license plates | `[Vehicle ID]` |
| 13 | Device identifiers and serial numbers | `[Device ID]` |
| 14 | Web URLs | `[URL]` |
| 15 | IP addresses | `[IP Address]` |
| 16 | Biometric identifiers | not present in text |
| 17 | Full-face photographs | not present in text |
| 18 | Any other unique identifying number or code | `[ID]` |

- The kind of ID is read from the label in front of it: `CSN 4410293857` becomes `CSN [Account Number]`
  and `Medicaid ID: 55128830` becomes `Medicaid ID: [Health Plan ID]`.
- State abbreviations, ages under 90 and clinical content (drugs, doses, vitals, lab values, ICD codes)
  are kept, as Safe Harbor allows.
- Under the output, a checklist shows all 18 categories and how many of each were removed.
- With a CSV/XLSX file selected, the button downloads `<name>_hipaa_deidentified.csv` (or `.xlsx`).

**API:** `POST /deidentify-hipaa` with `{"text": "..."}` returns `deidentified_text`, `counts` per
category and the 18-row `checklist`. For files, send `mode=hipaa` to `POST /deidentify-file`.

**Tests:** `python tests/test_hipaa.py` checks that no identifier leaks from 42 synthetic clinical notes
and that each ID type gets the right placeholder. The rules live in `hipaa.py`.

> Safe Harbor also requires that you have no actual knowledge that the remaining text could identify
> someone (for example a rare condition in a small town). Review the output before sharing real data.

---

## API Reference

### `POST /deidentify`

**Request body:**

```json
{
  "text": "Alice Brown, Patient P789012, alicebrown@example.com",
  "fields": ["Name", "Email"]   // [] = anonymize all fields
}
```

**Response:**

```json
{
  "anonymized_text": "[Name_Anonymized], Patient [ID_Anonymized], [Email_Anonymized]",
  "highlights": [
    { "start": 0, "end": 11, "type": "Name", "score": 0.85, "original": "Alice Brown" }
  ],
  "elapsed_ms": 480,
  "entity_counts": { "Name": 1, "Patient ID": 1, "Email": 1 }
}
```

---

## Customisation

- **Add new entity types**: add a `PatternRecognizer` in `app.py` and register it with `analyzer.registry.add_recognizer()`
- **Threshold**: change `score_threshold=0.5` in `analyzer.analyze()` to tune precision/recall
- **spaCy model**: swap `en_core_web_lg` for `en_core_web_sm` (faster, less accurate) or a clinical model

---

## Project files

| File | Purpose |
| --- | --- |
| `app.py` | Flask API: regex pass, spaCy + Presidio analysis, span merging, text and file endpoints |
| `index.html` | Single-file browser UI (paste text or upload CSV/XLSX, pick fields, see highlights) |
| `requirements.txt` | Python dependencies |

## Citation

```bibtex
@inproceedings{patel2026maskpii,
  title     = {Mask-PII: A Hybrid System for Anonymizing Personally Identifiable Information in Health Data},
  author    = {Patel, Mukesh K. and Alizadeh, Javad Mohammad and Tan, Chiu C. and Wu, Huanmei},
  booktitle = {2026 IEEE 14th International Conference on Healthcare Informatics (ICHI)},
  year      = {2026},
  doi       = {10.1109/ICHI69079.2026.00107}
}
```

## Author

**Mukesh Kumar Patel** — [Portfolio](https://mukeshshubhpatel.github.io/Website/) ·
[LinkedIn](https://www.linkedin.com/in/mukesh-patel-413765154/) ·
[Google Scholar](https://scholar.google.com/citations?user=WOQbbZcAAAAJ&hl=en)
