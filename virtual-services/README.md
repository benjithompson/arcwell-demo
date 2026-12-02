# Arcwell Health: the virtual services

Owner: Arcwell Quality Engineering. Paths on this page are relative to this folder.

## Short answer

Six BlazeMeter virtual services stand in for the parts that Arcwell tests cannot use: the portal API, and the five
partners (health plans, NPI registry, clearinghouse, bank, clinical-review-service). [build.py](build.py) makes them
from rules and recordings. The same conformance suite passes on the real side and on the virtual services
(measured on 2026-11-24, see [Results](#results)).

## What exists

Account "BlazeMeter SE Demo" (291446), workspace "Ben T" (2194183). Location: BlazeMeter cloud, US East, 1 replica,
HTTPS endpoint. A request that matches no transaction gets `404` `No match Found`. No virtual service keeps state.

| Virtual service | Service id | Virtual service id | Transactions | Stands in for | Answers from | Key in `secrets.properties` |
| --- | --- | --- | --- | --- | --- | --- |
| `arcwell-portal-api` | 449137 | 375016 | 138 | portal-bff, `/arcwell/api/v1` | Recordings of the 5 demo accounts ([recorded/portal-api/](recorded/portal-api/)) | `ARCWELL_PORTAL_API_VS_URL` |
| `arcwell-payer-eligibility` | 449136 | 375015 | 21 | The health plan eligibility systems | Rules | `ARCWELL_PAYER_VS_URL` |
| `arcwell-npi-registry` | 449135 | 375014 | 7 | The CMS NPI registry | Rules | `ARCWELL_NPI_VS_URL` |
| `arcwell-clearinghouse` | 449134 | 375013 | 5 | The EDI clearinghouse | Rules | `ARCWELL_CLEARINGHOUSE_VS_URL` |
| `arcwell-bank-ach` | 449132 | 375011 | 3 | The bank (ACH) | Rules | `ARCWELL_BANK_VS_URL` |
| `arcwell-clinical-review` | 449133 | 375012 | 6 | clinical-review-service (not built yet) | Rules | `ARCWELL_CLINICAL_REVIEW_VS_URL` |

`build.py apply` writes the endpoints into `secrets.properties` (gitignored). No file in the repository has an
endpoint or a key. `bin/env up --arcwell-partners virtual`, `--arcwell-portal-api virtual` and `--arcwell-clinical-review virtual` read them.

| File | Content |
| --- | --- |
| [build.py](build.py) | `record`, `plan`, `apply`, `status`, `stop`, `test`. Standard library only. |
| [transactions.json](transactions.json) | The planned transactions of all six (written by `build.py plan`). |
| [recorded/portal-api/](recorded/portal-api/) | The recorded answers of the portal API, with fixed session tokens. No real token. |
| [conformance/](conformance/) | The consumer contract of the six seams. It runs against any implementation. |

## Commands

The key file is `api-key.json` in the repository root, or the path in `BLAZEMETER_API_KEY`. The script never prints
the key or the endpoints. Add `--only <target>` for one virtual service (`portal-api`, `payer`, `npi`,
`clearinghouse`, `bank`, `clinical-review`).

```sh
GATEWAY_URL=http://localhost:18200 ./build.py record   # record the portal API again (reads only)
./build.py plan                                         # write transactions.json; no BlazeMeter call
./build.py apply                                        # make or update, deploy, write the URLs
./build.py status
./build.py stop                                         # stop them when no environment uses them
uv run --with pytest python build.py test -q            # the conformance suite against the six
```

The real side: run the suite in a container on the network of the environment (`<name>_default`; here the environment `arcwell`).

```sh
docker run --rm --network arcwell_default -v "$PWD/conformance:/conformance:ro" \
  -e PAYER_URL=http://arcwell-partner-sim:8080 -e NPI_URL=http://arcwell-partner-sim:8080 \
  -e CLEARINGHOUSE_URL=http://arcwell-partner-sim:8080 -e BANK_URL=http://arcwell-partner-sim:8080 \
  -e CLINICAL_REVIEW_URL=http://arcwell-partner-sim:8080 -e PORTAL_API_URL=http://gateway:8000 \
  python:3.12-slim sh -c "pip install -q pytest && python -m pytest -q -p no:cacheprovider /conformance"
```

## The rules

The partner rules are the rules of arcwell-partner-sim ([../services/app/partner_sim.py](../services/app/partner_sim.py)).
`X-Scenario` selects a failure, as in the simulator.

| Virtual service | Rule | Scenarios |
| --- | --- | --- |
| Payer | The 3 baseline subscribers answer with their records. The prefix (`SHP`, `BMA`, `CCH`) selects the health plan. Last digit 9 or another prefix: `404`. Last digit 8: coverage ended last month. Other digits: active since January 1. | `payer-slow` (3–5 s), `payer-down` (`503`) |
| NPI registry | The 4 baseline NPIs answer with their records. Any other 10-digit number is a registered practitioner. Anything else: no result. | `npi-not-found` |
| Clearinghouse | 277CA and 835: `202` `QUEUED` with the trading partner of the request. A body without `ST*835` on the 835 route: `400`. The mailbox is always empty. | `clearinghouse-down` |
| Bank | A credit is `ACCEPTED`, settles the next day. Amount 0 or less: `422`. | `bank-reject` (`R03`) |
| Clinical review | Approved for the next 6 visits. Visit 19 or later: denied. G44.209 after visit 10: pended. | `review-deny`, `review-pend`, `review-down` |
| Portal API | Sign-in of the 5 demo accounts (password `demo-password`); each gets a fixed token. The pages of each account are recordings. Eligibility of the 3 baseline members; any other member ID: not found. A claim: approved by rule for an active member, denied for Robert Hayes (CARC 27) and for Northpark (CARC 242). | `portal-api-unavailable` |

## Differences from the real side

| Topic | Real side | Virtual service |
| --- | --- | --- |
| Payer, a new subscriber | The simulator makes a name from the subscriber ID | First name "Jordan"; the last name and the date of birth come from the request |
| Payer, coverage ended | Term date: the last day of last month | The 28th of last month |
| NPI, a number with a wrong check digit | The simulator answers "no result" | A result. provider-service checks the check digit before it asks, so the answer is never used. |
| Bank, settlement date | The next business day | The next day |
| Clinical review, approval text | "Visits n–n+5 approved" | "The next 6 visits are approved" |
| Portal API, data | The live records | The records at the time of `record`. A claim that the virtual service approves is not stored, and the visit count does not change. |
| Portal API, data packs | Members of a data pack can sign in and are eligible | Unknown: not found |

## Results

Measured on 2026-11-24.

| Target | Result |
| --- | --- |
| The six virtual services, `build.py test` | 46 passed in 16 s |
| arcwell-partner-sim and the real portal API (before the demo had its own environment) | 44 passed, 2 skipped (the claim submission, which changes data, and a scenario of the virtual service only) in 5 s |
| The 13 Arcwell API tests ([../tests/api/](../tests/api/)) with `--arcwell-partners virtual` | 13 passed in 1.5 s. A new subscriber got the first name "Jordan": the payer virtual service answered. |
| The portal suite through the gateway with `--arcwell-portal-api virtual` | 16 passed. In a browser, Maria's home page and a claim for Daniel Kim worked. |

## Cost

A running virtual service uses the SV allowance of the account. The six are left `RUNNING`. Stop them with
`./build.py stop` when no environment uses them, or in Demo Control (Admin console → Arcwell
Health → Services). They keep no state, so a stop loses nothing.
