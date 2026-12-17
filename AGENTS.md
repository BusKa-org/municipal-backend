# AGENTS.md

Instructions for AI coding agents working in this repository. Read this first;
follow links for anything deeper rather than expecting it duplicated here.

## What this is

BusKá backend: a Flask API managing routes, trips, students, drivers and
vehicles for municipal school transport. Multi-tenant by `Prefeitura`
(municipality). Full architecture, layering, and domain model:
[`docs/architecture.md`](docs/architecture.md).

Stack: Flask + Flask-RESTX, PostgreSQL + PostGIS, SQLAlchemy + GeoAlchemy2,
Marshmallow, Flask-JWT-Extended, `uv` as the package manager.

## Running things

```bash
make install         # install dependencies (uv)
make run              # run the dev server, port 5000 (also brings up the db container)
make db-create        # create the db + apply Alembic migrations
make seed             # populate it with seed data (seed.py)
uv run pytest -m "not e2e" -q   # unit + integration tests (the pre-push hook adds --testmon: only affected tests)
uv run pytest -m e2e            # e2e tests, needs the full stack up
pre-commit run --all-files      # lint + format (commit stage)
pre-commit run --hook-stage pre-push --all-files  # pytest (push stage)
```

Run `make help` for the full target list — the Makefile has grown past what's
listed above (migrations, docker targets, etc.).

Integration and e2e tests need Postgres/PostGIS reachable (`make db-up`, or
`make run` if already configured). If `pytest` fails in the pre-push hook with a
connection error, that is almost always a missing local database, not a code
problem.

Full local setup options: [`README.md`](README.md).

## Conventions that are enforced, not just suggested

- **Commit messages and PR titles must be Conventional Commits**
  (`feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert: ...`,
  header ≤ 100 chars). Enforced by the `conventional-pre-commit` hook locally
  and by `commitlint`/`action-semantic-pull-request` in CI. A commit that
  violates this will be rejected before it reaches GitHub.
- **Pre-commit runs on every commit**: `black`, `ruff --fix`, `mypy`
  (excludes `migrations/` and `tests/`). `pytest -m "not e2e" --testmon` runs
  once at `git push`, only the tests affected by the change, and skips pushes
  that touch only docs (pre-push hook; `pre-commit install` installs both — clones set
  up before this change must re-run `pre-commit install` to get it). It tests
  the working tree, so commit or stash local edits before pushing. Don't
  disable or skip a hook to get a commit through; fix what it flagged.
- **Service layer owns business logic and authorization checks.** Controllers
  parse/validate/serialize only; models are data structure only. See
  "Architecture Pattern" in [`docs/architecture.md`](docs/architecture.md).
- **Raise typed exceptions from `buska_core.exceptions`**
  (`NotFoundError`, `ValidationError`, `ForbiddenError`, `UnauthorizedError`,
  `ConflictError`, `RateLimitError`), not raw `Exception` or a bare error
  dict — the handlers registered by `buska_core.error_handlers` map these to
  the right HTTP status; anything else falls through to a generic 500.
