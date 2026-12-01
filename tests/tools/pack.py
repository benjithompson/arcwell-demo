"""Make an Arcwell test data pack through the gateway and print its manifest.

    GATEWAY_URL=http://localhost:18080 TEST_DATA_KEY=... python3 demos/arcwell/tests/tools/pack.py near-visit-limit --count 2
"""
import argparse

from _http import make_pack

ap = argparse.ArgumentParser()
ap.add_argument("template")
ap.add_argument("--count", type=int, default=1)
a = ap.parse_args()
p = make_pack(a.template, a.count)
print(f"Pack {p['packId']} · {p['template']} · {len(p['members'])} record(s)")
print(p["notes"])
for m in p["members"][:20]:
    who = f"{m.get('firstName', '')} {m.get('lastName', '')}".strip()
    ids = m.get("memberId") or f"subscriber {m.get('subscriberId')}"
    login = f" · sign in: {m['email']} / {m['password']}" if m.get("email") else ""
    print(f"  {ids:<16} {who:<24} born {m.get('dateOfBirth', '')}{login}")
if len(p["members"]) > 20:
    print(f"  … and {len(p['members']) - 20} more")
if p.get("x12_837"):
    print(f"837P file: {p['x12_837'].count('CLM*')} claims, {len(p['x12_837'])} bytes")
