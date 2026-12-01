"""The portal API seam (/arcwell/api/v1): what the Arcwell web app needs. Baseline accounts only."""
import pytest
from conftest import VIRTUAL, WRITES, request

PW = "demo-password"


def sign_in(portal, email, role):
    r = request("POST", f"{portal}/session", {"email": email, "password": PW, "role": role})
    assert r.status == 200, r.raw[:300]
    return r.json()


@pytest.fixture(scope="module")
def maria(portal):
    return {"Authorization": "Bearer " + sign_in(portal, "maria.delgado@member.arcwell.test", "member")["token"]}


@pytest.fixture(scope="module")
def harborview(portal):
    return {"Authorization": "Bearer " + sign_in(portal, "frontdesk@harborview.provider.arcwell.test", "provider")["token"]}


def test_health(portal):
    r = request("GET", f"{portal}/health")
    assert r.status == 200 and r.json()["status"] == "ok"


def test_reference_lists_codes(portal):
    d = request("GET", f"{portal}/reference").json()
    assert any(p["cpt"] == "98941" for p in d["procedures"]) and any(x["code"] == "M99.03" for x in d["diagnoses"])


def test_wrong_password(portal):
    r = request("POST", f"{portal}/session", {"email": "maria.delgado@member.arcwell.test", "password": "wrong", "role": "member"})
    assert r.status == 401


def test_member_sign_in(portal):
    d = sign_in(portal, "maria.delgado@member.arcwell.test", "member")
    assert (d["role"], d["name"], d["memberId"]) == ("member", "Maria Delgado", "AW100000101") and d["token"]


def test_no_session_is_401(portal):
    assert request("GET", f"{portal}/member/overview").status == 401


def test_member_overview(portal, maria):
    d = request("GET", f"{portal}/member/overview", headers=maria).json()
    assert d["member"]["id"] == "AW100000101"
    assert any(b["serviceType"] == "chiropractic" for b in d["benefits"]["benefits"])
    assert d["fitnessCenter"]["name"] == "Mission Valley Fitness"


def test_member_claims_and_eob(portal, maria):
    claims = request("GET", f"{portal}/member/claims", headers=maria).json()["claims"]
    assert claims
    r = request("GET", f"{portal}/member/claims/{claims[0]['id']}", headers=maria)
    assert r.status == 200


def test_find_care(portal, maria):
    d = request("GET", f"{portal}/providers?specialty=chiropractic", headers=maria).json()
    assert d["providers"] and all(p["specialty"] == "chiropractic" for p in d["providers"])


def test_member_cannot_open_provider_pages(portal, maria):
    assert request("GET", f"{portal}/provider/overview", headers=maria).status == 403


def test_provider_overview(portal, harborview):
    d = request("GET", f"{portal}/provider/overview", headers=harborview).json()
    assert d["provider"]["practice"] == "Harborview Chiropractic"


def eligibility(portal, h, mid, last, dob=""):
    return request("POST", f"{portal}/provider/eligibility", {"memberId": mid, "lastName": last, "dateOfBirth": dob}, headers=h).json()


def test_eligibility_active(portal, harborview):
    d = eligibility(portal, harborview, "AW100000101", "Delgado", "1956-04-12")
    assert d["found"] and d["active"] and d["firstName"] == "Maria"


def test_eligibility_coverage_ended(portal, harborview):
    d = eligibility(portal, harborview, "AW100000103", "Hayes", "1971-01-27")
    assert d["found"] and not d["active"] and d["reason"] == "Coverage is not active on the date of service"


def test_eligibility_unknown_member(portal, harborview):
    d = eligibility(portal, harborview, "AW999999999", "Nobody")
    assert d["found"] is False


def test_remittances(portal, harborview):
    d = request("GET", f"{portal}/provider/remittances", headers=harborview).json()
    assert isinstance(d["remittances"], list)


@pytest.mark.skipif(not WRITES, reason="adds a claim; set ALLOW_WRITES=1")
def test_claim_is_approved(portal, harborview):
    from datetime import date
    r = request("POST", f"{portal}/provider/claims", {"memberId": "AW100000102", "serviceDate": date.today().isoformat(),
                                                      "diagnoses": ["M99.03"], "lines": [{"cpt": "98941", "charge": 60.0, "units": 1}]},
                headers=harborview)
    assert r.status == 201, r.raw[:300]
    d = r.json()
    assert d["status"] in ("ADJUDICATED", "PENDED_REVIEW") and d["id"].startswith("CLM") and d["member_id"] == "AW100000102"


@pytest.mark.skipif(not VIRTUAL, reason="a scenario of the virtual service only")
def test_portal_api_unavailable(portal, harborview):
    assert request("GET", f"{portal}/provider/overview", headers=harborview | {"X-Scenario": "portal-api-unavailable"}).status == 503
