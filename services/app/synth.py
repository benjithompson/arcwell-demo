"""Reference data and the synthetic data generator of Arcwell Health.

Every person, address and identifier here is synthetic. Emails use the reserved .test domain, phone numbers
use the 555-01xx range, and NPIs have a valid check digit but are drawn from a range that the seeds mark as
synthetic. No record comes from production data: in health care, production data is PHI (HIPAA).
"""

from __future__ import annotations

import random
from datetime import date, timedelta

# --- clients (health plans) and the benefit plans that Arcwell administers for them ----------------

HEALTH_PLANS = [
    # id, name, line of business, payer id, subscriber id prefix
    ("HP-SUMMIT", "Summit Health Plan", "Commercial", "SHP01", "SHP"),
    ("HP-BAYVIEW", "Bayview Medicare Advantage", "Medicare Advantage", "BMA01", "BMA"),
    ("HP-CASCADE", "Cascade Community Health", "Medicaid", "CCH01", "CCH"),
]
PLAN_BY_PREFIX = {p[4]: p for p in HEALTH_PLANS}

BENEFIT_PLANS = [
    # id, health plan, name, chiropractic visits, physical therapy, acupuncture, massage, copay cents, fitness program
    ("SUMMIT-PPO-MSK", "HP-SUMMIT", "Summit PPO · Musculoskeletal", 20, 30, 12, 0, 2000, False),
    ("BAYVIEW-MA-ACTIVE", "HP-BAYVIEW", "Bayview Advantage · Active Living", 12, 0, 12, 6, 1500, True),
    ("CASCADE-MCD-CORE", "HP-CASCADE", "Cascade Medicaid · Core", 24, 20, 0, 0, 0, False),
]
SERVICE_TYPES = {
    # key, X12 service type code, label, the benefit plan column
    "chiropractic": ("33", "Chiropractic", "chiro_visits"),
    "physical_therapy": ("PT", "Physical therapy", "pt_visits"),
    "acupuncture": ("1", "Acupuncture", "acu_visits"),
    "massage_therapy": ("1", "Therapeutic massage", "massage_visits"),
}

# Visits after this number need a medical necessity review (MNR) by clinical-review-service.
REVIEW_AFTER_VISITS = 6

# --- coding: CPT procedures with the Arcwell fee schedule, and ICD-10-CM diagnoses ---------------

FEE_SCHEDULE = {
    # CPT: (description, allowed amount in cents, service types)
    "98940": ("Chiropractic manipulative treatment, 1-2 regions", 3200, ("chiropractic",)),
    "98941": ("Chiropractic manipulative treatment, 3-4 regions", 4500, ("chiropractic",)),
    "98942": ("Chiropractic manipulative treatment, 5 regions", 5800, ("chiropractic",)),
    "97140": ("Manual therapy techniques, each 15 min", 3000, ("chiropractic", "physical_therapy")),
    "97110": ("Therapeutic exercise, each 15 min", 3100, ("chiropractic", "physical_therapy")),
    "97112": ("Neuromuscular re-education, each 15 min", 3500, ("physical_therapy",)),
    "97530": ("Therapeutic activities, each 15 min", 3600, ("physical_therapy",)),
    "97161": ("Physical therapy evaluation, low complexity", 10200, ("physical_therapy",)),
    "97810": ("Acupuncture, initial 15 min, without stimulation", 3800, ("acupuncture",)),
    "97811": ("Acupuncture, each additional 15 min", 2900, ("acupuncture",)),
    "97124": ("Massage therapy, each 15 min", 2600, ("massage_therapy",)),
}
DIAGNOSES = {
    "M54.50": "Low back pain, unspecified",
    "M54.2": "Cervicalgia",
    "M54.6": "Pain in thoracic spine",
    "M99.01": "Segmental and somatic dysfunction of cervical region",
    "M99.03": "Segmental and somatic dysfunction of lumbar region",
    "M25.511": "Pain in right shoulder",
    "M62.830": "Muscle spasm of back",
    "S13.4XXA": "Sprain of ligaments of cervical spine, initial encounter",
    "G44.209": "Tension-type headache, unspecified, not intractable",
    "M17.11": "Unilateral primary osteoarthritis, right knee",
}
# Claim adjustment reason codes (CARC) that adjudication uses.
CARC = {
    "45": "Charge exceeds fee schedule maximum allowable",
    "3": "Co-payment amount",
    "27": "Expenses incurred after coverage terminated",
    "31": "Patient cannot be identified as our insured",
    "50": "Not deemed a medical necessity by the payer",
    "119": "Benefit maximum for this time period has been reached",
    "242": "Services not provided by network providers",
    "16": "Claim lacks information needed for adjudication",
}

