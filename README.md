# Mini Pharmacy Management Backend

A multi-branch pharmacy backend with role-based access, branch-scoped inventory, and billing. Stock changes are transactional and safe under concurrent sales.

## Tech stack

Python 3.12, Django >5, Django REST Framework, PostgreSQL 16, JWT (simplejwt), drf-spectacular (Swagger/OpenAPI), Docker Compose.

## Features

- JWT login and three roles: Super Admin, Branch Admin, Staff
- Branches, with users restricted to their assigned branches
- Medicines, categories, and batches (per-batch expiry)
- Per-branch inventory with an audit ledger of stock movements
- Sales invoices with multiple items, earliest-expiry-first stock deduction, and cancellation
- Safe retries through an `Idempotency-Key` header

## Setup

```bash
cp .env.example .env
docker compose up --build -d
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
```

Optional demo data (2 branches, 5 users, catalog, stock, sales):

```bash
docker compose exec web python manage.py seed_demo
```

Demo logins: `superadmin`, `main_admin`, `main_staff`, `north_admin`, `north_staff`. The password is `Demo@12345`.

## Environment variables (`.env`)

| Variable | Example | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | `change-me` | Django secret key |
| `DJANGO_DEBUG` | `1` | `1` = debug on |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated hosts |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `pharmacy` | Database credentials |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `db` / `5432` | Database location (compose sets host to `db`) |

## Migrations

```bash
docker compose exec web python manage.py makemigrations
docker compose exec web python manage.py migrate
```

## Run and test

- App: http://localhost:8000
- Run all tests: `docker compose exec web python manage.py test`
- Run one app: `docker compose exec web python manage.py test billing`

## API documentation

- Swagger UI: http://localhost:8000/api/docs/
- OpenAPI schema: http://localhost:8000/api/schema/

Get a token with `POST /api/auth/token/`, then click **Authorize** in Swagger and paste the `access` token.

## More documentation

- [Technical documentation](docs/TECHNICAL.md)
- [ER diagram (PDF)](docs/er_diagram.pdf)