# StoreDB Assistant — AI Database Chatbot with Google ADK, Gemini & MongoDB

An end-to-end conversational AI application built with **Google Agent Development Kit (ADK)**, **Gemini API**, **MongoDB**, and **Streamlit**. Users can retrieve, search, insert, and update live MongoDB records using natural language while preserving strict validation, data integrity, concurrency safety, and full auditability.

---

## Features

- **Google ADK Agent (`LlmAgent` + `Runner`)**: Understands natural-language requests, chooses the right typed MongoDB tools, handles multi-step lookups (e.g. searching a customer before placing an order), and grounds every reply in actual persisted database results.
- **Full MongoDB CRUD & Persistence**:
  - **Retrieve & Search**: Exact lookups by `sku`, `customer_id`, `email`, or `order_id`; sanitized multi-field searches; low-stock filtering; cross-collection customer order history & lifetime spend.
  - **Insert**: Add new products, customers, and orders with server-side validation, duplicate-key protection, automatic price lookup, and stock reservation.
  - **Update**: Targeted single-record modifications with allow-listed fields, optimistic locking (`version`), order lifecycle state-machine validation, and automatic stock restoration on cancellation.
- **Interactive Streamlit Frontend**:
  - **AI Database Chat** tab with expandable **Tool Execution Trace** showing every ADK tool call, argument, and live MongoDB JSON response.
  - **Live Database Explorer** tab with real-time metrics and collection tables.
  - **Audit Trail** tab showing every write with changed fields and before/after snapshots.
  - **Read-Only Mode** toggle enforced directly at the repository layer (defense in depth).
- **ADK CLI Compatibility**: Exposes `root_agent` from `agent/__init__.py` so the exact same agent can also be inspected with `adk run agent` or `adk web`.

---

## Project Structure

```text
adk-mongodb-chatbot/
├── app.py                      # Streamlit UI (Chat, DB Explorer, Audit Trail, Safety Controls)
├── config.py                   # Centralized .env configuration & URI credential redaction
├── requirements.txt            # Python package dependencies
├── .env.example                # Safe environment variable template
├── agent/
│   ├── __init__.py             # Lazy root_agent export for ADK CLI / adk web
│   ├── agent.py                # Google ADK LlmAgent definition & system instructions
│   ├── runner.py               # Thread-safe persistent asyncio event-loop bridge for Streamlit
│   └── tools.py                # 15 typed, documented ADK function tools
├── db/
│   ├── __init__.py
│   ├── client.py               # Pooled MongoClient, health checks, indexes, BSON serialization
│   ├── schemas.py              # Pydantic v2 models, patterns, enums & order state machine
│   ├── repository.py           # Validated, injection-safe CRUD, optimistic locking, audit log
│   └── seed.py                 # Idempotent sample data generator
├── tests/
│   ├── test_repository.py      # Validation, CRUD, security, concurrency & compensation tests
│   ├── test_tools.py           # ADK tool wrapper & error-shaping tests
│   └── test_live_mongod.py     # Real mongod end-to-end persistence & restart verification
└── docs/
    ├── ARCHITECTURE.md         # Architecture, Mermaid diagrams, security & design decisions
    └── DEMO_SCRIPT.md          # Step-by-step evaluation walkthrough & test prompts
```

---

## Prerequisites

