"""The partner seams: health plan eligibility, NPI registry, clearinghouse, bank, clinical review.
The rules are the rules of arcwell-partner-sim (services/app/partner_sim.py)."""
from datetime import date

import pytest
from conftest import request

TODAY = date.today()


def test_correlation_id_is_returned(payer):
    r = request("POST", f"{payer}/payer/v1/eligibility", {"subscriberId": "BMA402917351"}, headers={"X-Correlation-Id": "conf-cid-1"})
    assert r.headers.get("X-Correlation-Id") == "conf-cid-1"


# --- health plan eligibility -------------------------------------------------------------------

def elig(payer, sub, last="", dob="", **kw):
    return request("POST", f"{payer}/payer/v1/eligibility", {"payerId": "", "subscriberId": sub, "lastName": last, "dateOfBirth": dob}, **kw)


def test_baseline_member_active(payer):
    r = elig(payer, "BMA402917351", "Delgado", "1956-04-12")
    assert r.status == 200
    d = r.json()
    assert (d["firstName"], d["lastName"], d["status"], d["healthPlan"]) == ("Maria", "Delgado", "active", "Bayview Medicare Advantage")
    assert d["effectiveDate"] == f"{TODAY.year}-01-01" and d["termDate"] is None


def test_baseline_member_coverage_ended(payer):
    d = elig(payer, "SHP660418228", "Hayes", "1971-01-27").json()
    assert (d["firstName"], d["status"], d["termDate"]) == ("Robert", "terminated", "2026-06-30")


@pytest.mark.parametrize("sub,plan", [("SHP123456781", "Summit Health Plan"), ("CCH555000123", "Cascade Community Health")])
def test_any_subscriber_is_active(payer, sub, plan):
    r = elig(payer, sub, "Novak", "1980-05-06")
    assert r.status == 200
    d = r.json()
    assert (d["subscriberId"], d["healthPlan"], d["lastName"], d["dateOfBirth"], d["status"]) == (sub, plan, "Novak", "1980-05-06", "active")
    assert d["firstName"] and d["termDate"] is None


def test_last_digit_8_coverage_ended_last_month(payer):
    d = elig(payer, "BMA111222338", "Ortiz", "1950-01-01").json()
    assert d["status"] == "terminated"
    assert date.fromisoformat(d["termDate"]) < TODAY.replace(day=1)


@pytest.mark.parametrize("sub", ["SHP123456789", "XYZ123456781"])
def test_unknown_subscriber_is_404(payer, sub):
    r = elig(payer, sub)
    assert r.status == 404 and r.json()["code"] == "SUBSCRIBER_NOT_FOUND"


def test_payer_down(payer):
    r = elig(payer, "SHP123456781", headers={"X-Scenario": "payer-down"})
    assert r.status == 503 and r.json()["code"] == "UNAVAILABLE"


def test_payer_slow(payer):
    r = elig(payer, "SHP123456781", headers={"X-Scenario": "payer-slow"})
    assert r.status == 200 and r.seconds >= 2.9


# --- NPI registry ------------------------------------------------------------------------------

HARBORVIEW = "1648293011"
VALID_NPI = "1234567893"  # valid check digit (CMS Luhn rule)


def test_npi_baseline_practitioner(npi):
    d = request("GET", f"{npi}/npi/api/?number={HARBORVIEW}&version=2.1").json()
    assert d["result_count"] == 1
    r = d["results"][0]
    assert r["number"] == HARBORVIEW and r["basic"]["last_name"] == "SHAH" and r["taxonomies"][0]["code"] == "111N00000X"


def test_npi_any_valid_number(npi):
    d = request("GET", f"{npi}/npi/api/?number={VALID_NPI}&version=2.1").json()
    assert d["result_count"] == 1 and d["results"][0]["number"] == VALID_NPI


def test_npi_not_a_number(npi):
    assert request("GET", f"{npi}/npi/api/?number=123&version=2.1").json() == {"result_count": 0, "results": []}


def test_npi_not_found_scenario(npi):
    r = request("GET", f"{npi}/npi/api/?number={HARBORVIEW}&version=2.1", headers={"X-Scenario": "npi-not-found"})
    assert r.json()["result_count"] == 0


# --- clearinghouse -----------------------------------------------------------------------------