TYPICAL = {
    "chiropractic": (["98940", "98941"], ["M99.03", "M54.50", "M99.01", "M54.2"]),
    "physical_therapy": (["97110", "97140", "97112"], ["M25.511", "M17.11", "M54.50"]),
    "acupuncture": (["97810", "97811"], ["M54.50", "G44.209", "M54.2"]),
    "massage_therapy": (["97124"], ["M62.830", "M54.6"]),
}

# --- people and places ----------------------------------------------------------------------------

FIRST_F = ["Maria", "Linda", "Patricia", "Susan", "Grace", "Elena", "Aiko", "Fatima", "Rosa", "Hannah", "Mei", "Ana",
           "Carol", "Diane", "Priya", "Nora", "Leila", "Ruth", "Sofia", "Joan"]
FIRST_M = ["James", "Robert", "Daniel", "Miguel", "Thomas", "Kenji", "Samuel", "Omar", "Victor", "Arthur", "Luis",
           "Henry", "Raj", "Walter", "Frank", "Andre", "Paul", "Hugo", "Ethan", "Leon"]
LAST = ["Delgado", "Kim", "Hayes", "Nguyen", "Patel", "Okafor", "Romero", "Chen", "Walker", "Silva", "Brooks", "Tanaka",
        "Morales", "Ibrahim", "Foster", "Novak", "Reyes", "Sato", "Bennett", "Haddad", "Ortiz", "Lindqvist", "Mendez",
        "Park", "Campbell", "Duarte", "Shah", "Russo", "Vega", "Adeyemi"]
PLACES = [
    ("San Diego", "CA", "92101"), ("San Diego", "CA", "92103"), ("San Diego", "CA", "92108"), ("San Diego", "CA", "92111"),
    ("Chula Vista", "CA", "91910"), ("La Mesa", "CA", "91942"), ("El Cajon", "CA", "92020"), ("Escondido", "CA", "92025"),
    ("Carlsbad", "CA", "92008"), ("Oceanside", "CA", "92054"), ("Phoenix", "AZ", "85004"), ("Portland", "OR", "97205"),
]
STREETS = ["Harbor Dr", "Mission Blvd", "Garnet Ave", "Park Blvd", "El Camino Real", "University Ave", "Adams Ave",
           "Broadway", "Grand Ave", "Coast Hwy", "Palm Ave", "Fifth Ave"]


def luhn_digit(digits: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)


def npi_from(base9: str) -> str:
    """A 10-digit NPI with the check digit of the CMS rule (Luhn over the prefix 80840 and the 9 digits)."""
    return base9 + luhn_digit("80840" + base9)


def npi_valid(npi: str) -> bool:
    return len(npi) == 10 and npi.isdigit() and npi_from(npi[:9]) == npi


def phone(rng: random.Random) -> str:
    return f"619-555-01{rng.randint(0, 99):02d}"


def address(rng: random.Random) -> dict:
    city, st, zipc = rng.choice(PLACES)
    return {"line1": f"{rng.randint(100, 9899)} {rng.choice(STREETS)}", "city": city, "state": st, "zip": zipc}


def person(rng: random.Random, lob: str) -> dict:
    female = rng.random() < 0.55
    first = rng.choice(FIRST_F if female else FIRST_M)
    last = rng.choice(LAST)
    lo, hi = (65, 88) if lob == "Medicare Advantage" else (19, 64)
    dob = date.today() - timedelta(days=rng.randint(lo * 365, hi * 365))
    return {"first": first, "last": last, "gender": "F" if female else "M", "dob": dob.isoformat(), **address(rng)}


def subscriber_id(rng: random.Random, prefix: str, last_digit: str | None = None) -> str:
    body = f"{rng.randint(10_000_000, 99_999_999)}"
    return prefix + body + (last_digit if last_digit is not None else str(rng.randint(0, 7)))


# --- the baseline: the fixed records that the demo script and the tests use ------------------------

BASELINE_MEMBERS = [
    # member id, subscriber id, benefit plan, first, last, gender, dob, zip, email, status, term date, fitness
    ("AW100000101", "BMA402917351", "BAYVIEW-MA-ACTIVE", "Maria", "Delgado", "F", "1956-04-12", "92108",
     "maria.delgado@member.arcwell.test", "active", None, True),
    ("AW100000102", "SHP771203582", "SUMMIT-PPO-MSK", "Daniel", "Kim", "M", "1988-09-03", "92103",
     "daniel.kim@member.arcwell.test", "active", None, False),
    ("AW100000103", "SHP660418228", "SUMMIT-PPO-MSK", "Robert", "Hayes", "M", "1971-01-27", "91942",
     "robert.hayes@member.arcwell.test", "terminated", "2026-06-30", False),
]
PASSWORD = "demo-password"

