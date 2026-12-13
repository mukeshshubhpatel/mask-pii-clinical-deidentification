"""
Accuracy test suite for Mask-PII, using synthetic clinical notes (no real patients).

Each case lists:
  mask - substrings that are PHI and must NOT survive in the output
  keep - substrings that are clinical content and MUST survive unchanged

Run from the project folder:
    .venv\\Scripts\\python.exe tests\\test_deid_cases.py            # full pipeline
    .venv\\Scripts\\python.exe tests\\test_deid_cases.py --regex    # regex-only fallback
    .venv\\Scripts\\python.exe tests\\test_deid_cases.py -v         # show every output
"""
import os
import sys
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402

CASES = [
    # ── Patient identifiers: every ID style ──────────────────────────────────
    ("IDs: MRN variants",
     "MRN: 00482913. Alt MRN-5523817 and MRN#A77812. Medical Record Number: 4471-223.",
     ["00482913", "5523817", "A77812", "4471-223"], []),
    ("IDs: patient / chart / hospital",
     "Patient ID P789012, PID: 99-1234, Chart Number CH-55821, Hospital Number H0098812.",
     ["P789012", "99-1234", "CH-55821", "H0098812"], []),
    ("IDs: encounter / account / FIN",
     "Account No. 448812201, FIN 7731920, CSN 1029384756, Encounter ID ENC-2024-00981, Visit Number V556201.",
     ["448812201", "7731920", "1029384756", "ENC-2024-00981", "V556201"], []),
    ("IDs: accession / order",
     "Accession Number S24-11873 and Order ID ORD884512 were linked.",
     ["S24-11873", "ORD884512"], []),
    ("IDs: insurance",
     "Member ID XYZ123456789, Policy Number HMO-55123, Subscriber ID 8812-4410, Claim Number CLM2024-7781.",
     ["XYZ123456789", "HMO-55123", "8812-4410", "CLM2024-7781"], []),
    ("IDs: SSN formats",
     "SSN 123-45-6789. Social Security Number: 234 56 7890. SSN: 345678901.",
     ["123-45-6789", "234 56 7890", "345678901"], []),
    ("IDs: Medicare MBI / Medicaid",
     "Medicare MBI 1EG4-TE5-MK73. Medicaid ID: 55128830.",
     ["1EG4-TE5-MK73", "55128830"], []),
    ("IDs: NHS / national",
     "NHS Number 943 476 5919. UHID 2023/88123.",
     ["943 476 5919", "2023/88123"], []),
    ("IDs: licence / passport / DEA / NPI",
     "Driver's License: PA-28841937. Passport Number X12345678. DEA # AB1234563. NPI 1234567893.",
     ["28841937", "X12345678", "AB1234563", "1234567893"], []),
    ("IDs: device / vehicle / IP / URL",
     "Pacemaker serial number PM8823-1190A. Vehicle VIN 1HGCM82633A004352. Portal login from IP 192.168.14.22 at https://mychart.example-health.org/patient/88213.",
     ["PM8823-1190A", "1HGCM82633A004352", "192.168.14.22", "mychart.example-health.org"], []),
    ("IDs: bare alphanumeric",
     "Specimen labelled AB123456 and ref ZX99887766.",
     ["AB123456", "ZX99887766"], []),

    # ── Names ────────────────────────────────────────────────────────────────
    ("Names: titles and roles",
     "Seen by Dr. Sarah O'Neil with Nurse Jake Peterson. Patient's daughter Maria Gonzalez was present.",
     ["Sarah O'Neil", "O'Neil", "Jake Peterson", "Maria Gonzalez"], []),
    ("Names: Last, First and all caps",
     "Patient: SMITH, JOHN A. Referred by Dr. CHEN.",
     ["SMITH", "JOHN", "CHEN"], []),
    ("Names: hyphenated / suffix",
     "Anne-Marie Dubois and Robert Kim Jr. attended the session.",
     ["Anne-Marie Dubois", "Dubois", "Robert Kim"], []),
    ("Names: single first name lead-in",
     "Emily, MRN 7781223, presents with cough. Emily reports fever.",
     ["Emily", "7781223"], []),

    # ── Dates ────────────────────────────────────────────────────────────────
    ("Dates: many formats",
     "DOB: 07/04/1951. Admitted 2024-11-05, discharged Dec 2, 2024. Follow-up on 2nd December 2024 and 12-Jan-2023. Labs drawn 3/4/25.",
     ["07/04/1951", "2024-11-05", "Dec 2, 2024", "2nd December 2024", "12-Jan-2023", "3/4/25"], []),
    ("Dates: long form",
     "Surgery was performed on March 15, 2023 and the biopsy on September 3rd, 2022.",
     ["March 15", "September 3rd"], []),

    # ── Contact details ──────────────────────────────────────────────────────
    ("Phones: formats",
     "Call (215) 555-0101, cell 215.555.0102, +1 215 555 0103, 1-800-555-0199, fax: 215-555-0104 ext. 22.",
     ["555-0101", "555.0102", "555 0103", "555-0199", "555-0104"], []),
    ("Emails",
     "Email j.smith88@gmail.com or care-team@temple-health.org.",
     ["j.smith88@gmail.com", "care-team@temple-health.org"], []),

    # ── Addresses ────────────────────────────────────────────────────────────
    ("Address: full US",
     "Lives at 1234 N Broad St, Apt 5B, Philadelphia, PA 19140.",
     ["1234 N Broad St", "Philadelphia", "19140"], []),
    ("Address: PO box and street",
     "Mail to P.O. Box 4471, Camden, NJ 08101. Previously at 77 Elm Avenue.",
     ["4471", "Camden", "08101", "77 Elm Avenue"], []),

    # ── Ages (HIPAA safe harbor) ─────────────────────────────────────────────
    ("Ages 90+",
     "A 102-year-old female. Age: 91. Aged 97 at admission. 93 y/o male. 92 yo with dementia.",
     ["102-year-old", "91", "97", "93 y/o", "92 yo"], ["female", "dementia"]),
    ("Ages under 90 kept",
     "A 62-year-old male, age 45, and a 7 yo child. 89-year-old grandmother.",
     [], ["62-year-old", "age 45", "7 yo", "89-year-old"]),

    # ── Clinical content that must NOT be masked (false-positive traps) ─────
    ("Keep: eponymous diseases",
     "History of Parkinson's disease, Crohn's disease, Hodgkin lymphoma, Graves disease, Bell's palsy and Cushing syndrome. Alzheimer's suspected.",
     [], ["Parkinson's disease", "Crohn's disease", "Hodgkin lymphoma", "Graves disease", "Bell's palsy", "Cushing syndrome", "Alzheimer's"]),
    ("Keep: drugs and doses",
     "Meds: Metformin 500 mg BID, Lisinopril 10 mg daily, Albuterol 2 puffs q4h PRN, Warfarin 5 mg, Eliquis 5 mg, Humira 40 mg every 2 weeks.",
     [], ["Metformin 500 mg", "Lisinopril 10 mg", "Albuterol 2 puffs q4h", "Warfarin 5 mg", "Eliquis 5 mg", "Humira 40 mg"]),
    ("Keep: vitals and labs",
     "BP 132/84 mmHg, HR 88, Temp 98.6 F, SpO2 96%, RR 18. HbA1c 7.2%, WBC 11.2, Na 138, K 4.1, eGFR 62, LDL 130 mg/dL, Troponin 0.04.",
     [], ["132/84", "HR 88", "98.6 F", "SpO2 96%", "HbA1c 7.2%", "WBC 11.2", "Na 138", "eGFR 62", "LDL 130 mg/dL", "Troponin 0.04"]),
    ("Keep: codes and scores",
     "Dx E11.9 and I10, J45.909. CPT 99213. GCS 15, NYHA class II, APGAR 8/9, ECOG 1. BRCA1 and HER2 negative, EGFR mutation.",
     [], ["E11.9", "I10", "J45.909", "99213", "GCS 15", "NYHA class II", "APGAR 8/9", "BRCA1", "HER2", "EGFR"]),
    ("Keep: devices, anatomy, measurements",
     "Foley catheter placed. Swan-Ganz catheter removed. 3 cm mass in the left lower lobe, 5 mm nodule. Apgar normal.",
     [], ["Foley catheter", "Swan-Ganz", "3 cm mass", "5 mm nodule", "left lower lobe"]),
    ("Keep: durations and frequencies",
     "Cough for 3 weeks, smoking 20 pack-years, symptoms twice daily for several years, return in 6 months.",
     [], ["3 weeks", "20 pack-years", "twice daily", "several years", "6 months"]),

    # ── Complex full notes ───────────────────────────────────────────────────
    ("Complex: H&P",
     """HISTORY AND PHYSICAL
Patient: Gonzalez, Maria    MRN: 00938172    DOB: 02/11/1958    Acct: 556120938
Attending: Dr. Alan Whitfield    Date of service: 01/22/2025

HPI: Maria Gonzalez is a 66-year-old woman with type 2 diabetes (E11.9), HTN and Parkinson's disease who presents with 3 days of dyspnea. She lives with her husband Carlos at 418 Maple Road, Reading, PA 19601 and can be reached at (610) 555-0148 or maria.g58@yahoo.com.
Meds: Metformin 1000 mg BID, Carbidopa-levodopa 25/100 TID, Lisinopril 20 mg daily.
Vitals: BP 148/92, HR 104, SpO2 91% on RA.
Plan: Admit to telemetry. Echo ordered. Discussed with Dr. Priya Raman (cardiology).""",
     ["Gonzalez", "Maria", "00938172", "02/11/1958", "556120938", "Alan Whitfield", "01/22/2025",
      "Carlos", "418 Maple Road", "Reading", "19601", "555-0148", "maria.g58@yahoo.com", "Priya Raman"],
     ["66-year-old", "type 2 diabetes", "E11.9", "Parkinson's disease", "3 days of dyspnea",
      "Metformin 1000 mg", "Carbidopa-levodopa 25/100", "Lisinopril 20 mg", "BP 148/92", "HR 104", "SpO2 91%"]),
    ("Complex: discharge summary",
     """DISCHARGE SUMMARY
Name: Thomas O'Brien | MRN 7720-1186 | CSN 4410293857 | Admitted 2024-12-03 | Discharged 2024-12-09
94 y/o male with CHF (NYHA III) and COPD admitted for exacerbation. Troponin peaked at 0.09.
Discharged to Sunrise Senior Living, 2200 Oak Hill Blvd, Lancaster, PA 17601. Daughter Linda O'Brien (HCP) phone 717-555-0177.
Follow up with Dr. Kevin Murphy on 12/16/2024. Furosemide 40 mg daily, Carvedilol 6.25 mg BID.""",
     ["Thomas O'Brien", "7720-1186", "4410293857", "2024-12-03", "2024-12-09", "94 y/o",
      "2200 Oak Hill Blvd", "Lancaster", "17601", "Linda O'Brien", "717-555-0177", "Kevin Murphy", "12/16/2024"],
     ["CHF", "NYHA III", "COPD", "Troponin peaked at 0.09", "Furosemide 40 mg", "Carvedilol 6.25 mg"]),
    ("Complex: radiology report",
     """CT CHEST W/O CONTRAST   Accession: RAD-24-558812   Ordering: Dr. Nina Patel
Patient: LEE, DAVID   MRN: 33019284   Exam date: 11/30/2024
FINDINGS: 8 mm spiculated nodule in the right upper lobe. No pleural effusion.
IMPRESSION: Lung-RADS 4B. Recommend PET-CT. Results called to Dr. Patel at 14:32.""",
     ["RAD-24-558812", "Nina Patel", "LEE", "DAVID", "33019284", "11/30/2024"],
     ["8 mm spiculated nodule", "right upper lobe", "pleural effusion", "Lung-RADS 4B", "PET-CT"]),
    ("Complex: nursing note, messy text",
     """0700 pt resting. pt's son mike (cell 2675550190) called asking abt mom. MRN#0098812. Gave Tylenol 650mg PO.
pt Rose Hill stated "my neighbor Will Turner drove me here from 55 Cherry Ln".
Foley d/c'd. HR 72 BP 118/76. Wife's email: hill.family@outlook.com""",
     ["mike", "2675550190", "0098812", "Rose Hill", "Will Turner", "55 Cherry Ln", "hill.family@outlook.com"],
     ["Tylenol 650mg", "Foley", "HR 72", "BP 118/76"]),
    ("Complex: lab report table",
     """LAB REPORT  Patient ID: P552910  Collected: 2025-02-14 08:15
Test        Result   Ref
Glucose     182      70-99 mg/dL
HbA1c       8.1      4.0-5.6 %
Creatinine  1.4      0.6-1.2 mg/dL
Reviewed by: Jennifer Wu, MD""",
     ["P552910", "2025-02-14", "Jennifer Wu"],
     ["Glucose", "182", "70-99 mg/dL", "HbA1c", "8.1", "4.0-5.6", "Creatinine", "1.4", "0.6-1.2 mg/dL"]),
]


