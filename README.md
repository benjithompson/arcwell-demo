# Arcwell Health: the second demo

Arcwell Health is a fictional **specialty health benefits** company. Health plans pay Arcwell to run their
chiropractic, physical therapy, acupuncture, massage and fitness benefits: the practitioner network, eligibility,
claims (EDI), medical necessity review and the payments to the practitioners. The demo shows where Perfecto,
BlazeMeter (performance, Test Data, Service Virtualization) and Delphix remove the blockers of that business, in the
same way as the DriveLink demo.

Arcwell runs **inside a DriveLink environment**. It adds 6 small containers and uses the gateway, Postgres and Kafka
that are already there, with its own routes, databases and topics.

Demo Control manages it from [demo.json](demo.json) (on or off, 3 seams, 6 virtual services, API tests, EDI batch,
data packs, Perfecto links) and [control/](control/) (the diagram and the page module). Arcwell has no server plug-in.

Every member, practitioner, claim, NPI and payment is synthetic. No name, address or identifier comes from a real
person or a real company.

## The business and its testing problems

| Problem in the customer's world | Why tests fail or wait | Product |
| --- | --- | --- |
| Many members are 65 or older and use the member portal on a tablet or a phone. Clinic staff use the provider portal in any browser. | Scripted UI tests break on every redesign; the device and browser matrix is large. | **Perfecto**: plain-language AI tests on real devices and browsers. |
| Claims arrive in bursts: clearinghouses send large 837P batches on Monday mornings and after holidays; January resets every benefit; eligibility checks peak when clinics open. | Nobody knows the throughput of claim intake and adjudication before the peak. | **BlazeMeter performance**: EDI batches and portal journeys under load; API Monitoring of eligibility. |
| Production data is PHI (HIPAA). A claim test needs linked records: an eligible member, a plan with visits left, an in-network practitioner and a valid 837P file. | Testers wait for data, or share and break each other's records. | **BlazeMeter Test Data**: synthetic, linked data packs, one per test. |
| Some tests need production volume and production edge cases. | Copies of production are slow, large and full of PHI. | **Perforce Delphix** (not built in this demo): masked, virtual copies of the production databases. |
| More than 70 health plans each run an eligibility system; the clearinghouse test mode takes hours per file; the bank has no test environment; the clinical review service is not built yet. | Each partner needs the same test data at the same time, or the test cannot run. | **BlazeMeter Service Virtualization**: a virtual service answers by rule for any synthetic member. |

## The parts

| Part | Owner | What it does | Code |
| --- | --- | --- | --- |
| Member portal and provider portal | Digital | One web app with two sign-ins: benefits and visits left, find care, claims and explanation of benefits, fitness program; eligibility, claim submission with the adjudication steps, payments and the 835 | [portal/](portal/) |
| portal-bff | Digital | Serves the portal and joins the service calls for it (`/arcwell/api/v1`) | [services/app/portal.py](services/app/portal.py) |
| member-service | Eligibility | Members, plans, visit accumulators, real-time eligibility with the health plan, 270/271, 834 enrollment, test data packs | [services/app/member.py](services/app/member.py) |
| provider-service | Network | Practitioner network, credentialing against the NPI registry, fitness centers | [services/app/provider.py](services/app/provider.py) |
| claims-service | Claims | 837P intake, adjudication, clinical review after visit 6, 999 and 277CA, the event `arcwell.claims.adjudicated` | [services/app/claims.py](services/app/claims.py) |
| payments-service | Payments | Reads the claim events, pays practitioners by ACH every 90 s, builds the 835 remittance advice | [services/app/payments.py](services/app/payments.py) |
| arcwell-partner-sim | Quality Engineering | Local stand-in for the health plans, the NPI registry, the clearinghouse, the bank, and clinical-review-service | [services/app/partner_sim.py](services/app/partner_sim.py) |
| X12 module | Claims | 837P, 999, 277CA, 835, 270/271, 834 (the subset that the flows use) | [services/app/x12.py](services/app/x12.py) |
| Gateway routes | Arcwell teams | `/arcwell`, `/arcwell/api`, `/arcwell/edi/837`, `/arcwell/edi/270`, `/arcwell/edi/834`, `/arcwell/qe/test-data` (only when Arcwell is on) | [gateway.yml](gateway.yml) |
| Compose overlay | Platform | The 6 containers and the database setup | [compose.arcwell.yml](../../platform/environments/compose.arcwell.yml) |

