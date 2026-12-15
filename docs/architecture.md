# BusKá Backend Architecture

## Overview

BusKá is a school transport management system built with Flask. It manages routes, trips, students, drivers, and vehicles for municipal school transportation.

## Tech Stack

| Component | Technology |
|-----------|------------|
| Framework | Flask + Flask-RESTX |
| Database | PostgreSQL + PostGIS |
| ORM | SQLAlchemy + GeoAlchemy2 |
| Serialization | Marshmallow |
| Authentication | Flask-JWT-Extended |
| Package Manager | uv |

## Project Structure

```
app/
├── __init__.py          # Flask app factory (wires buska-core bootstrap + error handlers)
├── extensions.py        # Flask-Limiter, scheduler, token revocation
├── scheduler_main.py    # Entry point of the separate scheduler process
├── core/
│   ├── config.py        # Settings (buska-core Settings + municipal rules)
│   ├── authz.py         # Role and prefeitura checks
│   └── sessao_cookie.py # Website session in an httpOnly cookie
├── models/
│   ├── base.py          # SQLAlchemy db instance
│   ├── enum.py          # Enums (UserRole, StatusViagem, etc.)
│   ├── user.py          # User + polymorphic subtypes (Aluno, Motorista, Gestor)
│   ├── rota.py          # Rota, RotaPonto, HorarioRota, DiasOperacao, RotaAluno, RotaInstituicaoOrdem, PadraoPontosAluno
│   ├── viagem.py        # Viagem, ViagemPonto, AlunosConfirmados, TelemetriaViagem
│   ├── geo.py           # Ponto, Endereco (PostGIS geometry), Instituicao
│   ├── onibus.py        # Onibus (vehicle)
│   ├── prefeitura.py    # Prefeitura (municipality)
│   ├── notificacao.py   # Notificacao
│   ├── convite.py       # Convite (student invite)
│   ├── ocorrencia.py    # Ocorrencia (incident report)
│   ├── feedback.py      # Feedback
│   ├── telemetria.py    # EventoTelemetria (app usage events)
│   ├── login_tentativa.py # LoginTentativa (login lockout)
│   └── password_reset.py  # PasswordResetToken
├── schemas/
│   ├── *_schema.py      # Marshmallow schemas for validation + serialization
├── services/
│   ├── *_service.py     # Business logic layer
├── api/
│   ├── contracts/
│   │   └── *_contract.py    # Flask-RESTX models (Swagger docs)
│   └── controllers/
│       └── *_controller.py  # Flask-RESTX endpoints
├── tasks/
│   ├── jobs.py          # Scheduler job list
│   └── *_tasks.py       # Background jobs
└── utils/
    └── email_template.py
```

Exceptions, error handlers, transactions, logging, security headers and OSRM
routing come from [buska-core](https://github.com/BusKa-org/buska-core).

## Architecture Pattern

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Controller │ ──▶ │   Service   │ ──▶ │    Model    │ ──▶ │  Database   │
│  (Routes)   │     │  (Logic)    │     │   (ORM)     │     │ (PostgreSQL)│
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
       │                   │
       ▼                   ▼
┌─────────────┐     ┌─────────────┐
│   Schema    │     │  Exception  │
│ (Validate)  │     │  (Errors)   │
└─────────────┘     └─────────────┘
```

### Layer Responsibilities

| Layer | Responsibility |
|-------|----------------|
| **Controller** | HTTP handling, request parsing, schema validation, response serialization |
| **Service** | Business logic, authorization checks, database transactions |
| **Model** | Data structure, relationships, ORM mapping |
| **Schema** | Input validation, output serialization (single source of truth) |
| **Exception** | Typed errors with HTTP status codes |

## User Roles (Polymorphic Inheritance)

```
User (usuario)          - Base role USER
├── Aluno (aluno)      - Student, can subscribe to routes
├── Motorista (motorista) - Driver, operates trips
└── Gestor (gestor)    - Manager, full access to prefeitura data
```

## Key Domain Concepts

| Entity | Description |
|--------|-------------|
| **Prefeitura** | Municipality that owns all resources |
| **Rota** | Route template with stops and schedules |
| **Viagem** | Actual trip instance generated from a route |
| **Ponto** | Geographic stop point (PostGIS) |
| **Instituicao** | School/institution destination |
| **Onibus** | Vehicle in the fleet |

## Error Handling

Custom exceptions are raised in services and caught by global Flask error handlers:

```python
# Service raises
raise NotFoundError("Usuário não encontrado")

# Global handler returns 404 with
{"error": {"code": "NOT_FOUND", "message": "Usuário não encontrado", "request_id": "..."}}
```

Available exceptions (`buska_core.exceptions`):
- `NotFoundError` (404)
- `ValidationError` (400)
- `ForbiddenError` (403)
- `UnauthorizedError` (401)
- `ConflictError` (409)
- `RateLimitError` (429)
- `AppError` (base class; pick the status and code)

See [`api_contracts.md`](api_contracts.md) for the full error body.

## Database

- **PostgreSQL** with **PostGIS** extension for geospatial queries
- UUIDs as primary keys (`uuid-ossp` extension)
- Automatic `updated_at` timestamps via trigger

## Running Locally

```bash
# Start database + apply migrations
make db-create

# Seed data
make seed

# Start database + Flask dev server (port 5000)
make run

# Connect to database
make db-shell
```

## Environment Variables

| Variable | Description | Required |
|----------|-------------|----------|
| `DB_USER` | Database user | No (default: buska_user) |
| `DB_PASSWORD` | Database password | No (default: buska_pass) |
| `DB_HOST` | Database host | No (default: localhost) |
| `DB_PORT` | Database port | No (default: 5432) |
| `DB_NAME` | Database name | No (default: buska_db) |
| `JWT_SECRET_KEY` | Secret for JWT signing | **Yes** |
| `JWT_EXPIRES_HOURS` | Token expiration | No (default: 2) |
| `FLASK_ENV` | `development` turns on debug and dev defaults | No (default: development) |
| `FRONTEND_URL` | Base URL for links in e-mails | **Yes** in production |
| `CORS_ORIGINS` | Allowed origins, comma-separated (cookie login needs explicit ones) | No (empty: `*` in development, none in production) |
| `RATELIMIT_*` | Rate limits, see [`api_contracts.md`](api_contracts.md) | No |
| `OSRM_BASE_URL` | Routing server | No (default: public OSRM demo) |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_USE_TLS`, `MAIL_SENDER_NAME` | SMTP for e-mails | No |
| `RUN_SCHEDULER` | Run background jobs in this process (only the scheduler container) | No (default: off) |
| `INVITE_SEND_BATCH_SIZE` | Invite e-mails per job run | No (default: 50) |
| `FIREBASE_CREDENTIALS` | Firebase service account for push | No |

`DB_*` and `JWT_SECRET_KEY` have defaults only in development; in production the
app refuses to start without them. Full list: `.env.example` and
`buska_core.config.Settings`.
