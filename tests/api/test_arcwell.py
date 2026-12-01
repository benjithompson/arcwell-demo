"""Arcwell Health API tests: portals, eligibility, adjudication, EDI. Run with pytest; see conftest.py."""
from datetime import date

from conftest import API, GATEWAY, sign_in

TODAY = date.today().isoformat()


def claim(http, headers, member_id, cpt="98941", charge=60.0, dx=("M99.03", "M54.50")):
    return http.post(API + "/provider/claims", headers=headers,
                     json={"memberId": member_id, "serviceDate": TODAY, "diagnoses": list(dx), "lines": [{"cpt": cpt, "charge": charge}]})


def test_portal_is_served(http):
    r = http.get(GATEWAY + "/arcwell/")
    assert r.status_code == 200 and "Arcwell Health" in r.text


def test_wrong_password_is_rejected(http):
    r = http.post(API + "/session", json={"email": "maria.delgado@member.arcwell.test", "password": "wrong"})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")


def test_member_sees_benefits_of_own_plan(http, pack):
    m = pack("medicare-fitness")["members"][0]
    h = sign_in(http, m["email"])
    r = http.get(API + "/member/overview", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["member"]["id"] == m["memberId"]
    chiro = next(b for b in body["benefits"]["benefits"] if b["serviceType"] == "chiropractic")
    assert chiro["visitsAllowed"] == 12 and chiro["visitsUsed"] == 0
    assert body["fitnessCenter"] is not None


def test_eligibility_active_member(http, pack, harborview):
    m = pack("active-member")["members"][0]
    r = http.post(API + "/provider/eligibility", headers=harborview,
                  json={"memberId": m["memberId"], "lastName": m["lastName"], "dateOfBirth": m["dateOfBirth"]})
    assert r.status_code == 200
    e = r.json()
    assert e["found"] and e["active"] and e["covered"]
    assert e["visitsRemaining"] == 20 and e["copay"] == 2000


def test_eligibility_just_in_time_from_health_plan(http, pack, harborview):
    s = pack("not-yet-enrolled")["members"][0]
    r = http.post(API + "/provider/eligibility", headers=harborview,
                  json={"memberId": s["subscriberId"], "lastName": s["lastName"], "dateOfBirth": s["dateOfBirth"]})
    assert r.status_code == 200
    e = r.json()
    assert e["found"] and e["active"]
    assert "no 834 yet" in e["source"]


def test_claim_approved_with_copay(http, pack, harborview):
    m = pack("active-member")["members"][0]
    r = claim(http, harborview, m["memberId"])
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["status"] == "ADJUDICATED"
    assert c["allowed"] == 4500 and c["patient_resp"] == 2000 and c["paid"] == 2500
    assert [s["result"] for s in c["steps"]] == ["pass"] * 5


def test_claim_denied_after_coverage_ended(http, pack, harborview):
    m = pack("terminated-coverage")["members"][0]
    c = claim(http, harborview, m["memberId"]).json()
    assert c["status"] == "DENIED" and c["carc"] == "27"


def test_out_of_network_provider_is_denied(http, pack):
    m = pack("active-member")["members"][0]
    h = sign_in(http, "admin@northpark.provider.arcwell.test", "provider")
    c = claim(http, h, m["memberId"]).json()
    assert c["status"] == "DENIED" and c["carc"] == "242"


def test_visit_after_six_needs_clinical_review(http, pack, harborview):
    m = pack("near-visit-limit")["members"][0]
    c = claim(http, harborview, m["memberId"]).json()
    review = next(s for s in c["steps"] if s["check"] == "Medical necessity")
    assert review["dependency"] == "clinical-review-service"
    assert c["status"] == "ADJUDICATED"
    c2 = claim(http, harborview, m["memberId"]).json()
    assert c2["status"] == "DENIED" and c2["carc"] == "119"


def test_duplicate_claim_is_rejected(http, pack, harborview):
    m = pack("active-member")["members"][0]
    body = {"memberId": m["memberId"], "serviceDate": TODAY, "diagnoses": ["M54.2"], "lines": [{"cpt": "98940", "charge": 50}], "pcn": "DUP-" + m["memberId"]}
    assert http.post(API + "/provider/claims", headers=harborview, json=body).status_code == 201
    r = http.post(API + "/provider/claims", headers=harborview, json=body)
    assert r.status_code == 409 and r.json()["code"] == "DUPLICATE_CLAIM"


def test_edi_837_batch_is_accepted(http, pack):
    p = pack("edi-batch", 5)
    r = http.post(GATEWAY + "/arcwell/edi/837", content=p["x12_837"], headers={"Content-Type": "text/plain"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["claims"] == 5 and body["accepted"] == 5
    assert "AK9*A" in body["ack999"]


def test_edi_270_returns_271(http, pack):
    m = pack("active-member")["members"][0]
    x12 = ("ISA*00*          *00*          *ZZ*CLINIC01       *ZZ*ARCWELL        *261101*0900*^*00501*000000101*0*T*:~"
           "GS*HS*CLINIC01*ARCWELL*20261101*0900*101*X*005010X279A1~ST*270*0001*005010X279A1~"
           f"NM1*1P*2*HARBORVIEW*****XX*1648293011~NM1*IL*1*{m['lastName'].upper()}*{m['firstName'].upper()}****MI*{m['memberId']}~"
           f"DMG*D8*{m['dateOfBirth'].replace('-', '')}~EQ*33~SE*6*0001~GE*1*101~IEA*1*000000101~")
    r = http.post(GATEWAY + "/arcwell/edi/270", content=x12, headers={"Content-Type": "text/plain"})
    assert r.status_code == 200
    assert "ST*271" in r.text and "EB*1*IND*33" in r.text


def test_test_data_needs_the_key(http):
    r = http.post(GATEWAY + "/arcwell/qe/test-data/v1/packs", json={"template": "active-member"})
    assert r.status_code == 401
