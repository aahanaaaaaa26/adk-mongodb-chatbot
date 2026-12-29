# Technical Architecture & Design Decisions

## 1. High-Level Architecture

The application follows a clean four-layer architecture that separates conversational UI concerns, agent orchestration, domain validation, and database persistence.

```mermaid
flowchart TD
    User["User (Natural Language)"] --> UI["Streamlit Frontend (app.py)"]
    UI --> Runner["ADKChatRunner (agent/runner.py)\nDedicated Asyncio Event Loop Thread"]
    Runner --> ADK["Google ADK Runner + InMemorySessionService"]
    ADK --> Agent["LlmAgent: store_mongodb_agent\n(Gemini API + System Instructions)"]
    Agent --> Tools["15 Typed ADK Function Tools\n(agent/tools.py)"]
    Tools --> Repo["StoreRepository (db/repository.py)\nPolicy · Validation · Locking · Audit"]
    Repo --> Schemas["Pydantic v2 Schemas & State Machine\n(db/schemas.py)"]
    Repo --> Mongo["MongoDatabaseManager (db/client.py)\nPooled PyMongo Client + Indexes"]
    Mongo --> DB[("MongoDB\nproducts · customers · orders · audit_logs · counters")]
    UI -.->|Live Read-Only Views| Repo
    UI -.->|Thread-Safe RuntimePolicy| Repo
```

### Layer Responsibilities

| Layer | Files | Responsibility |
| --- | --- | --- |
| **Presentation** | `app.py` | Conversational chat UI, expandable tool-call trace, live DB explorer, audit log viewer, and safety controls. |
| **Agent Runtime** | `agent/runner.py`, `agent/agent.py`, `agent/__init__.py` | Bridges Streamlit's synchronous execution model with Google ADK's async `Runner.run_async()`; defines the `LlmAgent` and system instructions; exports `root_agent` for ADK CLI compatibility. |
| **Tool Boundary** | `agent/tools.py` | Exposes 15 strictly typed, docstring-documented Python tools. Shapes errors safely without exposing stack traces or credentials. |
| **Data & Integrity** | `db/schemas.py`, `db/repository.py`, `db/client.py`, `db/seed.py` | Enforces Pydantic v2 validation, allow-listed queries, optimistic concurrency control, stock reservation with rollback, immutable audit logging, and MongoDB connection pooling/indexing. |
| **Configuration** | `config.py` | Loads `.env` variables safely, validates bounds, and redacts credentials from MongoDB URIs. |

---

## 2. End-to-End Request Flow

```mermaid
sequenceDiagram
    actor U as User
    participant ST as Streamlit (app.py)
    participant AR as ADKChatRunner
    participant LLM as Gemini via Google ADK
    participant T as ADK Tool (agent/tools.py)
    participant R as StoreRepository
    participant M as MongoDB

    U->>ST: "Update order ORD-5003 status to processing"
    ST->>AR: send_message(user_id, session_id, prompt)
    AR->>LLM: runner.run_async(new_message)
    LLM->>T: function_call: update_order(order_id="ORD-5003", status="processing")
    T->>R: update_order(...)
    R->>R: Check ReadOnlyMode + Pydantic OrderUpdate + State Machine
    R->>M: find_one_and_update({order_id, version}, {$set, $inc: version})
    M-->>R: Updated document (ReturnDocument.AFTER)
    R->>M: insert_one(audit_logs)
    R-->>T: Serialized persisted record
    T-->>LLM: {"ok": true, "action": "updated", "data": {...}}
    LLM-->>AR: Grounded final response + exact persisted state
    AR-->>ST: AgentTurnResult(text, tool_calls, tool_responses, elapsed_ms)
    ST-->>U: Markdown answer + expandable Tool Execution Trace
```

---

## 3. Data Model (MongoDB Collections)

1. **`products`** — Catalog & inventory
   - Unique index: `sku` (uppercase pattern `^[A-Z0-9][A-Z0-9_-]{1,31}$`)
   - Secondary indexes: `category`, `name`, `status`
   - Fields: `sku`, `name`, `category`, `price` (`> 0`), `stock` (`>= 0`), `description`, `tags`, `status` (`active | out_of_stock | discontinued`), `created_at`, `updated_at`, `version`
2. **`customers`** — Customer directory
   - Unique indexes: `customer_id` (`CUST-XXXX`), `email` (normalized lowercase)
   - Secondary indexes: `name`, `city`
   - Fields: `customer_id`, `name`, `email`, `phone`, `city`, `tier` (`standard | silver | gold | platinum`), `created_at`, `updated_at`, `version`
3. **`orders`** — Customer orders referencing `customers` and `products`
   - Unique index: `order_id` (`ORD-XXXX`)
   - Secondary indexes: `customer_id`, `status`, `created_at` (desc)
   - Fields: `order_id`, `customer_id`, `items` (`[{sku, name, quantity, unit_price, subtotal}]`), `total_amount`, `status`, `shipping_address`, `notes`, `created_at`, `updated_at`, `version`
