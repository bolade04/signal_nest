# SignalNest

AI marketing-intelligence ("AI Scout") platform. SignalNest turns public market
signals into **explainable, scored opportunities** for a business — separating what
was *observed* from what the AI *inferred*, and never recommending action it cannot
justify.

This repository contains the SignalNest product foundation: **Phase 1 (foundation)**,
**Phase 2 (scouting → explainable opportunities)** and the Phase 3–4 tranches recorded
under [`docs/verification/`](docs/verification/). The current track is **Project Phase 6**
— production and pilot readiness for this foundation — in
[`docs/project-phase-6-plan.md`](docs/project-phase-6-plan.md). The Phase 5A–5E
guided-action product work (creative generation, approvals, analytics, live integrations,
billing) is specified in [`docs/project-phase-5-plan.md`](docs/project-phase-5-plan.md)
and is **excluded from Phase 6** by resolved operator decision `P6-D01`.

## Architecture at a glance

```
apps/
  web/   React 18 + TS + Vite + React Router + TanStack Query + RHF/Zod + Tailwind + Radix
  api/   FastAPI modular monolith (Python 3.12) — DB, migrations, domain logic,
         pure scoring/geo/claims engines, REST, auth, in-process jobs
packages/  shared TS types (generated from OpenAPI), config
scripts/   dev bootstrap, migrate, seed, gen-types, run-api, run-tests-api
docs/      architecture, testing, acceptance report, phase-3 plan
infra/     docker-compose (postgres+pgvector, redis) for full mode
```

- **Backend is authoritative.** All business rules — scoring, tenant isolation,
  RBAC, geo-relevance — live in `apps/api`. The frontend never re-implements them; it
  calls the API through a typed client generated from the OpenAPI schema.
- **Dual-mode infra.** Default is zero-dependency: SQLite + in-process queue +
  in-memory cache + local-file storage + numpy vector search. Full mode (Postgres +
  pgvector + Redis + S3) is selected via `APP_MODE=full` behind adapter interfaces.
- **LLM is mock-first.** A deterministic offline mock provider is the default;
  OpenAI/Anthropic adapters sit behind env with identical response contracts.

The API exposes **106 operations across 85 paths** (measured from `apps/api/openapi.json`
at `2aa683d0`, 2026-10-03). See the live OpenAPI docs at
`/api/v1/docs` when the server is running, or the committed
[`apps/api/openapi.json`](apps/api/openapi.json).

## Prerequisites

- Node 20 / npm 10 (pinned in root `package.json` `engines`)
- Python 3.12

## Quickstart (zero-dependency local mode)

```bash
npm run bootstrap      # install JS deps + create apps/api/.venv + install the API
npm run demo:setup     # migrate the SQLite schema + seed demo data
npm run dev            # start FastAPI (http://127.0.0.1:8000) + worker + web (http://localhost:5173)
```

`npm run dev` starts all three local processes: the Vite frontend
(http://localhost:5173), the FastAPI backend (http://127.0.0.1:8000, with API docs at
http://127.0.0.1:8000/api/v1/docs), and the durable job worker that executes
background work such as scout runs. Ctrl-C stops all three, and if any one of them
exits the others are stopped too. Then open http://localhost:5173 and sign in with the
seeded demo account:

- **Email:** `demo@signalnest.dev`
- **Password:** `demo1234`

The demo data models one organization → one workspace → one brand → **four
independent city locations** (Dallas TX, London UK, Lagos NG, Nairobi KE), each with
its own scout request and scored opportunities, demonstrating strict per-location
isolation and geo accuracy.

## Common commands

| Command | What it does |
| --- | --- |
| `npm run bootstrap` | Install JS deps + create/refresh the API virtualenv |
| `npm run dev` | Run API + durable worker + web together (Ctrl-C stops all three) |
| `npm run dev:web` / `npm run dev:api` | Run one side only |
| `npm run worker` | Run a durable job worker on its own (or a second one) |
| `npm run migrate` | Apply Alembic migrations (SQLite by default) |
| `npm run seed` | Seed idempotent demo data (`-- --reset` to rebuild) |
| `npm run demo:setup` | Migrate + seed in one step |
| `npm run gen:types` | Regenerate `openapi.json` + the typed web client |
| `npm test` | Frontend test suite (Vitest + Testing Library) |
| `npm run test:api` | Backend test suite (pytest) |
| `npm run lint` / `npm run type-check` | Web lint (0 warnings) / strict tsc |
| `npm run build` | Production web build |
| `npm run smoke` | Start the API, run the HTTP isolation smoke test, stop it |

## Testing

- **Frontend:** 20 tests (Vitest + React Testing Library + MSW) covering the app
  shell, auth, onboarding, campaign context, scout requests, locations, the
  opportunity feed/detail, and the Settings runtime-status panel (coarse summary for
  every user, operator-only infrastructure detail) — including tests that prove
  Dallas/London/Lagos/Nairobi never leak across locations.
- **Backend:** the pytest suite (the authoritative count is CI's `Backend quality` job) — pure-engine unit tests for relevance, opportunity
  and confidence scoring, the noise gate, validation, the decision engine, the
  geography engine, and claim safety; the Phase 3A runtime-foundation and 3A.2 hardening
  unit tests (production-stack enforcement, secret-free errors, bounded readiness probes,
  capability registry, versioned job contracts, tenant execution context); plus
  integration tests that drive the real FastAPI app to prove auth enforcement,
  per-location isolation, operator-gated runtime introspection, and the system
  health/readiness endpoints over HTTP.

**Continuous integration.** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs
six required checks — **Frontend quality**, **Backend quality**, **Migrations and API contract**,
**Integration smoke**, **Container build and security** and **Revision reader (unit, IaC
contract, in-image)** — all six required by the `main` ruleset (observed 2026-10-03) — on pull requests to `main`, pushes to `feature/**`
and manual dispatch; *(from the milestone-policy change, #274)* a push to `main` runs the short **Main short check** and the full suite runs
on each completed milestone's exact `main` commit ([milestone-based post-merge CI](docs/operations/milestone-ci-policy.md)). CI runs entirely in zero-dependency local mode (SQLite, in-process
adapters, fixture connectors, mock LLM); **no Docker, PostgreSQL, Redis or paid API keys
are required.**

See [`docs/testing.md`](docs/testing.md) for the full strategy (including how to run each
CI gate locally) and [`docs/acceptance-report.md`](docs/acceptance-report.md) for the
Phase 1–2 acceptance checklist and known limitations.

## Full mode (optional)

```bash
docker compose -f infra/docker-compose.yml up -d   # postgres+pgvector, redis
APP_MODE=full npm run migrate && APP_MODE=full npm run dev
```