# Held-out notes: written after the rules above were tuned, to check they generalise.
HOLDOUT = [
    ("Held-out: ED triage",
     "ED TRIAGE 12/01/2025 23:40. Pt: Jamal Washington, 34M, MRN 4401928-3. Brought in by EMS from 9 W Lehigh Ave after MVC. "
     "Contact: girlfriend Tanya Brooks 484-555-0122. PMH: sickle cell disease, G6PD deficiency. GCS 14. Lactate 3.1. Tdap given. "
     "Ins: Aetna member W882193310.",
     ["12/01/2025", "Jamal Washington", "4401928-3", "9 W Lehigh Ave", "Tanya Brooks", "484-555-0122", "W882193310"],
     ["sickle cell disease", "G6PD deficiency", "GCS 14", "Lactate 3.1", "Tdap", "34M"]),
    ("Held-out: psych note",
     "Ms. Okafor (Chiamaka Okafor, DOB 5/17/1989) reports low mood since her mother passed in June 2023. Lives in Pittsburgh, PA 15213 "
     "with roommate. PHQ-9 = 18, GAD-7 = 12. Started sertraline 50 mg. Therapist: Daniel Reyes, LCSW. Next appt Jan 8, 2026.",
     ["Okafor", "Chiamaka", "5/17/1989", "June", "Pittsburgh", "15213", "Daniel Reyes", "Jan 8"],
     ["low mood", "PHQ-9 = 18", "GAD-7 = 12", "sertraline 50 mg"]),
    ("Held-out: newborn",
     "Baby boy Nguyen (MRN 2290017), born 2025-03-02 at 38+2 weeks, BW 3.2 kg, Apgars 8 and 9. Mother: Linh Nguyen, phone (267) 555-0199. "
     "Hearing screen passed. Hep B vaccine given. Follow-up with Dr. Ama Mensah.",
     ["Nguyen", "2290017", "2025-03-02", "Linh", "555-0199", "Ama Mensah"],
     ["38+2 weeks", "BW 3.2 kg", "Apgars 8 and 9", "Hep B vaccine", "Hearing screen"]),
    ("Held-out: oncology",
     "Patient Harold Stein, 91-year-old, with stage IIIA NSCLC (EGFR exon 19 del), ECOG 2. Received carboplatin AUC 5 + pemetrexed "
     "500 mg/m2 on cycle 3 day 1. Port placed by Dr. Lisa Huang. Whipple procedure not indicated. Gleason score 7 prostate history. "
     "PSA 4.2 ng/mL. Email results to h.stein@aol.com.",
     ["Harold Stein", "91-year-old", "Lisa Huang", "h.stein@aol.com"],
     ["stage IIIA NSCLC", "EGFR exon 19 del", "ECOG 2", "carboplatin AUC 5", "pemetrexed 500 mg/m2", "cycle 3 day 1",
      "Whipple procedure", "Gleason score 7", "PSA 4.2 ng/mL"]),
    ("Held-out: mixed IDs",
     "Employee ID: E-449120. Health plan beneficiary number HPB-88213-02. Lab ID LAB2025-00412. Encounter #: 99812734. "
     "Fax 610.555.0144. Visit https://portal.example.org/pt?id=88812 for results.",
     ["E-449120", "HPB-88213-02", "LAB2025-00412", "99812734", "610.555.0144", "portal.example.org"],
     ["for results"]),
    ("Held-out: dense abbreviations",
     "72F w/ hx of DM2, CKD3b, AFib on apixaban. Cr 1.8 (baseline 1.5). K 5.4. EKG: rate 92, QTc 470. Echo EF 35-40%. "
     "Plan: nephro c/s, hold ACEi, recheck BMP in AM. Spoke w/ son Raj Patel at bedside.",
     ["Raj Patel"],
     ["72F", "DM2", "CKD3b", "AFib", "apixaban", "Cr 1.8", "K 5.4", "rate 92", "QTc 470", "EF 35-40%", "BMP", "ACEi"]),
    ("Held-out: UK formats",
     "Patient Sofia Rossi, date of birth 14.07.1962, NHS no. 485 777 3456. Tel: +44 20 7946 0958. "
     "Address: 22 Baker Street, London NW1 6XE. Seen 03-Feb-2025.",
     ["Sofia Rossi", "14.07.1962", "485 777 3456", "7946 0958", "22 Baker Street", "London", "NW1 6XE", "03-Feb-2025"],
     []),
    ("Held-out: names that are common words",
     "Pt states she has hope for recovery. Will follow up in clinic. Dr. Hope Martinez reviewed. Grace period for refills discussed. "
     "Bill sent to insurance.",
     ["Hope Martinez"],
     # "Bill sent" is masked as a possible name: accepted, since over-masking is the safe error.
     ["hope for recovery", "Will follow up", "Grace period"]),
]


