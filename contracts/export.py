"""Write the OpenAPI contracts of the Arcwell seams from the code, so the BlazeMeter virtual services and the
services cannot drift apart. Run it after a change to portal.py or partner_sim.py:

    cd demos/arcwell/services && python3 ../contracts/export.py
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "services"))
os.environ.setdefault("SERVICE", "export")

from app import partner_sim, portal  # noqa: E402

for name, app, title, desc in [
    ("portal-api", portal.app, "Arcwell portal API", "The API of portal-bff under /arcwell/api/v1. Virtual service: arcwell-portal-api."),
    ("partners", partner_sim.app, "Arcwell partners", "Health plan eligibility, NPI registry, clearinghouse, bank ACH and clinical-review-service, "
     "as arcwell-partner-sim answers them. Virtual services: arcwell-payer-eligibility, arcwell-npi-registry, "
     "arcwell-clearinghouse, arcwell-bank-ach, arcwell-clinical-review."),
]:
    spec = app.openapi()
    spec["info"].update(title=title, description=desc)
    if name == "portal-api":
        spec["paths"] = {k: v for k, v in spec["paths"].items() if k.startswith("/arcwell/api/")}
    out = HERE / f"{name}.openapi.json"
    out.write_text(json.dumps(spec, indent=2) + "\n")
    print(f"{out.name}: {len(spec['paths'])} paths")
