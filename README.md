# Payment Reconciliation & Email Automation

An automated backend system for reconciling payment complaints received via email for the **Mutation Land Portal** ([mutation.land.gov.bd](https://mutation.land.gov.bd)). It supports payment gateways bKash, Nagad, Upay, and Ekpay, queries multiple MySQL database clusters to determine transaction status, and replies to the original complaint email with a mirrored table containing reconciliation feedback for each transaction.

---

## Table of Contents

- [Overview](#overview)
- [Payment Reconciliation Process](#payment-reconciliation-process)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Database Clusters](#database-clusters)
- [API Endpoints](#api-endpoints)
- [Configuration](#configuration)
- [Running the Application](#running-the-application)
- [Swagger Docs](#swagger-docs)

---

## Overview

The Mutation Land Portal accepts mutation application fees through multiple payment gateways. When a payment fails or is disputed, the concerned party (citizen or bKash/Nagad operator) sends a complaint email containing a table of transactions. This system:

1. **Ingests** unread complaint emails via IMAP (Gmail or any IMAP server).
2. **Parses** transaction rows from HTML tables in the email body **or** from attached Excel files (bKash / Nagad reconciliation sheets).
3. **Reconciles** each transaction by querying three MySQL database clusters in a strict rule-based sequence defined in the *Payment Reconciliation Process* document.
4. **Replies** in the same email thread with a mirrored table that adds a **Feedback** column (Success / Failed / Hold) and a **System Remarks** column explaining the decision.
5. **Marks** the email as read after processing.

---

## Payment Reconciliation Process

Every transaction goes through the following three-step decision tree (source: *Payment Reconciliation Process.md*):

### Step 1 — pg\_service.challan (Transaction ID check)

The `TransactionID` from the gateway (bKash `TransactionID`, Nagad `TXN_ID`, Upay `Merchant Trx ID`) is treated as the `trns_req_id` in the Mutation PG Service. The system queries:

```sql
SELECT trns_req_id FROM pg_service.challan
WHERE trns_req_id = '<TransactionID>'
  AND challan_generation_status NOT IN (-50, 51, 50, -51, 99);
```

- **Found** → ✅ **Success**
- **Not found** → Continue to Step 2

### Step 2 — pg\_service.pg\_payments (Invoice / pay\_unique\_id check)

The `Merchant Invoice Number` (bKash) / `REF_1` (Nagad) / `Merchant Trx ID` (Upay) is treated as `pay_unique_id`:

```sql
SELECT pay_unique_id, transaction_id, amount, created_at, status, client_unique_id
FROM pg_service.pg_payments
WHERE pay_unique_id = '<MerchantInvoiceNumber>';
```

- **Not found** → Check `pg_payments_history` → ❌ **Failed**
- **Found, `status ≠ 1`** → ❌ **Failed** (payment was not completed)
- **Found, `status = 1`** → Continue to Step 3

The `client_unique_id` field encodes division, application, and payment IDs in the format:

```
{payment_system}#{division_id}#{application_id}#{divisional_payments_table_id}
```

| Division ID | Division   |
|-------------|------------|
| 1           | Barishal   |
| 2           | Chattogram |
| 3           | Dhaka      |
| 4           | Khulna     |
| 5           | Rajshahi   |
| 6           | Rangpur    |
| 7           | Sylhet     |
| 8           | Mymensingh |

### Step 3 — Divisional Database (payments table)

The `application_id` and `transaction_id` from the pg\_service result are used to look up the payment record in the appropriate divisional database:

```sql
SELECT application_id, transaction_id, amount, request_date, status
FROM payments
WHERE application_id = '<application_id>';
```

The row whose `transaction_id` exactly matches is selected:

| Condition | Decision |
|---|---|
| No matching row | ⚠️ **Hold** (possible data sync issue) |
| `status` is `-1` (In Progress) or `3` (Cancelled) in divisional DB | ⚠️ **Hold** (requires manual site verification at mutation.land.gov.bd) |
| `status = 1`, amount matches, date matches | ✅ **Success** |
| `status = 1` but amount/date mismatch | ⚠️ **Hold** (manual review) |

**Special case — Court Fee payments (BDT 20):** For exactly BDT 20 payments, the authoritative source is `mutationpublic_ext.court_fee_details` (Cluster 4). `status IN (1, 2)` → Success.

**Fallback — pg\_payments\_history:** If `pay_unique_id` is not found in `pg_payments`, the system strips the last two digits (random suffix appended to `pg_payments_id`) and checks `pg_payments_history`. This provides context for the Failed message.

### Gateway Field Mapping

| Field | bKash | Nagad | Upay | Ekpay |
|---|---|---|---|---|
| Transaction No (payment instrument unique ID) | TransactionID | TXN\_ID | Trx ID | Transaction ID |
| Invoice No (Mutation unique ID / pay\_unique\_id) | Merchant Invoice Number | REF\_1 | Merchant Trx ID | Merchant Invoice |
| Transaction Date | Transaction Date and Time | Transaction\_Date & Time | Date | Date |
| Amount | Transaction Amount | TXN\_Amount | Amount | Amount |

---

## Architecture

```
Incoming Email (IMAP)
        │
        ▼
 EmailIngestService ──► Attachment download (Excel)
        │
        ▼
 _extract_transaction_items()
        │    ├─ Excel rows (priority)
        │    └─ HTML table rows (fallback)
        │
        ▼
 _reconcile_transaction() × N rows
        │    ├─ Step 1: pg_service.challan
        │    ├─ Step 2: pg_service.pg_payments
        │    └─ Step 3: Divisional DB / Court Fee DB
        │
        ▼
 EmailSendService ──► Mirrored reply (same thread)
        │
        ▼
 Mark email as read · Delete temp files
```

### Agent-based LangGraph Workflow (legacy `/api/email/process`)

For structured email processing via the `/api/email/process` endpoint, a LangGraph state-machine orchestrates agents in sequence:

```
EmailAgent → ParserAgent → ValidationAgent →
ReconciliationAgent → DecisionAgent → LoggerAgent → MailAgent
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Web Framework | FastAPI 0.104 |
| ASGI Server | Uvicorn |
| Workflow Orchestration | LangGraph |
| LLM Integration | Groq (via `groq` SDK) |
| Email Ingestion | imap-tools |
| Email Sending | aiosmtplib |
| MySQL (multi-cluster) | mysql-connector-python |
| Internal DB (SQLite) | SQLAlchemy |
| Task Queue | Celery + Redis |
| Excel Parsing | openpyxl, pandas |
| Config Management | pydantic-settings |

---

## Project Structure

```
.
├── app/
│   ├── main.py                      # App factory; mounts inner app at /payment_reconciliation
│   ├── agents/
│   │   ├── decision_agent.py        # Determines SUCCESS / FAILED / HOLD / DUPLICATE
│   │   ├── email_agent.py           # Validates incoming email data
│   │   ├── logger_agent.py          # Persists reconciliation logs to internal DB
│   │   ├── mail_agent.py            # Sends feedback email via SMTP
│   │   ├── parser_agent.py          # Extracts structured fields (LLM via Groq)
│   │   ├── reconciliation_agent.py  # Queries pg_service + divisional DB
│   │   └── validation_agent.py      # Validates parsed data completeness
│   ├── api/
│   │   ├── routes.py                # All API route handlers (core logic)
│   │   └── schemas.py               # Pydantic request/response models
│   ├── db/
│   │   ├── connection.py            # SQLAlchemy connection pool (internal SQLite)
│   │   ├── queries.py               # ReconciliationQueries, PaymentQueries
│   │   └── schema.py                # Internal log table definitions
│   ├── services/
│   │   ├── celery_app.py            # Celery app configuration
│   │   ├── email_ingest.py          # IMAP fetch logic (EmailIngestService)
│   │   ├── email_send.py            # SMTP send / mirrored reply (EmailSendService)
│   │   ├── groq_service.py          # Groq LLM client wrapper
│   │   └── tasks.py                 # Celery async tasks
│   ├── utils/
│   │   ├── config.py                # Settings (pydantic-settings, loaded from .env)
│   │   ├── excel_parser.py          # Excel attachment row extractor
│   │   └── logging_setup.py         # Structured logging configuration
│   └── workflows/
│       ├── orchestration.py         # LangGraph workflow builder
│       └── state.py                 # WorkflowState dataclass
├── tests/
│   └── test_full_pipeline_endpoint.py
├── setup_db.py                      # Initialize internal SQLite database tables
├── requirements.txt
└── README.md
```

---

## Database Clusters

The system connects to **four** MySQL clusters:

| Cluster | Config Prefix | Default Host | Databases | Purpose |
|---|---|---|---|---|
| PG Service | `PG_SERVICE_DB_*` | 172.16.46.174 | `pg_service` | `challan`, `pg_payments`, `pg_payments_history` |
| Divisional Cluster 1 | `DIVISIONAL_DB_*` | 172.16.46.165 | `mutation_dhaka`, `mutation_rajshahi`, `mutation_rangpur`, `mutation_sylhet` | Divisional `payments` table |
| Divisional Cluster 2 | `CLUSTER2_DB_*` | 172.16.46.169 | `mutation_barisal`, `mutation_chottogram`, `mutation_khulna`, `mutation_mymensingh` | Divisional `payments` table |
| Court Fee (Cluster 4) | `COURT_FEE_DB_*` | 172.16.49.230 | `mutationpublic_ext` | `court_fee_details` (BDT 20 payments) |

---

## API Endpoints

All endpoints are mounted under the `/payment_reconciliation` prefix.  
**Base URL:** `http://<host>:8084/payment_reconciliation`

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Service root — returns name, version, status |
| `GET` | `/docs` | Interactive Swagger UI |
| `GET` | `/redoc` | ReDoc documentation |
| `GET` | `/api/email/unread-complaints` | Fetch & parse unread complaint emails (no reconciliation, no reply sent) |
| `POST` | `/api/email/reconcile-transaction` | Reconcile a single transaction (Steps 1–4) |
| `POST` | `/api/email/full-pipeline` | Full pipeline: fetch unread → reconcile each row → reply in-thread → mark-read |
| `POST` | `/api/email/process` | Process a manually supplied email via LangGraph agents |
| `POST` | `/api/email/fetch` | Queue an async Celery task to fetch and process emails |
| `GET` | `/api/task/{task_id}` | Check status of a queued Celery task |
| `GET` | `/api/logs` | List reconciliation log entries (pagination via `limit` / `offset`) |
| `GET` | `/api/log/{log_id}` | Get a single log entry by ID |
| `GET` | `/api/status/{log_id}` | Get decision + feedback status for a log ID |
| `GET` | `/api/stats` | Aggregate statistics (total, success, failed, hold, duplicate counts) |
| `GET` | `/api/health` | Health check (database + Celery connectivity) |

### Example — Reconcile a single transaction

**Request:**
```http
POST /payment_reconciliation/api/email/reconcile-transaction
Content-Type: application/json

{
  "transaction_id": "DD22PUI4J6",
  "mutation_invoice_no": "7611998191"
}
```

**Response:**
```json
{
  "transaction_id": "DD22PUI4J6",
  "mutation_invoice_no": "7611998191",
  "status": "Success",
  "reconciliation_source": "pg_service.challan",
  "message": "Found and verified directly in pg_service.challan"
}
```

### Example — Full pipeline

**Request:**
```http
POST /payment_reconciliation/api/email/full-pipeline
Content-Type: application/json

{
  "email_address": "youremail@example.com",
  "limit": 10
}
```

**Response:**
```json
{
  "status": "success",
  "recipient_email": "youremail@example.com",
  "fetched_emails_count": 3,
  "processed_transactions_count": 12,
  "feedback_emails_sent": 3,
  "data": [ ... ],
  "errors": []
}
```

---

## Configuration

Create a `.env` file in the project root. All variables are optional except credentials.

```env
# ── pg_service Database ───────────────────────────────────────────────────
PG_SERVICE_DB_NAME=pg_service
PG_SERVICE_DB_HOST=172.16.46.174
PG_SERVICE_DB_PORT=3306
PG_SERVICE_DB_USER=your_user
PG_SERVICE_DB_PASSWORD=your_password

# ── Divisional Cluster 1 (Dhaka, Rajshahi, Rangpur, Sylhet) ──────────────
DIVISIONAL_DB_HOST=172.16.46.165
DIVISIONAL_DB_PORT=3306
DIVISIONAL_DB_USER=your_user
DIVISIONAL_DB_PASSWORD=your_password

# ── Divisional Cluster 2 (Barisal, Chattogram, Khulna, Mymensingh) ───────
CLUSTER2_DB_HOST=172.16.46.169
CLUSTER2_DB_PORT=3306
CLUSTER2_DB_USER=your_user
CLUSTER2_DB_PASSWORD=your_password

# ── Court Fee DB / Cluster 4 (mutationpublic_ext) ────────────────────────
COURT_FEE_DB_HOST=172.16.49.230
COURT_FEE_DB_PORT=3306
COURT_FEE_DB_USER=your_user
COURT_FEE_DB_PASSWORD=your_password

# ── Groq LLM API ──────────────────────────────────────────────────────────
GROQ_API_KEY=gsk_...

# ── IMAP (Email Ingestion) ────────────────────────────────────────────────
IMAP_SERVER=imap.gmail.com
IMAP_PORT=993
IMAP_EMAIL=your_inbox@gmail.com
IMAP_PASSWORD=your_app_password

# ── SMTP (Email Sending) ─────────────────────────────────────────────────
SMTP_SERVER=smtp.gmail.com
SMTP_PORT=587
SMTP_EMAIL=your_sender@gmail.com
SMTP_PASSWORD=your_app_password
SMTP_FROM_NAME=Payment Verification System

# ── Redis & Celery ────────────────────────────────────────────────────────
REDIS_URL=redis://localhost:6379/0
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1

# ── FastAPI ───────────────────────────────────────────────────────────────
API_HOST=0.0.0.0
API_PORT=8084

# ── Logging ───────────────────────────────────────────────────────────────
LOG_LEVEL=INFO
LOG_FILE=logs/payment_reconciliation.log

# ── System ────────────────────────────────────────────────────────────────
TIMEZONE=Asia/Dhaka
ENVIRONMENT=production
```

> **Gmail note:** Enable 2-step verification and generate an App Password. Use the App Password for both `IMAP_PASSWORD` and `SMTP_PASSWORD`.

---

## Running the Application

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Initialize the internal database

```bash
python setup_db.py
```

### 3. Start Redis (required for Celery task queue)

```bash
redis-server
```

### 4. Start the Celery worker (optional — needed only for async `/api/email/fetch` endpoint)

```bash
celery -A app.services.celery_app worker --loglevel=info
```

### 5. Start the API server

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8084
```

The service will be available at:

| URL | Description |
|---|---|
| `http://localhost:8084/payment_reconciliation/` | Service root |
| `http://localhost:8084/payment_reconciliation/docs` | Swagger UI |
| `http://localhost:8084/payment_reconciliation/redoc` | ReDoc |
| `http://localhost:8084/payment_reconciliation/api/health` | Health check |

---

## Swagger Docs

The interactive Swagger UI is served at `/payment_reconciliation/docs`:

```
http://localhost:8084/payment_reconciliation/docs
```

The OpenAPI JSON spec is available at:

```
http://localhost:8084/payment_reconciliation/openapi.json
```