def run(verbose=False):
    client = A.app.test_client()
    total_mask = total_keep = missed = overmasked = 0
    failing = []
    for name, text, must_mask, must_keep in CASES + HOLDOUT:
        res = client.post("/deidentify", json={"text": text, "fields": []}).get_json()
        out = res["anonymized_text"]
        leaks = [m for m in must_mask if m in out]
        lost = [k for k in must_keep if k not in out]
        total_mask += len(must_mask)
        total_keep += len(must_keep)
        missed += len(leaks)
        overmasked += len(lost)
        status = "PASS" if not leaks and not lost else "FAIL"
        if status == "FAIL":
            failing.append(name)
        print(f"[{status}] {name}")
        for m in leaks:
            print(f"        PHI LEFT IN : {m!r}")
        for k in lost:
            print(f"        WRONGLY MASKED: {k!r}")
        if verbose or status == "FAIL":
            print("        OUT:", out.replace("\n", "\n             "))
    print("\n" + "=" * 70)
    print(f"Mode: {'regex-only' if A.analyzer is None else 'full (spaCy + Presidio + regex)'}")
    print(f"Cases passed      : {len(CASES) + len(HOLDOUT) - len(failing)}/{len(CASES) + len(HOLDOUT)}")
    print(f"PHI items masked  : {total_mask - missed}/{total_mask}")
    print(f"Clinical kept     : {total_keep - overmasked}/{total_keep}")
    return not failing


if __name__ == "__main__":
    if "--regex" in sys.argv:
        A.analyzer = None
        A.NLP_FALLBACK_ACTIVE = True
    sys.exit(0 if run(verbose="-v" in sys.argv) else 1)