### What it shares with DriveLink, and what it costs

| Resource | Arcwell adds | Shared with DriveLink |
| --- | --- | --- |
| Containers | 6 (one image, `SERVICE` selects the service) and a one-shot database setup | Gateway, Postgres, Kafka, the network |
| Memory | About 277 MiB for the 6 containers (measured with `docker stats`, idle) | — |
| Disk | One image of 176 MB (measured). It uses the same base and Python layers as the DriveLink Python services. | — |
| Data | 4 databases: `arcwell_member`, `arcwell_network`, `arcwell_claims`, `arcwell_payments` | The Postgres container and volume |
| Events | Topic `arcwell.claims.adjudicated` | The Kafka container |

### Adjudication, in order

1. The practitioner is in the network (provider-service). Else: denied, CARC 242.
2. The CPT codes are valid for the type of care. Else: denied, CARC 16.
3. The member is eligible on the date of service (member-service, which can ask the health plan). Else: CARC 31 or 27.
4. The member has visits left this year. Else: denied, CARC 119.
5. After visit 6: medical necessity review by clinical-review-service. Denied: CARC 50. No answer: the claim waits (`PENDED_REVIEW`).
6. Price with the fee schedule (CO-45 for the amount above it), then the copay (PR-3). The claim is payable.

## Run it

```sh
platform/bin/env up --name drivelink --arcwell on      # adds Arcwell to the environment "drivelink"
platform/bin/env up --name drivelink --arcwell off     # removes the 6 containers; the databases stay
```

Or use Demo Control: select the app **Arcwell Health** in the Menu, then **Admin console → Test environments → Turn on**.

| Address | What |
| --- | --- |
| `http://localhost:<gateway port>/arcwell/` | The portal |
| `POST /arcwell/edi/837`, `/arcwell/edi/270`, `/arcwell/edi/834` | EDI, `Content-Type: text/plain` |
| `POST /arcwell/qe/test-data/v1/packs` | Test data packs; header `X-Test-Data-Key` (`platform/bin/env key --name <env>`) |

Accounts (password `demo-password` for all):

| Account | Use |
| --- | --- |
| `maria.delgado@member.arcwell.test` | Member, Medicare Advantage, fitness program, 5 chiropractic visits used at the start |
| `daniel.kim@member.arcwell.test` | Member, commercial PPO |
| `robert.hayes@member.arcwell.test` | Member, coverage ended on 2026-06-30 |
| `frontdesk@harborview.provider.arcwell.test` | Practitioner in network (chiropractic) |
| `admin@northpark.provider.arcwell.test` | Practitioner out of network |

## Demo script (about 10 minutes)

1. **The diagram.** Demo Control, demo **Arcwell Health**, view **Architecture**. Point at the shared gateway,
   Postgres and Kafka: a second product on the same platform. Switch to **Layers** and select each **Show** button.
2. **The member.** Sign in as Maria Delgado. Show the visits left, the fitness center and an explanation of benefits.
3. **The clinic.** Sign in as Harborview. Check the eligibility of `AW100000103` (Hayes, 1971-01-27): not eligible,
   and the source line says the health plan answered in real time. Submit a claim for Maria: the decision shows
   each step, and the visit after 6 goes to clinical-review-service, which is not built yet.
4. **Test data.** Admin console → Run tests → Make a data pack → `near-visit-limit`. Sign in as the new member, or
   submit a claim for it: the last visit of the year passes, the next one is denied with CARC 119.
5. **EDI at volume.** Admin console → Run tests → EDI claims batch → 100. The log shows the 999, the 277CA delivery and
   the time per claim. Within 90 s, Harborview's **Payments** page shows a new ACH payment with its 835.

## Service virtualization

The six Arcwell virtual services run in BlazeMeter, workspace "Ben T". [virtual-services/](virtual-services/README.md)
has the ids, the rules, the differences from the real side and the measured results.