4. **`audit_logs`** — Immutable write log (read-only to the agent)
   - Indexes: `timestamp` (desc), `(collection, record_key)`
   - Fields: `timestamp`, `action` (`insert | update | status_change`), `collection`, `record_key`, `changed_fields`, `before`, `after`, `source`, `note`
5. **`counters`** — Atomic sequence generator for human-readable `customer_id` and `order_id` values.

---

## 4. Security & Reliability Design

### Preventing Injection & Unauthorized Access
- **No dynamic query generation**: The LLM never writes raw MongoDB filter JSON, `$where`, or aggregation pipelines.
- **Sanitized regex searches**: Substring inputs are trimmed (`<= 100` chars) and escaped with `re.escape()`.
- **Allow-listed collections & fields**: Pydantic `extra="forbid"` rejects unknown fields; immutable keys (`_id`, `sku`, `customer_id`, `order_id`, `created_at`, `version`) cannot be altered through update schemas.
- **No delete or bulk-write tools**: Eliminates accidental mass modification or irreversible record loss.

### Preventing Unintended Modifications
- **Disambiguation**: If a customer name lookup matches multiple records, `AmbiguousRecordError` is returned with the candidate IDs so the agent asks the user to clarify rather than guessing.
- **Optimistic concurrency control**: Every update matches both the unique key and `version`, atomically incrementing `version` on success.
- **Order lifecycle state machine**: Enforces valid transitions only:
  - `pending → processing | cancelled`
  - `processing → shipped | cancelled`
  - `shipped → delivered`
  - `delivered` and `cancelled` are terminal states.
- **Defense-in-depth Read-Only Mode**: Enforced via a thread-safe `RuntimePolicy` checked inside `StoreRepository._require_writable()`, so writes fail even if the LLM attempts a write tool call.

### Data Accuracy & Consistency
- **Server-authoritative pricing**: `create_order` always reads `price` and `name` directly from `products` in MongoDB and computes line subtotals and `total_amount` on the server.
- **Atomic stock reservation with compensating rollback**: Each item reserves inventory using a conditional `find_one_and_update` (`stock >= qty`). If a subsequent item lacks stock or order insertion fails, previously decremented SKUs are compensated (restored).
- **Real read-back (`ReturnDocument.AFTER`)**: Every update returns the exact persisted document straight from MongoDB.
- **Cancellation restoration**: Cancelling an unshipped order automatically restores reserved product stock and flips `out_of_stock` items back to `active`.

---

## 5. Key Technical Decisions & Trade-Offs

1. **Dedicated Background `asyncio` Event Loop in `ADKChatRunner`**
   - *Problem*: Streamlit runs synchronously on each rerun; repeatedly calling `asyncio.run()` closes the loop underneath cached `google-genai` HTTP clients, causing `Event loop is closed` errors.
   - *Decision*: Host one daemon `asyncio` loop thread inside `ADKChatRunner` and dispatch `runner.run_async()` via `asyncio.run_coroutine_threadsafe()`.
   - *Trade-off*: Slightly more code than a bare `asyncio.run()` call, in exchange for rock-solid stability across long multi-turn Streamlit sessions.

2. **Compensating Stock Rollback vs. Multi-Document Transactions**
   - *Problem*: MongoDB multi-document ACID transactions require a replica set (or Atlas), whereas many local developer setups run standalone `mongod`.
   - *Decision*: Use single-document atomic conditional updates (`find_one_and_update`) with explicit compensating rollback on failure.
   - *Production Evolution*: On a MongoDB Atlas replica set, wrap order creation and stock updates in a native `client.start_session()` transaction for full ACID isolation.

3. **Explicit Typed Tool Functions vs. Generic `query_mongo(filter_json)` Tool**
   - *Decision*: Provide 15 domain-specific typed tools instead of one generic query tool.
   - *Benefit*: Dramatic reduction in hallucinations, stronger Gemini tool-calling accuracy, zero NoSQL operator-injection surface, and clear per-operation validation rules.

4. **JSON String Parameter (`items_json`) in `create_order`**
   - *Decision*: Accept `items_json: str` instead of an untyped nested `list[dict[str, Any]]`.
   - *Benefit*: Universally compatible with Gemini function-calling JSON schema validators while keeping full Pydantic validation of each item inside the repository.

5. **In-Memory ADK Sessions + Persistent MongoDB Data**
   - *Decision*: Conversational history uses `InMemorySessionService`, while all business records and audit logs live in MongoDB.
   - *Note*: Restarting the app clears chat memory while **100% of inserted/updated business records and audit logs remain persisted in MongoDB**. For persistent multi-user chat memory in production, swap in a MongoDB-backed custom ADK `BaseSessionService`.

6. **Future Production Enhancements**
   - User authentication & role-based access control (RBAC) separating Viewer, Operator, and Admin roles.
   - Native MongoDB replica-set transactions and Change Streams for real-time multi-tab UI push updates.
   - Confirmation dialog step before high-value write actions.
   - Automated LLM evaluation suite testing tool-selection accuracy across edge-case prompts.
