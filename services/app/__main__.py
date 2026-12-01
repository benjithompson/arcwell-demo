"""Start one Arcwell service: SERVICE=member|provider|claims|payments|portal|partner-sim python -m app"""

import os
import sys

import uvicorn

APPS = {"member": "app.member:app", "provider": "app.provider:app", "claims": "app.claims:app",
        "payments": "app.payments:app", "portal": "app.portal:app", "partner-sim": "app.partner_sim:app"}


def main() -> None:
    name = os.environ.get("SERVICE", "")
    if name not in APPS:
        sys.exit(f"SERVICE must be one of: {', '.join(APPS)} (got {name!r})")
    uvicorn.run(APPS[name], host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), log_level="warning",
                access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