ERA = "ISA*00*~GS*HP*~ST*835*0001~BPR*C*120*C*ACH~SE*3*0001~GE*1*1~IEA*1*1~"


def test_277ca_is_queued(clearinghouse):
    r = request("POST", f"{clearinghouse}/clearinghouse/v1/acknowledgments", text="ISA*~ST*277*0001~", headers={"X-Trading-Partner": "HARBORVIEW"})
    assert r.status == 202
    d = r.json()
    assert d["status"] == "QUEUED" and d["partner"] == "HARBORVIEW" and d["mailboxId"].startswith("MBX-")


def test_835_is_queued(clearinghouse):
    r = request("POST", f"{clearinghouse}/clearinghouse/v1/era", text=ERA, headers={"X-Trading-Partner": HARBORVIEW})
    assert r.status == 202 and r.json()["partner"] == HARBORVIEW


def test_835_needs_an_835(clearinghouse):
    r = request("POST", f"{clearinghouse}/clearinghouse/v1/era", text="ISA*~ST*277*0001~", headers={"X-Trading-Partner": HARBORVIEW})
    assert r.status == 400 and r.json()["code"] == "X12_INVALID"


def test_mailbox_answers(clearinghouse):
    d = request("GET", f"{clearinghouse}/clearinghouse/v1/mailbox/HARBORVIEW").json()
    assert d["partner"] == "HARBORVIEW" and isinstance(d["items"], list)


def test_clearinghouse_down(clearinghouse):
    r = request("POST", f"{clearinghouse}/clearinghouse/v1/era", text=ERA, headers={"X-Scenario": "clearinghouse-down"})
    assert r.status == 503


# --- bank --------------------------------------------------------------------------------------

def credit(amount):
    return {"originator": "ARCWELL HEALTH", "receiverName": "Harborview Chiropractic", "receiverNpi": HARBORVIEW, "account": "0008293011",
            "routing": "011000015", "amountCents": amount, "effectiveDate": TODAY.isoformat(), "secCode": "CCD", "addenda": "TRN*1*1*1"}


def test_ach_credit_accepted(bank):
    r = request("POST", f"{bank}/bank/ach/v1/credits", credit(12345))
    assert r.status == 201
    d = r.json()
    assert d["status"] == "ACCEPTED" and d["amountCents"] == 12345 and d["achId"].startswith("ACH")
    assert date.fromisoformat(d["settlementDate"]) > TODAY


def test_ach_amount_must_be_positive(bank):
    r = request("POST", f"{bank}/bank/ach/v1/credits", credit(0))
    assert r.status == 422 and r.json()["code"] == "ACH_INVALID_AMOUNT"


def test_bank_reject(bank):
    r = request("POST", f"{bank}/bank/ach/v1/credits", credit(500), headers={"X-Scenario": "bank-reject"})
    assert r.status == 422 and r.json()["code"] == "ACH_RETURN_R03"


# --- clinical review ---------------------------------------------------------------------------

def rev(review, visit, dx=("M99.03",), **kw):
    return request("POST", f"{review}/clinical-review/v1/reviews", {"memberId": "AW100000101", "npi": HARBORVIEW, "serviceType": "chiropractic",
                                                                    "visitNumber": visit, "diagnoses": list(dx), "procedures": ["98941"],
                                                                    "serviceDate": TODAY.isoformat()}, **kw)


def test_review_approved(review):
    r = rev(review, 7)
    assert r.status == 201
    d = r.json()
    assert d["decision"] == "approved" and d["approvedVisits"] == 6 and d["reviewId"].startswith("MNR-")


@pytest.mark.parametrize("visit", [19, 25, 120])
def test_review_denied_from_visit_19(review, visit):
    assert rev(review, visit).json()["decision"] == "denied"


def test_review_headache_after_visit_10_is_pended(review):
    assert rev(review, 12, ("M54.2", "G44.209")).json()["decision"] == "pended"
    assert rev(review, 9, ("G44.209",)).json()["decision"] == "approved"


@pytest.mark.parametrize("scenario,decision", [("review-deny", "denied"), ("review-pend", "pended")])
def test_review_scenarios(review, scenario, decision):
    assert rev(review, 7, headers={"X-Scenario": scenario}).json()["decision"] == decision


def test_review_down(review):
    assert rev(review, 7, headers={"X-Scenario": "review-down"}).status == 503