| Virtual service | Stands in for | Seam | Key in `secrets.properties` |
| --- | --- | --- | --- |
| `arcwell-portal-api` | The portal API (`/arcwell/api`) | `--arcwell-portal-api virtual` | `ARCWELL_PORTAL_API_VS_URL` |
| `arcwell-payer-eligibility` | The health plan eligibility systems | `--arcwell-partners virtual` | `ARCWELL_PAYER_VS_URL` |
| `arcwell-npi-registry` | The CMS NPI registry | same | `ARCWELL_NPI_VS_URL` |
| `arcwell-clearinghouse` | The clearinghouse | same | `ARCWELL_CLEARINGHOUSE_VS_URL` |
| `arcwell-bank-ach` | The bank | same | `ARCWELL_BANK_VS_URL` |
| `arcwell-clinical-review` | clinical-review-service (not built) | `--arcwell-clinical-review virtual` | `ARCWELL_CLINICAL_REVIEW_VS_URL` |

```sh
platform/bin/env up --name drivelink --arcwell-partners virtual      # the services call the partner virtual services
platform/bin/env up --name drivelink --arcwell-portal-api virtual    # /arcwell/api goes to arcwell-portal-api
platform/bin/env up --name drivelink --arcwell-clinical-review virtual   # clinical-review-service is arcwell-clinical-review
```

Or use Demo Control: app **Arcwell Health**, **Admin console → Virtual services**. After a change to `portal.py` or
`partner_sim.py`, write the contracts again (`cd services && python3 ../contracts/export.py`), record the portal API
again and apply (`virtual-services/build.py record`, then `apply`).

## Tests

| Test | Where | Status |
| --- | --- | --- |
| API tests (13) | [tests/api/](tests/api/) · `GATEWAY_URL=… TEST_DATA_KEY=… uv run --with pytest --with httpx pytest demos/arcwell/tests/api` | Pass (measured, 0.6 s). Also pass with the partner virtual services (measured, 1.5 s). |
| Conformance of the seams (46) | [virtual-services/conformance/](virtual-services/conformance/) | Pass on the virtual services and on the real side (measured) |
| EDI batch | [tests/tools/edi_batch.py](tests/tools/edi_batch.py) | 25 claims in 0.3–0.4 s through the gateway (measured on this machine) |
| Data pack | [tests/tools/pack.py](tests/tools/pack.py) | Works (measured) |
| Claims surge load test | [tests/performance/](tests/performance/claims-surge.yml) · BlazeMeter test `arcwell-claims-surge` (16086137), project "Arcwell Health" (2618695) | Created. A local Taurus run at 3 users passed (measured: 38 samples, 0 errors). Not run in BlazeMeter yet. |
| Perfecto AI scenarios | [tests/perfecto/scenarios.md](tests/perfecto/scenarios.md) · Autonomous Testing application 466 | Created: 3 scenarios, suites "Arcwell Health – Core" (781) and "Arcwell Health – Smoke" (782). Not run yet. |
| Sample EDI files | [edi/](edi/) | 837P, 270 and 835 examples |

### Claims surge load test in BlazeMeter

[tests/performance/bzm.py](tests/performance/bzm.py) makes and updates the test. The default target is the
environment `drivelink` through the private location "bzm-usage-audit-kind": the engine pod reaches the gateway at
`172.26.0.1:18080`, so no tunnel is necessary and the dev secrets are acceptable.

```sh
demos/arcwell/tests/performance/bzm.py status
demos/arcwell/tests/performance/bzm.py upload      # after a change to claims-surge.yml or to the target
demos/arcwell/tests/performance/bzm.py run         # uses BlazeMeter engine time: 25 users, 5 minutes
```

The main file in BlazeMeter holds the test data key of the target environment. Every member of the workspace can read
it. Use a demo environment only. The gateway limits each client IP to 1200 requests per minute; one engine sends
about 450 per minute at full load (inferred from the think times).

### Perfecto AI suite

Application "Arcwell Health portal" (466) in Autonomous Testing, environment "Arcwell portal – Chrome desktop" (639,
Chrome on Windows 11). The browser must reach the portal, so step 1 of each scenario opens the public tunnel of
`drivelink-vs`, where Arcwell is on (random secrets; `env expose` refuses dev secrets). When the tunnel host changes,
edit step 1 of scenarios 2412, 2413 and 2414 and the URL of environment 639.

## Not in this demo

- **Delphix** is in the story and on the diagram (dashed), not in the environment.
- **Isolated parts**: no Arcwell part runs alone yet. claims-service is the first candidate; it also needs virtual services for member-service and provider-service.
- **Authentication of trading partners** on the EDI routes: the gateway accepts any sender. A real system checks the ISA sender ID and a partner credential.
- **X12 validation**: the X12 module reads and writes the segments that the flows use. It is not a complete 5010 validator.
