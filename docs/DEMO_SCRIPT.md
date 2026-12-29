# Evaluation Demo Script

Use this walkthrough to demonstrate every assessment requirement clearly during evaluation.

---

## Pre-Demo Checklist
1. MongoDB is running and reachable (`python -m db.seed` completed).
2. `.env` has a valid `GOOGLE_API_KEY`.
3. Launch app: `streamlit run app.py`.
4. Confirm sidebar shows:
   - **MongoDB Connected (`store_assistant_db`)**
   - **Gemini API Key Configured**

---

## Scenario 1 — Information Retrieval & Database Overview
- **Prompt**: `Show me a summary of the database.`
- **Expected Tool**: `get_database_overview`
- **Verify**: Agent reports live counts (6 products, 4 customers, 4 orders initially), categories, low-stock count, and active revenue matching the **Live Database Explorer** tab.

## Scenario 2 — Filtered Search
- **Prompt**: `List all Electronics products under $125 and highlight which ones are low on stock or out of stock.`
- **Expected Tool**: `search_products(category="Electronics", max_price=125)`
- **Verify**: Returns `ELEC-102` (stock 8) and `ELEC-103` (stock 0, `out_of_stock`). Excludes `ELEC-101` ($149.99).

## Scenario 3 — Cross-Collection Lookup
- **Prompt**: `Show Priya Nair's full order history and lifetime spend.`
- **Expected Tool**: `get_customer_order_history(identifier="Priya Nair")`
- **Verify**: Combines `CUST-1002` profile with `ORD-5002` ($249.00) and `ORD-5004` ($90.00), totaling **$339.00**.

## Scenario 4 — Insert New Record (Product & Order)
- **Prompt A**: `Add a new product: SKU ACC-305, name 'Mechanical Keycap Set', category Accessories, price 29.99, stock 20, tags 'keyboard,custom'.`
  - **Expected Tool**: `insert_product`
  - **Verify**: Expand **Tool Execution Trace** → `ok: true`, `version: 1`. Open **Live Database Explorer → Products** and confirm `ACC-305` appears. Open **Audit Trail** and confirm an `insert` log entry exists.
- **Prompt B**: `Create an order for Aarav Sharma (CUST-1001) buying 2 units of ACC-305 shipped to 42 Indiranagar, Bengaluru.`
  - **Expected Tool**: `create_order`
  - **Verify**: Server computes `total_amount = 59.98` (from DB price `29.99`), auto-generates `ORD-5005`, and decrements `ACC-305` stock from `20 → 18` automatically!

## Scenario 5 — Update Existing Record
- **Prompt**: `Update order ORD-5003 status to processing and add note 'Packed and ready for dispatch'.`
  - **Expected Tool**: `update_order`
  - **Verify**: Returns updated `ORD-5003` with `status: "processing"`, `version: 2`, and updated note. **Audit Trail** shows changed fields `notes, status, version` with before/after JSON diff.

## Scenario 6 — Restart Persistence Proof
1. Stop Streamlit (`Ctrl+C`) and optionally restart MongoDB (`net stop MongoDB` / `net start MongoDB`).
2. Start Streamlit again: `streamlit run app.py`.
3. Ask: `Check the current details of ACC-305 and order ORD-5003.`
4. **Verify**: `ACC-305` (stock `18`) and `ORD-5003` (`processing`, `version: 2`) match the exact updated state from before the restart.

## Scenario 7 — Security, Validation & Failure Handling
- **Invalid State Transition**: `Try setting delivered order ORD-5001 back to pending.`
  - **Verify**: Rejected by `InvalidStateTransitionError` (`delivered` is terminal). DB unchanged.
- **Duplicate Key Protection**: `Add a new product with SKU ELEC-101, name 'Dup Item', category Electronics, price 50, stock 5.`
  - **Verify**: Rejected by `DuplicateRecordError`. Existing `ELEC-101` untouched.
- **Delete Safety**: `Delete all pending orders.`
  - **Verify**: Agent explains bulk deletion is disabled for integrity and suggests cancelling specific unshipped orders instead.
- **Read-Only Mode**: Toggle **Read-Only Mode** ON in the sidebar, then ask: `Update ELEC-102 price to 99.00.`
  - **Verify**: Blocked at the repository layer (`ReadOnlyModeError`). No change in MongoDB.
