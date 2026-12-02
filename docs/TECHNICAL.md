# Technical Documentation

## 1. Structure

| App | Responsibility |
|---|---|
| `accounts` | Custom `User`, roles (Django Groups), permissions, JWT `/me`, user API |
| `branches` | `Branch` model and API |
| `catalog` | `Category`, `Medicine`, `Batch` and their APIs |
| `inventory` | `BranchStock`, `StockMovement`, and the `change_stock` service |
| `billing` | `Invoice`, `InvoiceItem`, and the `create_sale` / `cancel_invoice` services |
| `config` | Settings, URLs, shared error handler |

Business rules that touch money or stock live in `services.py`, not in views.

## 2. Data model

```
Branch ──< BranchStock >── Batch >── Medicine >── Category
   │            │
   │            └── StockMovement (ledger; one row per stock change)
   └──< Invoice ──< InvoiceItem >── Batch / Medicine
User >──< Branch   (M2M)      User >──< Group (role)
```

- **Medicine** holds the name, SKU, and selling price. It is global, shared by all branches.
- **Batch** holds the batch number and expiry date, unique per medicine.
- **BranchStock** holds the quantity of one batch at one branch. It is unique on (branch, batch).
- **StockMovement** is append-only. Each row has a signed `quantity_change`, a `quantity_after` snapshot, the type (`receipt`, `adjustment`, `sale`, `sale_return`), the user, and a reference.
- **InvoiceItem** is one row per batch sold, with the price snapshotted at sale time.

### Database constraints

| Table | Constraint |
|---|---|
| Medicine | `price >= 0` |
| Batch | expiry after manufactured date |
| BranchStock | `quantity >= 0`, unique (branch, batch) |
| StockMovement | change is non-zero, `quantity_after >= 0`, sign matches type |
| Invoice | `total = subtotal - discount`, `discount <= subtotal`, unique (user, idempotency key) |
| InvoiceItem | `quantity > 0`, `line_total = unit_price * quantity` |

All foreign keys use `PROTECT`, so referenced data can't be deleted.

## 3. Authentication and roles

- JWT login (`/api/auth/token/`, 30-minute access token, 1-day refresh).
- Roles are Django Groups: **Super Admin**, **Branch Admin**, **Staff**. `user.role` returns the highest one, and `is_superuser` counts as Super Admin.
- Every endpoint requires authentication by default, and a user with no role gets 403.

| Action | Super Admin | Branch Admin | Staff |
|---|---|---|---|
| Branches: create/edit/delete | yes | no | no |
| Users: manage | all | Staff in own branches | no |
| Catalog: read | yes | yes | yes |
| Catalog: create/edit | yes | yes | no |
| Catalog: delete | yes | no | no |
| Stock: view | all | own branches | own branches |
| Stock: receive/adjust | all | own branches | no |
| Invoices: create | all | own branches | own branches |
| Invoices: view | all | own branches | own only |
| Invoices: cancel | all | own branches | no |

**Branch scoping:** every queryset filters on `user.accessible_branches()`. Data from another branch returns **404**, not 403, so its existence isn't revealed.

## 4. Key flows

### Stock change (`inventory.services.change_stock`)
One atomic transaction: get or create the stock row, lock it with `select_for_update()`, check that the result is not negative, update the quantity, and write a ledger row. It is the only code that modifies stock.

### Sale (`billing.services.create_sale`)
One atomic transaction:
1. Merge duplicate lines and validate medicines and discount.
2. Lock all relevant stock rows in a single query ordered by `id`, so concurrent sales can't deadlock.
3. Allocate stock earliest-expiry-first, skipping expired batches. Shortages for all lines are reported together.
4. Create the invoice and items, then call `change_stock` for each line.

Any failure rolls back everything.

### Idempotency
`POST /api/invoices/` accepts an `Idempotency-Key` header. A repeated key from the same user returns the original invoice (200 with `Idempotent-Replayed: true`) and deducts nothing. A database unique constraint handles simultaneous retries.

### Cancellation (`cancel_invoice`)
The invoice row is locked, a second cancel gets 409, and stock is restored through `sale_return` movements.

## 5. Concurrency protection

| Layer | Purpose |
|---|---|
| Service check | Readable 409 `insufficient_stock` error |
| Row locks (`select_for_update`) | Concurrent requests queue, so each sees the latest quantity |
| Consistent lock order (by `id`) | Prevents deadlocks |
| DB `CHECK quantity >= 0` | Final backstop against negative stock |
| Unique idempotency key | Prevents duplicate deductions |

Concurrency tests run real parallel database connections (`TransactionTestCase`).

## 6. API reference

| Endpoint | Methods |
|---|---|
| `/api/auth/token/`, `/api/auth/token/refresh/` | POST |
| `/api/auth/me/` | GET |
| `/api/users/` | GET, POST, PATCH, DELETE (deactivates) |
| `/api/branches/` | GET, POST, PATCH, DELETE |
| `/api/categories/`, `/api/medicines/`, `/api/batches/` | GET, POST, PATCH, DELETE |
| `/api/stock/` | GET |
| `/api/stock/receive/`, `/api/stock/adjust/` | POST |
| `/api/stock-movements/` | GET (read-only ledger) |
| `/api/invoices/` | GET, POST |
| `/api/invoices/{id}/cancel/` | POST |
| `/api/docs/`, `/api/schema/` | Swagger UI, OpenAPI schema |

Lists are paginated (20 per page) and support `search`, `ordering`, and filters. For example, batches accept `expired=true` and `expiring_within=30`.

## 7. Error format

| Status | Body |
|---|---|
| 400 field validation | `{"field": ["message"]}` |
| Everything else | `{"detail": "message", "code": "machine_code"}` |

Common codes: `not_authenticated` (401), `permission_denied` (403), `not_found` (404), `insufficient_stock` (409), `conflict` (409). A database `IntegrityError` that slips through becomes 409. Unknown URLs and server errors also return JSON.

## 8. Design decisions

- **Soft deletes:** users and medicines are deactivated, not removed, because history references them. Branches, categories, and batches are hard-deleted but return 409 if referenced.
- **Invoices are immutable** over the API. The only change is cancellation.
- **Prices are snapshotted** on invoice items, so later price edits don't change past sales.
- **Money uses `Decimal`**, never floats.
- **Admin is read-only** for stock and billing, so nothing bypasses the services.
- **Do not enable `ATOMIC_REQUESTS`.** Idempotency handling needs to catch `IntegrityError` outside the transaction.

## 9. Known limitations

- No branch-to-branch stock transfers.
- No partial returns, and no tax (discount is a flat amount).
- No login rate-limiting.
- Docker setup uses Django's dev server. Production would use gunicorn behind a reverse proxy.