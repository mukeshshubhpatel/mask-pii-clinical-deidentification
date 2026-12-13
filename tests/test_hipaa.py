"""
Tests for the HIPAA Safe Harbor mode (/deidentify-hipaa).

Run from the project folder:
    .venv\\Scripts\\python.exe tests\\test_hipaa.py        # add -v to print every output
"""
import io
import os
import re
import sys
import warnings

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import app as A  # noqa: E402
from test_deid_cases import CASES, HOLDOUT  # noqa: E402

ALLOWED = {"Name", "Address", "ZIP", "Date", "Age 90+", "Phone", "Fax", "Email", "SSN", "MRN",
           "Health Plan ID", "Account Number", "License Number", "Vehicle ID", "Device ID",
           "URL", "IP Address", "ID"}

# (text, the exact placeholder each identifier must become)
CATEGORY_CASES = [
    ("MRN: 00482913", "MRN: [MRN]"),
    ("Patient ID P789012", "Patient ID [MRN]"),
    ("Account No. 448812201", "Account No. [Account Number]"),
    ("CSN 1029384756", "CSN [Account Number]"),
    ("Member ID XYZ123456789", "Member ID [Health Plan ID]"),
    ("Medicare MBI 1EG4-TE5-MK73", "Medicare MBI [Health Plan ID]"),
    ("Medicaid ID: 55128830", "Medicaid ID: [Health Plan ID]"),
    ("Driver's License: PA-28841937", "Driver's License: [License Number]"),
    ("Passport Number X12345678", "Passport Number [License Number]"),
    ("NPI 1234567893", "NPI [License Number]"),
    ("Vehicle VIN 1HGCM82633A004352", "Vehicle VIN [Vehicle ID]"),
    ("Pacemaker serial number PM8823-1190A", "Pacemaker serial number [Device ID]"),
    ("SSN 123-45-6789", "SSN [SSN]"),
    ("from IP 192.168.14.22", "from IP [IP Address]"),
    ("see https://portal.example.org/pt?id=1", "see [URL]"),
    ("fax: 215-555-0104", "fax: [Fax]"),
    ("cell (215) 555-0101", "cell [Phone]"),
    ("email j.smith88@gmail.com", "email [Email]"),
    ("Lab ID LAB2025-00412", "Lab ID [ID]"),
    ("A 94 y/o male", "A [Age 90+] male"),
    ("A 62-year-old male", "A 62-year-old male"),
    ("Seen 03/14/2025 by Dr. Hope Martinez", "Seen [Date] by Dr. [Name]"),
    ("Lives at 1234 N Broad St, Philadelphia, PA 19140.", "Lives at [Address], [Address], PA [ZIP]."),
    ("MRN 7720-1186 | CSN 4410293857", "MRN [MRN] | CSN [Account Number]"),
    ("Attending: Dr. Alan Whitfield    Date of service: 01/22/2025",
     "Attending: Dr. [Name]    Date of service: [Date]"),
]


def main(verbose=False):
    c = A.app.test_client()
    failures = 0

    print("1) Every identifier removed, and only plain [Category] placeholders used")
    leaks = 0
    for name, text, must_mask, must_keep in CASES + HOLDOUT:
        out = c.post("/deidentify-hipaa", json={"text": text}).get_json()["deidentified_text"]
        bad_leaks = [m for m in must_mask if m in out]
        lost = [k for k in must_keep if k not in out]
        odd = sorted({p for p in re.findall(r"\[([^\]]+)\]", out) if p not in ALLOWED})
        if bad_leaks or lost or odd or "_Anonymized" in out:
            failures += 1
            print(f"   [FAIL] {name}: leaked={bad_leaks} wrongly_masked={lost} unknown_placeholders={odd}")
            print("          OUT:", out)
        elif verbose:
            print(f"   [PASS] {name}\n          OUT: {out}")
        leaks += len(bad_leaks)
    print(f"   {len(CASES) + len(HOLDOUT)} notes checked, {leaks} identifiers leaked")

    print("2) Each identifier gets the right Safe Harbor category")
    for text, expected in CATEGORY_CASES:
        out = c.post("/deidentify-hipaa", json={"text": text}).get_json()["deidentified_text"]
        ok = out == expected
        failures += not ok
        if not ok or verbose:
            print(f"   [{'PASS' if ok else 'FAIL'}] {text!r}\n          got:      {out!r}\n          expected: {expected!r}")
    print(f"   {len(CATEGORY_CASES)} category checks done")

    print("3) Checklist and file upload")
    data = c.post("/deidentify-hipaa", json={"text": CASES[-5][1]}).get_json()
    ok = len(data["checklist"]) == 18 and sum(r["removed"] for r in data["checklist"]) == sum(data["counts"].values())
    failures += not ok
    print(f"   [{'PASS' if ok else 'FAIL'}] checklist has 18 rows and totals match: {data['counts']}")
    csv = "note\n\"Maria Gonzalez, MRN 00938172, DOB 02/11/1958, phone (610) 555-0148\"\n"
    r = c.post("/deidentify-file", data={"file": (io.BytesIO(csv.encode()), "n.csv"), "mode": "hipaa"},
               content_type="multipart/form-data")
    body = r.data.decode("utf-8-sig")
    ok = r.status_code == 200 and "[Name], MRN [MRN], DOB [Date], phone [Phone]" in body \
        and "n_hipaa_deidentified.csv" in r.headers.get("Content-Disposition", "")
    failures += not ok
    print(f"   [{'PASS' if ok else 'FAIL'}] CSV in HIPAA mode -> {body.splitlines()[-1]}")

    r = c.post("/deidentify-hipaa", json={"text": "  "})
    ok = r.status_code == 400
    failures += not ok
    print(f"   [{'PASS' if ok else 'FAIL'}] empty text rejected with 400")

    print("\nRESULT:", "ALL PASSED" if not failures else f"{failures} FAILED")
    return failures == 0


if __name__ == "__main__":
    sys.exit(0 if main(verbose="-v" in sys.argv) else 1)