- **Python** 3.11+ (tested on Python 3.14; Python 3.11–3.13 also recommended if using prebuilt wheels)
- **MongoDB** 6.0+ running locally (`mongodb://127.0.0.1:27017`) or a **MongoDB Atlas** cluster URI
- **Google Gemini API Key** from [Google AI Studio](https://aistudio.google.com/)

---

## Setup & Installation

1. **Navigate to the project folder**
   ```powershell
   cd "C:\Users\Ahana Singh\.gemini\antigravity\scratch\adk-mongodb-chatbot"
   ```

2. **Create and activate a virtual environment**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(On macOS/Linux: `source .venv/bin/activate`)*

3. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   ```

4. **Configure environment variables**
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` and set your real `GOOGLE_API_KEY` and `MONGODB_URI`:
   ```env
   GOOGLE_API_KEY=AIza...your_key...
   GOOGLE_GENAI_USE_VERTEXAI=FALSE
   GEMINI_MODEL=gemini-2.5-flash
   MONGODB_URI=mongodb://127.0.0.1:27017
   MONGODB_DB_NAME=store_assistant_db
   READ_ONLY_MODE=false
   ```

5. **Ensure MongoDB is running**
   - On Windows (if installed as a service): `net start MongoDB`
   - Or run `mongod --dbpath .\mongo_data --port 27017`
   - Or point `MONGODB_URI` to your MongoDB Atlas cluster.

6. **Seed realistic sample data (idempotent)**
   ```powershell
   python -m db.seed
   ```
   *(You can also click **Seed Sample DB** directly in the Streamlit sidebar.)*

7. **Run the Streamlit Chatbot**
   ```powershell
   streamlit run app.py
   ```
   Open the local URL printed by Streamlit (usually `http://localhost:8501`).

### Optional: Inspect with Google ADK CLI / Dev UI
```powershell
adk run agent
# or
adk web
```

---

## Running Tests

Run unit & schema/security/tool tests (no running MongoDB required — uses lightweight test doubles):
```powershell
pytest -q
```

Run live **MongoDB persistence & restart verification** (requires `mongod` installed locally or reachable):
```powershell
python -m tests.test_live_mongod
```
This script spins up an isolated temporary MongoDB instance, seeds records, inserts and updates via `StoreRepository` and ADK tools, **shuts down `mongod` completely**, restarts it on the same data directory, and asserts that every inserted and updated record persisted accurately.

---

## Security Highlights

- **No raw LLM-generated queries**: All MongoDB access goes through 15 strictly typed ADK tools with allow-listed filters and escaped regexes (`re.escape`).
- **Strict Pydantic v2 validation (`extra="forbid"`)**: Rejects unknown fields, invalid emails/SKUs, negative prices/stock, and invalid enum values.
- **No bulk writes or deletions**: Only targeted single-record inserts/updates are exposed; immutable keys (`_id`, `sku`, `customer_id`, `order_id`, `created_at`, `version`) cannot be overwritten.
- **Optimistic concurrency control**: Updates atomically verify and increment `version`.
- **Server-side pricing & stock reservation**: `create_order` ignores client/LLM prices, reads authoritative prices from MongoDB, and uses conditional atomic stock decrements with compensation rollback on failure.
- **Runtime Read-Only Mode**: Enforced in the repository layer, not merely in the system prompt.
- **Audit trail**: Every write logs an immutable before/after snapshot in `audit_logs`.
- **Credential protection**: `.env` is gitignored; MongoDB URI passwords are automatically redacted from UI display and logs.

---

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — System design, diagrams, schema, security controls, and technical trade-offs
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) — Step-by-step live demonstration checklist for evaluation

---

## Troubleshooting

| Issue | Solution |
| --- | --- |
| `MongoDB Disconnected` in sidebar | Start the MongoDB service (`net start MongoDB`) or verify `MONGODB_URI` / Atlas IP allowlist. |
| `Gemini API key is not configured` | Copy `.env.example` to `.env`, set a valid `GOOGLE_API_KEY`, and restart Streamlit. |
| `Configured Gemini model was not found` | Update `GEMINI_MODEL=gemini-2.5-flash` in `.env` and restart. |
| `Read-Only Mode is currently enabled` | Toggle off **Read-Only Mode** in the Streamlit sidebar (or set `READ_ONLY_MODE=false` in `.env`). |
| `Event loop is closed` | Already solved by `ADKChatRunner`'s dedicated background event loop thread (`agent/runner.py`). |
