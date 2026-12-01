"""HIPAA X12 5010 transactions that Arcwell exchanges with trading partners.

  837P   professional claims, from providers and clearinghouses (inbound)
  999    implementation acknowledgment of a received file (outbound)
  277CA  claim acknowledgment, one status per claim (outbound, to the clearinghouse)
  835    electronic remittance advice (ERA), one per payment (outbound)
  270/271  eligibility inquiry and response
  834    benefit enrollment, from the health plans (inbound)

This is a demo subset: it reads and writes the segments that the Arcwell flows use, with the standard
delimiters (* elements, : components, ~ segments). It is not a complete X12 validator.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from .common import Problem

ELEM, COMP, SEG = "*", ":", "~"
ARCWELL_ID = "ARCWELL"
ARCWELL_PAYER_ID = "AWH01"


def _now():
    n = datetime.now()
    return n.strftime("%y%m%d"), n.strftime("%Y%m%d"), n.strftime("%H%M")


def d8(iso: str) -> str:
    return iso.replace("-", "")[:8]


def from_d8(v: str) -> str:
    return f"{v[0:4]}-{v[4:6]}-{v[6:8]}" if len(v) >= 8 else ""


def money(cents: int) -> str:
    s = f"{cents / 100:.2f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def to_cents(v: str) -> int:
    try:
        return round(float(v or "0") * 100)
    except ValueError:
        raise Problem(400, "X12_INVALID", f"Not an amount: {v!r}") from None


def segments(text: str) -> list[list[str]]:
    text = text.strip().replace("\r", "").replace("\n", "")
    if not text.startswith("ISA"):
        raise Problem(400, "X12_INVALID", "An X12 file starts with an ISA segment")
    return [s.split(ELEM) for s in text.split(SEG) if s.strip()]


def envelope(body: list[str], sender: str, receiver: str, gs_code: str, control: int, version: str) -> str:
    yymmdd, ymd, hm = _now()
    isa = ["ISA", "00", " " * 10, "00", " " * 10, "ZZ", sender.ljust(15)[:15], "ZZ", receiver.ljust(15)[:15],
           yymmdd, hm, "^", "00501", f"{control:09d}", "0", "T", COMP]
    gs = ["GS", gs_code, sender, receiver, ymd, hm, str(control), "X", version]
    segs = [ELEM.join(isa), ELEM.join(gs)] + body + [f"GE*1*{control}", f"IEA*1*{control:09d}"]
    return SEG.join(segs) + SEG


def _st(code: str, control: int, version: str, segs: list[str]) -> list[str]:
    st = f"ST*{code}*{control:04d}*{version}"
    return [st] + segs + [f"SE*{len(segs) + 2}*{control:04d}"]


def interchange(segs: list[list[str]]) -> dict:
    isa = segs[0]
    gs = next((s for s in segs if s[0] == "GS"), None)
    st = next((s for s in segs if s[0] == "ST"), None)
    return {"sender": isa[6].strip() if len(isa) > 6 else "", "receiver": isa[8].strip() if len(isa) > 8 else "",
            "control": isa[13] if len(isa) > 13 else "", "usage": isa[15] if len(isa) > 15 else "",
            "functional": gs[1] if gs else "", "groupControl": gs[6] if gs and len(gs) > 6 else "",
            "transaction": st[1] if st else "", "transactionControl": st[2] if st and len(st) > 2 else ""}


# --- 837P -----------------------------------------------------------------------------------------


def build_837p(claims: list[dict], sender: str = "CLEARHOUSE01", control: int = 1) -> str:
    """claims: {pcn, member:{id,first,last,dob,gender}, provider:{npi,practice}, serviceDate, lines:[{cpt,charge,units}], diagnoses}"""
    _, ymd, hm = _now()
    body = [f"BHT*0019*00*{control:06d}*{ymd}*{hm}*CH", f"NM1*41*2*{sender}*****46*{sender}",
            "PER*IC*EDI DESK*TE*6195550100", f"NM1*40*2*ARCWELL HEALTH*****46*{ARCWELL_PAYER_ID}"]
    hl = 0
    for c in claims:
        hl += 1
        parent = hl
        p, m = c["provider"], c["member"]
        body += [f"HL*{hl}**20*1", f"NM1*85*2*{p.get('practice', 'PROVIDER').upper()}*****XX*{p['npi']}",
                 "N3*100 HARBOR DR", "N4*SAN DIEGO*CA*92101", "REF*EI*330000001"]
        hl += 1
        total = sum(l["charge"] for l in c["lines"])
        body += [f"HL*{hl}*{parent}*22*0", "SBR*P*18*******CI",
                 f"NM1*IL*1*{m['last'].upper()}*{m['first'].upper()}****MI*{m['id']}",
                 f"DMG*D8*{d8(m['dob'])}*{m.get('gender', 'U')}",
                 f"NM1*PR*2*ARCWELL HEALTH*****PI*{ARCWELL_PAYER_ID}",
                 f"CLM*{c['pcn']}*{money(total)}***11{COMP}B{COMP}1*Y*A*Y*Y",
                 "HI*" + ELEM.join(f"{'ABK' if i == 0 else 'ABF'}{COMP}{dx.replace('.', '')}" for i, dx in enumerate(c["diagnoses"]))]
        for n, line in enumerate(c["lines"], 1):
            body += [f"LX*{n}", f"SV1*HC{COMP}{line['cpt']}*{money(line['charge'])}*UN*{line.get('units', 1)}***1",
                     f"DTP*472*D8*{d8(c['serviceDate'])}"]
    return envelope(_st("837", 1, "005010X222A1", body), sender, ARCWELL_ID, "HC", control, "005010X222A1")


def _dx(code: str) -> str:
    code = code.strip().upper()
    return code if "." in code or len(code) <= 3 else code[:3] + "." + code[3:]


def parse_837p(text: str) -> tuple[dict, list[dict]]:
    segs = segments(text)
    head = interchange(segs)
    if head["transaction"] != "837":
        raise Problem(400, "X12_INVALID", f"Expected an 837 transaction, got {head['transaction'] or 'none'}")
    claims: list[dict] = []
    provider = {"npi": "", "practice": ""}
    member: dict = {}
    cur: dict | None = None
    line: dict | None = None
    for s in segs:
        tag = s[0]
        if tag == "NM1" and len(s) > 1 and s[1] == "85":
            provider = {"practice": s[3] if len(s) > 3 else "", "npi": s[9] if len(s) > 9 else ""}
        elif tag == "NM1" and len(s) > 1 and s[1] == "IL":
            member = {"last": s[3].title() if len(s) > 3 else "", "first": s[4].title() if len(s) > 4 else "",
                      "id": s[9] if len(s) > 9 else ""}
        elif tag == "DMG" and member:
            member["dob"] = from_d8(s[2]) if len(s) > 2 else ""
            member["gender"] = s[3] if len(s) > 3 else "U"
        elif tag == "CLM":
            cur = {"pcn": s[1], "charge": to_cents(s[2] if len(s) > 2 else "0"), "provider": dict(provider),
                   "member": dict(member), "diagnoses": [], "lines": [], "serviceDate": ""}
            claims.append(cur)
        elif tag == "HI" and cur is not None:
            cur["diagnoses"] = [_dx(x.split(COMP)[1]) for x in s[1:] if COMP in x]
        elif tag == "SV1" and cur is not None:
            proc = s[1].split(COMP)
            line = {"cpt": proc[1] if len(proc) > 1 else "", "charge": to_cents(s[2] if len(s) > 2 else "0"),
                    "units": int(float(s[4])) if len(s) > 4 and s[4] else 1}
            cur["lines"].append(line)
        elif tag == "DTP" and len(s) > 3 and s[1] == "472" and cur is not None:
            cur["serviceDate"] = from_d8(s[3])
    if not claims:
        raise Problem(400, "X12_INVALID", "The 837 file has no CLM segment")
    return head, claims


def build_999(head: dict, accepted: int, rejected: int, control: int) -> str:
    code = "A" if rejected == 0 else ("P" if accepted else "R")
    body = [f"AK1*HC*{head.get('groupControl') or 1}*005010X222A1",
            f"AK2*837*{head.get('transactionControl') or '0001'}*005010X222A1", f"IK5*{code}",
            f"AK9*{code}*1*1*{1 if accepted else 0}"]
    return envelope(_st("999", 1, "005010X231A1", body), ARCWELL_ID, head.get("sender") or "SUBMITTER", "FA", control, "005010X231A1")


def build_277ca(claims: list[dict], receiver: str, control: int) -> str:
    _, ymd, hm = _now()
    body = [f"BHT*0085*08*{control:06d}*{ymd}*{hm}*TH", "HL*1**20*1", f"NM1*PR*2*ARCWELL HEALTH*****PI*{ARCWELL_PAYER_ID}",
            "HL*2*1*21*1", f"NM1*41*2*{receiver}*****46*{receiver}"]
    hl = 2
    for c in claims:
        hl += 1
        status = "A1:20" if c["status"] != "REJECTED" else "A3:21"
        body += [f"HL*{hl}*2*PT", f"NM1*QC*1*{c['memberLast'].upper()}*{c['memberFirst'].upper()}****MI*{c['memberId']}",
                 f"TRN*2*{c['pcn']}", f"STC*{status}*{ymd}*WQ*{money(c['charge'])}", f"REF*1K*{c['claimId']}"]
    return envelope(_st("277", 1, "005010X214", body), ARCWELL_ID, receiver, "HN", control, "005010X214")


# --- 835 ------------------------------------------------------------------------------------------


def build_835(payment: dict, claims: list[dict], control: int) -> str:
    """payment: {id, npi, practice, amount, trace, date}; claims: the claim events (see claims.py)."""
    body = [f"BPR*I*{money(payment['amount'])}*C*ACH*CCP*01*121000358*DA*0001234567*1330000001**01*011000015*DA*{payment['account']}*{d8(payment['date'])}",
            f"TRN*1*{payment['trace']}*1330000001", f"DTM*405*{d8(payment['date'])}",
            "N1*PR*ARCWELL HEALTH", "N3*PO BOX 509001", "N4*SAN DIEGO*CA*92150", f"PER*BL*PROVIDER SERVICES*TE*8005550188",
            f"N1*PE*{payment['practice'].upper()}*XX*{payment['npi']}", "LX*1"]
    for c in claims:
        status = "1" if c["paid"] > 0 else "4"
        body += [f"CLP*{c['pcn']}*{status}*{money(c['charge'])}*{money(c['paid'])}*{money(c['patientResp'])}*12*{c['claimId']}*11*1",
                 f"NM1*QC*1*{c['memberLast'].upper()}*{c['memberFirst'].upper()}****MI*{c['memberId']}",
                 f"DTM*232*{d8(c['serviceDate'])}"]
        for ln in c["lines"]:
            body.append(f"SVC*HC{COMP}{ln['cpt']}*{money(ln['charge'])}*{money(ln['paid'])}**{ln.get('units', 1)}")
            for adj in ln.get("adjustments", []):
                body.append(f"CAS*{adj['group']}*{adj['carc']}*{money(adj['amount'])}")
    return envelope(_st("835", 1, "005010X221A1", body), ARCWELL_ID, payment["npi"], "HP", control, "005010X221A1")


def parse_835(text: str) -> dict:
    segs = segments(text)
    out = {"payment": {}, "claims": []}
    cur = None
    for s in segs:
        if s[0] == "BPR":
            out["payment"]["amount"] = to_cents(s[2])
            out["payment"]["method"] = s[4]
        elif s[0] == "TRN":
            out["payment"]["trace"] = s[2]
        elif s[0] == "N1" and s[1] == "PE":
            out["payment"]["payee"] = s[2]
            out["payment"]["npi"] = s[4] if len(s) > 4 else ""
        elif s[0] == "CLP":
            cur = {"pcn": s[1], "status": s[2], "charge": to_cents(s[3]), "paid": to_cents(s[4]),
                   "patientResp": to_cents(s[5]) if len(s) > 5 else 0, "claimId": s[7] if len(s) > 7 else "", "lines": []}
            out["claims"].append(cur)
        elif s[0] == "SVC" and cur is not None:
            cur["lines"].append({"cpt": s[1].split(COMP)[1], "charge": to_cents(s[2]), "paid": to_cents(s[3]), "adjustments": []})
        elif s[0] == "CAS" and cur is not None and cur["lines"]:
            cur["lines"][-1]["adjustments"].append({"group": s[1], "carc": s[2], "amount": to_cents(s[3])})
    return out


# --- 270 / 271 ------------------------------------------------------------------------------------


def build_270(member: dict, npi: str, service_code: str, sender: str, control: int = 1) -> str:
    _, ymd, hm = _now()
    body = [f"BHT*0022*13*{control:06d}*{ymd}*{hm}", "HL*1**20*1", f"NM1*PR*2*ARCWELL HEALTH*****PI*{ARCWELL_PAYER_ID}",
            "HL*2*1*21*1", f"NM1*1P*2*PROVIDER*****XX*{npi}", "HL*3*2*22*0", f"TRN*1*{control:06d}*1330000001",
            f"NM1*IL*1*{member['last'].upper()}*{member['first'].upper()}****MI*{member['id']}",
            f"DMG*D8*{d8(member['dob'])}", f"DTP*291*D8*{ymd}", f"EQ*{service_code}"]
    return envelope(_st("270", 1, "005010X279A1", body), sender, ARCWELL_ID, "HS", control, "005010X279A1")


def parse_270(text: str) -> dict:
    segs = segments(text)
    head = interchange(segs)
    if head["transaction"] != "270":
        raise Problem(400, "X12_INVALID", "Expected a 270 transaction")
    q = {"head": head, "npi": "", "member": {}, "serviceCode": "30"}
    for s in segs:
        if s[0] == "NM1" and s[1] == "1P":
            q["npi"] = s[9] if len(s) > 9 else ""
        elif s[0] == "NM1" and s[1] == "IL":
            q["member"] = {"last": s[3].title(), "first": s[4].title() if len(s) > 4 else "", "id": s[9] if len(s) > 9 else ""}
        elif s[0] == "DMG":
            q["member"]["dob"] = from_d8(s[2])
        elif s[0] == "EQ":
            q["serviceCode"] = s[1]
    return q


def build_271(q: dict, result: dict, control: int) -> str:
    _, ymd, hm = _now()
    m = q["member"]
    body = [f"BHT*0022*11*{control:06d}*{ymd}*{hm}", "HL*1**20*1", f"NM1*PR*2*ARCWELL HEALTH*****PI*{ARCWELL_PAYER_ID}",
            "HL*2*1*21*1", f"NM1*1P*2*PROVIDER*****XX*{q['npi']}", "HL*3*2*22*0",
            f"NM1*IL*1*{m.get('last', '').upper()}*{m.get('first', '').upper()}****MI*{m.get('id', '')}"]
    if not result.get("found"):
        body.append("AAA*N**75*C")   # 75: subscriber/insured not found
    else:
        code = q["serviceCode"]
        body.append(f"EB*{'1' if result['active'] else '6'}*IND*{code}**{result.get('planName', '')[:50]}")
        if result["active"]:
            body.append(f"EB*B*IND*{code}*****{money(result.get('copay', 0))}")
            if result.get("visitsRemaining") is not None:
                body.append(f"EB*F*IND*{code}****23**VS*{result['visitsRemaining']}")
        if result.get("termDate"):
            body.append(f"DTP*347*D8*{d8(result['termDate'])}")
    return envelope(_st("271", 1, "005010X279A1", body), ARCWELL_ID, q["head"].get("sender") or "SUBMITTER", "HB", control, "005010X279A1")


# --- 834 ------------------------------------------------------------------------------------------


def build_834(members: list[dict], sender: str, plan_code: str, control: int = 1) -> str:
    _, ymd, hm = _now()
    body = [f"BGN*00*{control:06d}*{ymd}*{hm}****2", f"N1*P5*{sender}*FI*330000002", "N1*IN*ARCWELL HEALTH*FI*330000001"]
    for m in members:
        body += ["INS*Y*18*021*28*A***FT", f"REF*0F*{m['subscriberId']}", f"NM1*IL*1*{m['last'].upper()}*{m['first'].upper()}",
                 f"N3*{m.get('line1', '1 MAIN ST').upper()}", f"N4*{m.get('city', 'SAN DIEGO').upper()}*{m.get('state', 'CA')}*{m.get('zip', '92101')}",
                 f"DMG*D8*{d8(m['dob'])}*{m.get('gender', 'U')}", f"HD*021**HLT*{plan_code}", f"DTP*348*D8*{d8(m.get('effective', ymd[:4] + '-01-01'))}"]
    return envelope(_st("834", 1, "005010X220A1", body), sender, ARCWELL_ID, "BE", control, "005010X220A1")


def parse_834(text: str) -> tuple[dict, list[dict]]:
    segs = segments(text)
    head = interchange(segs)
    if head["transaction"] != "834":
        raise Problem(400, "X12_INVALID", "Expected an 834 transaction")
    out: list[dict] = []
    cur: dict | None = None
    for s in segs:
        if s[0] == "INS":
            cur = {"maintenance": s[3] if len(s) > 3 else "021"}
            out.append(cur)
        elif cur is None:
            continue
        elif s[0] == "REF" and s[1] == "0F":
            cur["subscriberId"] = s[2]
        elif s[0] == "NM1" and s[1] == "IL":
            cur["last"], cur["first"] = s[3].title(), (s[4].title() if len(s) > 4 else "")
        elif s[0] == "N3":
            cur["line1"] = s[1].title()
        elif s[0] == "N4":
            cur["city"], cur["state"], cur["zip"] = s[1].title(), s[2], s[3]
        elif s[0] == "DMG":
            cur["dob"], cur["gender"] = from_d8(s[2]), (s[3] if len(s) > 3 else "U")
        elif s[0] == "HD":
            cur["planCode"] = s[4] if len(s) > 4 else ""
        elif s[0] == "DTP" and s[1] == "348":
            cur["effective"] = from_d8(s[3])
        elif s[0] == "DTP" and s[1] == "349":
            cur["term"] = from_d8(s[3])
    return head, out


def pretty(text: str) -> str:
    """One segment per line, for people to read."""
    return re.sub(r"~\s*", "~\n", text.strip())


def today() -> str:
    return date.today().isoformat()