# NPIs: base digits chosen for the baseline, with a computed check digit.
NPI_HARBORVIEW = npi_from("164829301")
NPI_COASTAL_PT = npi_from("172946038")
NPI_PACIFIC_ACU = npi_from("158301746")
NPI_OUT_OF_NETWORK = npi_from("119473625")

BASELINE_PROVIDERS = [
    # npi, practice, clinician, specialty, network status, email for the provider portal, zip, accepting
    (NPI_HARBORVIEW, "Harborview Chiropractic", "Priya Shah, DC", "chiropractic", "in_network",
     "frontdesk@harborview.provider.arcwell.test", "92101", True),
    (NPI_COASTAL_PT, "Coastal Motion Physical Therapy", "Samuel Okafor, PT, DPT", "physical_therapy", "in_network",
     "billing@coastalmotion.provider.arcwell.test", "92103", True),
    (NPI_PACIFIC_ACU, "Pacific Acupuncture & Wellness", "Mei Tanaka, LAc", "acupuncture", "in_network",
     "office@pacificacu.provider.arcwell.test", "92108", True),
    (NPI_OUT_OF_NETWORK, "Northpark Spine Center", "Victor Russo, DC", "chiropractic", "out_of_network",
     "admin@northpark.provider.arcwell.test", "92111", True),
]

# Historical claims of the baseline: (member, provider, days ago, CPT codes, diagnoses)
BASELINE_CLAIMS = [
    ("AW100000101", NPI_HARBORVIEW, 70, ["98941"], ["M99.03", "M54.50"]),
    ("AW100000101", NPI_HARBORVIEW, 56, ["98941"], ["M99.03", "M54.50"]),
    ("AW100000101", NPI_HARBORVIEW, 42, ["98941", "97140"], ["M99.03", "M54.50"]),
    ("AW100000101", NPI_HARBORVIEW, 28, ["98940"], ["M99.03"]),
    ("AW100000101", NPI_HARBORVIEW, 14, ["98941"], ["M99.03", "M54.50"]),
    ("AW100000102", NPI_COASTAL_PT, 20, ["97161"], ["M25.511"]),
    ("AW100000102", NPI_COASTAL_PT, 9, ["97110", "97140"], ["M25.511"]),
]

FITNESS_CENTERS = [
    # id, name, kind, zip, city
    ("FC-1001", "Mission Valley Fitness", "Standard", "92108", "San Diego"),
    ("FC-1002", "Point Loma Athletic Club", "Premium", "92106", "San Diego"),
    ("FC-1003", "Harbor Yoga Studio", "Studio", "92101", "San Diego"),
    ("FC-1004", "Chula Vista Community Gym", "Standard", "91910", "Chula Vista"),
    ("FC-1005", "Carlsbad Aquatic Center", "Standard", "92008", "Carlsbad"),
    ("FC-1006", "North Park Strength Lab", "Premium", "92104", "San Diego"),
    ("FC-1007", "La Mesa Senior Wellness", "Standard", "91942", "La Mesa"),
    ("FC-1008", "Desert Sun Fitness", "Standard", "85004", "Phoenix"),
]


def network_providers(count: int = 36, seed: int = 20261) -> list[dict]:
    """Synthetic network providers around the baseline, for search results."""
    rng = random.Random(seed)
    kinds = [("chiropractic", "Chiropractic", "DC"), ("physical_therapy", "Physical Therapy", "PT, DPT"),
             ("acupuncture", "Acupuncture", "LAc"), ("massage_therapy", "Massage Therapy", "LMT")]
    out = []
    for i in range(count):
        spec, word, cred = kinds[i % len(kinds)]
        p = person(rng, "Commercial")
        a = address(rng)
        practice = rng.choice([f"{p['last']} {word}", f"{a['city']} {word} Group", f"{rng.choice(STREETS).split()[0]} {word} Clinic"])
        out.append({
            "npi": npi_from(f"{rng.randint(120_000_000, 199_999_999)}"), "practice": practice,
            "clinician": f"{p['first']} {p['last']}, {cred}", "specialty": spec,
            "network_status": "in_network" if rng.random() < 0.88 else "out_of_network",
            "phone": phone(rng), "accepting": rng.random() < 0.8, **a,
        })
    return out
