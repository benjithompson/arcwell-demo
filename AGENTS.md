# Arcwell Health: agent guide

Arcwell Health is one demo of Demo Control. This repository is **independent**: it holds the whole demo (its stack, its
tests, its diagram) and names no other demo. Demo Control (the demo-control repository, next to this one) runs it.

## The contract

`demo.json` is the manifest of this demo. It follows the contract of Demo Control: read `AGENTS.md` of demo-control
(`$DEMO_CONTROL_DIR/AGENTS.md`, else `../demo-control/AGENTS.md`) before you change the manifest, the stack or `control/`. A setting that
every demo can have goes in a standard section of the manifest, never in `control/`. Every change ends with:

```
bin/env check arcwell        # done when it reports "contract ok"
```

## Where things live

| Path | What |
| --- | --- |
| `demo.json` | The manifest: environment, data pack templates, 3 seams, 6 virtual services, accounts, tests, BlazeMeter, Perfecto, the pipeline |
| `compose.yml`, `gateway/`, `services/`, `infra/`, `portal/` | The stack of one environment: the nginx gateway, 6 services, the partner stand-in, Postgres, Kafka |
| `tests/api`, `tests/tools`, `tests/performance`, `tests/perfecto` | The API tests, the data pack and EDI tools, the BlazeMeter script, the Perfecto scenarios |
| `virtual-services/` | The virtual services (`build.py`) and their conformance suites |
| `control/` | The diagram and the page module |
| `secrets.properties` | Gitignored: the `ARCWELL_*_VS_URL` keys |

The pipeline of this demo is `.github/workflows/arcwell-tests.yml` in demo-control: it builds the stack in a runner.

## Rules of this demo

- Synthetic data only. Reset in Demo Control, never inside a Perfecto scenario.
- The gateway holds a random test data key: keep `map_hash_bucket_size` in `gateway/render.sh`.