- **Shared plumbing comes from [buska-core](https://github.com/BusKa-org/buska-core)**
  (pinned in `.buska-core-version`, wheel fetched into `vendor/` by
  `make fetch-buska-core`): exceptions, `transactional(db.session)`,
  validation, geo, e-mail, logging, security headers, app bootstrap,
  scheduler wiring, auth mechanics, OSRM routing, model mixins and the pytest plugin.
  Keep only municipal-specific code here; generic fixes go to buska-core.

## Comments

- Only comment what is strictly needed, and write it in English.
- Comment the *why* the code cannot show: a rationale, a trade-off, a gotcha,
  a lock order. Never restate what the code does.
- Keep comments short: one or two lines. Long design reasoning belongs in the
  module docstring or in `docs/`, not spread across inline comments.
- Keep requirement references (`RF-xx`, LGPD, RFCs) when they explain a rule.
- No commented-out code; git history keeps it.
- Docstrings on Flask-RESTX `Resource` methods become Swagger summaries, which
  users see: write them in pt-BR and keep them to one line. Every other
  docstring is in English.
- User-facing strings (error messages, e-mails, notification texts, Swagger
  `description=` texts) stay in pt-BR. The English rule covers comments and
  docstrings only. Domain identifiers (`viagem`, `aluno`, ...) keep their
  Portuguese names.
- A known limitation gets a marker in the form
  `# shortcut: <the limit>, <when to upgrade>`.
- Controllers keep the two standard section comments above their
  declarations: `# API contracts (Swagger documentation)` and
  `# Validation schemas (Marshmallow)`.

## Writing PR descriptions

Written for a reviewer with no chat context — a brief for someone deciding
whether to approve, not a changelog of what you did. Four sections, in this
order, every time:

- **Context** — why this PR exists, 1-3 sentences. Link the plan/issue item
  it closes (`REFACTOR_PLAN.md` item, an ADR, etc.) when there is one. If
  stacked on another PR, say which one, and which commit in the branch is
  actually new vs. already merged elsewhere.
- **What changed** — bullets, one per file/concern, not a paragraph. A table
  beats prose for before/after numbers (query counts, line counts, test
  counts).
- **Why** — the reasoning the diff alone can't show: why this approach
  over an alternative, what trade-off was accepted, what was deliberately
  left out and why.
- **How to test** — what ran (`pytest`, `mypy`, etc.) and what it proves. If
  there's a mutation check (break the fix on purpose, confirm the right test
  catches it), name what was broken and which test failed — this is the
  strongest signal of a real fix versus a coincidental pass.

A sentence running past ~3 lines is a sign it should be a bullet or a table
row instead. `.github/PULL_REQUEST_TEMPLATE.md` has the skeleton.

## Language

Audience decides the language, not topic:

- **Dev-facing content is English**: code comments, docstrings, this file,
  `docs/architecture.md`, commit messages, PR titles/bodies. `README.md` is
  dev-facing too (setup instructions) and should eventually move to English,
  though it isn't yet — don't block on retranslating it.
- **User/client-facing content is Portuguese**: anything an `Aluno`,
  guardian, or `Gestor` actually sees — API validation/error messages,
  email templates (guardian consent, password reset), anything surfaced
  through the frontend.
- **Exception**: domain vocabulary (`Aluno`, `Rota`, `Viagem`, `Prefeitura`,
  `HorarioRota`, ...) stays Portuguese everywhere, including in dev-facing
  code and comments — it's the team's actual business vocabulary, not a
  translation task.

Applies going forward to new/edited code; not a mandate to retranslate
existing comments/docstrings on sight just because you're nearby.

## Where to look for more

| Question | Look here |
|---|---|
| How is the app structured / layered? | [`docs/architecture.md`](docs/architecture.md) |
| Why was a non-obvious decision made? | [`docs/adr/`](docs/adr/README.md) — check the index before assuming something is undocumented |
| What does an endpoint accept/return? | [`docs/openapi.json`](docs/openapi.json) (generated by `make docs-openapi`) or the running Swagger UI at `/docs`. Cross-cutting rules (rate limits, error body): [`docs/api_contracts.md`](docs/api_contracts.md) |
| How does the load-testing harness work? | [`docs/adr/0001-tiered-load-testing-harness.md`](docs/adr/0001-tiered-load-testing-harness.md), [`loadtest/README.md`](loadtest/README.md) |
| CI pipeline details | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |

Cursor-specific, glob-scoped conventions live in `.cursor/rules/`; this file
stays tool-agnostic on purpose so any agent reads the same source of truth.

## Before opening a PR

- [ ] `pre-commit run --all-files` and
      `pre-commit run --hook-stage pre-push --all-files` pass
- [ ] Commit message(s) and PR title are Conventional Commits
- [ ] New/changed endpoints: run `make docs-openapi` and commit
      `docs/openapi.json`; cross-cutting rules go in `docs/api_contracts.md`
- [ ] A non-obvious decision (chose X over Y, accepted a known trade-off) gets
      an ADR in `docs/adr/`, not just a commit message
- [ ] PR description follows `.github/PULL_REQUEST_TEMPLATE.md` (Context /
      What changed / Why / How to test)
