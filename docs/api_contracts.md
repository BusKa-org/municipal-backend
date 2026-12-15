# API contracts

Per-endpoint request and response formats live in
[`openapi.json`](openapi.json) (regenerate with `make docs-openapi`) and in the
Swagger UI at `/docs`. This file covers the rules shared by every route.

## Error body

Every error answers with the same shape (from `buska_core.error_handlers`):

```json
{"error": {"code": "NOT_FOUND", "message": "...", "request_id": "...", "details": {}}}
```

`details` only appears when there is something to show (e.g. field errors on
`400 VALIDATION_ERROR`, `limit` on `429 RATE_LIMITED`). Errors with status
`>= 500` always carry a generic message; the real cause is only logged. IDs in
paths and bodies are UUID strings.

## Rate limit

Every route is limited by Flask-Limiter. Over the limit, the API answers `429`
with the standard error body (`code: "RATE_LIMITED"`, `details.limit` is the
limit that was hit) and a `Retry-After` header in seconds. Every limited
response also carries `X-RateLimit-Limit`, `X-RateLimit-Remaining` and
`X-RateLimit-Reset`.

Counting key depends on the route:

- Login and forgot-password count **per e-mail**, never per IP: school Wi-Fi
  and mobile carrier NAT put many students behind one IP, so a per-IP limit
  would block whole classes and let one person lock everyone out. The key is
  the `email` from the JSON body, trimmed and lowercased. A body without a
  valid e-mail (missing, not a string, no `@`, over 254 chars, not JSON)
  counts in one shared `no-email` bucket; those requests fail validation
  anyway. Known trade-off: anyone can use up a victim's e-mail bucket and block
  that one user's login for up to a minute.
- `POST /v1/auth/reset-password`: the JSON body's `email` if it has one,
  otherwise the JSON body's `token` (never the query string or a form). No
  token: one shared `no-token` bucket.
- `GET`/`POST /v1/alunos/guardian-consent/<token>`: the token in the URL.
- Every other route (`change-password`, real-time GPS and the default limit):
  the JWT identity when the request has a valid token, otherwise the connection
  IP (`request.remote_addr`). The app has no `ProxyFix`, so `X-Forwarded-For`
  is ignored; behind a reverse proxy every client would share the proxy's IP,
  so add `ProxyFix` before putting one in front. Production already runs
  behind nginx: see [issue #109](https://github.com/BusKa-org/municipal-backend/issues/109).
- `GET /v1/cep/<cep>` also has its own limit in `cep_service.py`: 30 lookups
  per minute per IP, counted in each process's memory, keyed on the last
  `X-Forwarded-For` hop (the one our nginx appends) or `remote_addr`.
- Public invite routes (`/v1/convites/aceite/...`, `/v1/convites/codigo/...`)
  only get `RATELIMIT_DEFAULT`; wrong PINs are capped by a counter on the invite
  (`INVITE_PIN_MAX_ATTEMPTS`, default 5), separate for the link and the app code.

E-mails, tokens and IPs only enter the counter keys as an HMAC-SHA256 keyed
with `RATELIMIT_KEY_SECRET`, or `JWT_SECRET_KEY` when unset (LGPD: no personal data in clear text in the storage).

Each route and each HTTP method counts on its own (`GET` and `POST` on the
same path have separate counters). CORS preflight (`OPTIONS`) is never
counted, and CORS exposes `Retry-After` and `X-RateLimit-*` to the browser.

| Setting | Default | Routes |
|---|---|---|
| `RATELIMIT_SENSITIVE` | `5 per minute` | `POST /v1/auth/reset-password`, `POST /v1/users/change-password` |
| `RATELIMIT_AUTH` | `10 per minute` | `POST /v1/auth/login`, `POST /v1/auth/forgot-password`, `GET`/`POST /v1/alunos/guardian-consent/<token>` |
| `RATELIMIT_REALTIME` | `120 per minute` | `GET`/`POST /v1/viagens/<id>/localizacao`, `POST /v1/viagens/<id>/localizacao-aluno` |
| `RATELIMIT_DEFAULT` | `2000 per hour` | every other route |
| (none) | | `/health`, `/ready` (probes are never limited) |

Other settings: `RATELIMIT_ENABLED` (default `true`; accepts `1`/`true`/`yes`/`on`;
the test suite and `docker-compose.loadtest.yml` turn it off), `RATELIMIT_STORAGE_URI`
(default `memory://`) and `RATELIMIT_KEY_SECRET` (HMAC key for e-mail/token/IP in
counter keys; defaults to `JWT_SECRET_KEY`).

Storage: production has no Redis yet, so it runs on `memory://`: each gunicorn
worker keeps its own counters and the real limit is up to N times the setting
with N workers (4 today). Setting `RATELIMIT_STORAGE_URI=redis://...` shares
one counter across workers with no code change. If that Redis goes down at
request time the API keeps answering: each worker falls back to in-memory
counters (logged as a warning by `flask-limiter`) and goes back to Redis once
it answers again.

## Trip allocation (driver and bus busy)

A trip occupies its driver and bus from `data` + `horario_saida` (local time)
for the route's `duracao_estimada_minutos` (1 to 1440), or
`VIAGEM_DURACAO_PADRAO_MINUTOS` (default `60`) when the route has none. Creating
a trip (manual, batch or automatic) or changing a route's driver, bus or
duration answers `409 CONFLICT` when another scheduled or in-progress trip of
the same driver or bus overlaps that interval, including one from the day
before that crosses midnight. Batch and automatic generation skip that trip and
list it in the report instead of failing the day. Changing only the duration
checks overlaps and nothing else. `INICIAR` answers `409` while the trip's
driver or bus is in another `EM_ANDAMENTO` trip, and restarting a cancelled
trip also answers `409` if another trip took its time slot meanwhile.

Concurrent requests on the same driver or bus wait for each other: each one
locks the bus rows, then the driver rows (`SELECT ... FOR NO KEY UPDATE`)
before checking, so the second sees the first one's trip.
