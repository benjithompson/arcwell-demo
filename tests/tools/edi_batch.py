"""Send one 837P batch through the gateway, the way a clearinghouse does, and report the acknowledgment.

It makes an edi-batch data pack (synthetic members and an 837P file with one claim each), posts the file to
/arcwell/edi/837, and prints the 999 result, the claim outcomes and the time (measured on this machine).

    GATEWAY_URL=http://localhost:18080 TEST_DATA_KEY=... python3 demos/arcwell/tests/tools/edi_batch.py --claims 25
"""
import argparse
import collections
import time

from _http import call, make_pack

ap = argparse.ArgumentParser()
ap.add_argument("--claims", type=int, default=25)
a = ap.parse_args()

t0 = time.monotonic()
pack = make_pack("edi-batch", a.claims)
t1 = time.monotonic()
print(f"Test data: pack {pack['packId']} with {len(pack['members'])} synthetic members and one 837P file ({t1 - t0:.1f} s)")
code, r = call("POST", "/arcwell/edi/837", text=pack["x12_837"], timeout=600)
t2 = time.monotonic()
if code != 200:
    raise SystemExit(f"The 837 upload failed: HTTP {code} {r}")
print(f"837P upload: HTTP {code} in {t2 - t1:.1f} s · file {r['fileId']} · {r['claims']} claims · {(t2 - t1) / max(1, r['claims']) * 1000:.0f} ms per claim")
ak9 = next((s for s in r["ack999"].split("~") if s.startswith("AK9")), "")
print(f"999 acknowledgment: {ak9}  (A = accepted, P = partly, R = rejected)")
print(f"277CA to the clearinghouse: {'delivered' if r['ack277caDelivered'] else 'NOT delivered'}")
by = collections.Counter(x["status"] for x in r["results"])
print("Adjudication: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
paid = sum(x.get("paid") or 0 for x in r["results"])
print(f"Plan pays ${paid / 100:,.2f} in the next payment cycle (payments-service, every 90 s)")
for x in r["results"][:5]:
    print(f"  PCN {x['pcn']} → {x.get('claimId') or '-'} {x['status']}")
raise SystemExit(0 if r["rejected"] == 0 else 1)
