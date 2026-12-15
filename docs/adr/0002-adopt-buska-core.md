# ADR 0002: Adopt buska-core v0.3.0 for the shared plumbing

Status: Accepted
Date: 2026-12-05

> Update: adopted at v0.3.0; the current pin is in `.buska-core-version`
> (v0.4.2 as of 2026-12-15).

## Context

municipal-backend and corporate-backend kept separate copies of the same
plumbing: exceptions, error handlers, transactions, validation, e-mail,
logging, security headers, app bootstrap, scheduler wiring, auth mechanics,
model columns and test helpers. Fixes landed in one copy and not the other.
[buska-core](https://github.com/BusKa-org/buska-core) v0.3.0 now holds one copy
of all of that.

## Decision

municipal-backend imports those pieces from buska-core and keeps only what is
municipal: routes, trips, boarding, invites, notification fan-out, the job list,
e-mail templates, the guardian-consent login rule, and the concrete models
(tables, tenant FK, role/status enums), now built on buska-core's mixins.

buska-core is not on a package index. The version is pinned in
`.buska-core-version`; `make fetch-buska-core` (local) and the shared
`fetch-buska-core` action (CI) download the release wheel into `vendor/`, and
`[tool.uv.sources]` points at that file.

## Trade-offs accepted

- **Open password-reset links stop working.** buska-core stores only the
  SHA-256 of a reset token. The migration deletes the plaintext rows instead of
  converting them (a plaintext token cannot be hashed back from the link the
  user already has, and keeping both columns would keep the leak). Users ask for
  a new link.
- **Forgot-password fails during the deploy window.** The deploy runs
  `alembic upgrade` before swapping containers, so old containers still use
  the dropped `token` column for a minute or two. Accepted instead of a
  two-release column swap: the flow is rare and the user just retries.
- **A new reset request replaces earlier links**, and a reset now applies the
  same password rules as a password change (common/breached passwords refused).
- **Website login in development needs explicit `CORS_ORIGINS`.** buska-core
  refuses credentialed CORS with a `*` origin, so the httpOnly session cookie
  only works when the site origin is listed. `.env.example` now sets it, and
  the app logs a warning at startup while `CORS_ORIGINS` is empty.
- **5xx error bodies are generic.** The detail is logged, not returned. Our own
  502/503 errors for CEP and routing outages keep their fixed message (a
  `payload_hook`), so the user still learns the service is down.
- **Address input is validated by size** (buska-core's `EnderecoInputSchema`):
  empty `logradouro`/`numero`/`bairro`/`cidade`/`cep` now give 400. The sign-up
  screen already requires all five, so no current client sends them empty.
- **Audit logs no longer carry e-mail or client IP** (buska-core's LGPD default).
- **Passwords keep being trimmed** at the schema (`metadata={"strip": True}`),
  unlike buska-core's default: existing hashes were made from trimmed input.
- **Bumping buska-core is a two-file change** (`.buska-core-version` and the
  wheel filename in `pyproject.toml`) plus `uv lock`, since the lock pins the
  wheel's hash.

## Rejected options

- **Keep the local copies.** Every fix would keep landing twice, or once.
- **Publish buska-core to PyPI or run a private index.** More infrastructure
  than one wheel per release needs.
- **Re-export shims (`app/core/exceptions.py` importing from buska-core).**
  Two names for the same thing; imports point at buska-core directly instead.

## Open questions / call for comments

- Should password trimming move into buska-core as an option, or should
  municipal stop trimming once old hashes are rotated out?
