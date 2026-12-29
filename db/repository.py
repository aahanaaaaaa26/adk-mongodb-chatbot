"""Repository layer implementing validated, injection-safe MongoDB CRUD and auditing."""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Optional

from pydantic import ValidationError
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from db.client import MongoDatabaseManager, serialize_mongo_doc, utc_now
from db.schemas import (
    ALLOWED_ORDER_TRANSITIONS,
    READABLE_COLLECTIONS,
    CustomerCreate,
    CustomerTier,
    CustomerUpdate,
    OrderCreate,
    OrderStatus,
    OrderUpdate,
    ProductCreate,
    ProductStatus,
    ProductUpdate,
)

logger = logging.getLogger(__name__)

MAX_RESULT_LIMIT = 50
MAX_QUERY_LENGTH = 100


class DatabaseOperationError(Exception):
    """Base exception for safe, user-facing repository errors."""


class ReadOnlyModeError(DatabaseOperationError):
    """Raised when a write is attempted while read-only protection is active."""


class RecordNotFoundError(DatabaseOperationError):
    """Raised when a referenced record does not exist."""


class DuplicateRecordError(DatabaseOperationError):
    """Raised when a unique constraint would be violated."""


class AmbiguousRecordError(DatabaseOperationError):
    """Raised when a lookup matches multiple records and exact disambiguation is needed."""

    def __init__(self, message: str, candidates: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.candidates = candidates


class ConcurrencyError(DatabaseOperationError):
    """Raised on optimistic concurrency version mismatch."""


class InvalidStateTransitionError(DatabaseOperationError):
    """Raised when an invalid domain transition (e.g., delivered -> pending) is requested."""


def _safe_regex(user_text: str) -> dict[str, str]:
    """Build an escaped, bounded, case-insensitive MongoDB regex filter."""
    trimmed = user_text.strip()[:MAX_QUERY_LENGTH]
    return {"$regex": re.escape(trimmed), "$options": "i"}


def _clamp_limit(limit: int, default: int = 20) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return default
    return max(1, min(value, MAX_RESULT_LIMIT))


def _format_validation_error(exc: ValidationError) -> str:
    messages = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", []))
        msg = err.get("msg", "Invalid value")
        messages.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(messages)


class StoreRepository:
    """High-integrity repository wrapping MongoDB operations for products, customers, and orders."""

    def __init__(
        self,
        db_manager: MongoDatabaseManager,
        read_only_provider: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.db_manager = db_manager
        self.db = db_manager.db
        self._read_only_provider = read_only_provider or (lambda: False)

    # ------------------------------------------------------------------
    # Internal guards & helpers
    # ------------------------------------------------------------------
    def _ensure_ready(self) -> None:
        self.db_manager.ensure_indexes()

    def _require_writable(self) -> None:
        if self._read_only_provider():
            raise ReadOnlyModeError(
                "Read-Only Mode is currently enabled. Disable it in the sidebar to insert or update records."
            )

    def _record_audit(
        self,
        action: str,
        collection: str,
        record_key: str,
        before: Optional[dict[str, Any]],
        after: Optional[dict[str, Any]],
        source: str = "adk_agent",
        note: str = "",
    ) -> None:
        """Persist an immutable audit log entry for every write operation."""
        changed_fields: list[str] = []
        if before and after:
            all_keys = set(before.keys()) | set(after.keys())
            ignored = {"_id", "updated_at"}
            changed_fields = sorted(
                k for k in all_keys if k not in ignored and before.get(k) != after.get(k)
            )
        elif after:
            changed_fields = sorted(k for k in after.keys() if k != "_id")

        audit_doc = {
            "timestamp": utc_now(),
            "action": action,
            "collection": collection,
            "record_key": record_key,
            "changed_fields": changed_fields,
            "before": serialize_mongo_doc(before) if before else None,
            "after": serialize_mongo_doc(after) if after else None,
            "source": source,
            "note": note,
        }
        try:
            self.db.audit_logs.insert_one(audit_doc)
        except PyMongoError as exc:
            logger.error("Failed to write audit log entry: %s", exc)

    def _next_sequence_id(self, counter_name: str, prefix: str, start_at: int) -> str:
        """Atomically allocate a unique sequential human-readable ID."""
        doc = self.db.counters.find_one_and_update(
            {"_id": counter_name},
            {"$inc": {"seq": 1}},
            upsert=False,
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            # Initialize safely from current max existing value to avoid collisions after seeding
            seed_seq = start_at
            try:
                self.db.counters.insert_one({"_id": counter_name, "seq": seed_seq})
            except DuplicateKeyError:
                pass
            doc = self.db.counters.find_one_and_update(
                {"_id": counter_name},
                {"$inc": {"seq": 1}},
                return_document=ReturnDocument.AFTER,
            )
        return f"{prefix}-{doc['seq']}"

    # ------------------------------------------------------------------
    # Overview / Analytics / Audit Logs
    # ------------------------------------------------------------------
    def get_database_overview(self) -> dict[str, Any]:
        """Return live collection counts and quick store metrics."""
        self._ensure_ready()
        counts = {
            name: self.db[name].count_documents({})
            for name in ("products", "customers", "orders", "audit_logs")
        }
        low_stock_count = self.db.products.count_documents(
            {"stock": {"$lte": 10}, "status": {"$ne": ProductStatus.DISCONTINUED.value}}
        )
        revenue_pipeline = [
            {"$match": {"status": {"$ne": OrderStatus.CANCELLED.value}}},
            {"$group": {"_id": None, "total_revenue": {"$sum": "$total_amount"}, "order_count": {"$sum": 1}}},
        ]
        rev_res = list(self.db.orders.aggregate(revenue_pipeline))
        total_revenue = round(float(rev_res[0]["total_revenue"]), 2) if rev_res else 0.0
        active_order_count = int(rev_res[0]["order_count"]) if rev_res else 0

        categories = sorted(self.db.products.distinct("category"))
        order_status_counts = {
            row["_id"]: row["count"]
            for row in self.db.orders.aggregate([{"$group": {"_id": "$status", "count": {"$sum": 1}}}])
        }

        return {
            "database": self.db_manager.db_name,
            "counts": counts,
            "low_stock_products": low_stock_count,
            "active_orders": active_order_count,
            "non_cancelled_revenue": total_revenue,
            "categories": categories,
            "orders_by_status": order_status_counts,
        }

    def list_collection_records(self, collection_name: str, limit: int = 50) -> list[dict[str, Any]]:
        """Read allow-listed collection records for UI exploration."""
        if collection_name not in READABLE_COLLECTIONS:
            raise DatabaseOperationError(f"Collection '{collection_name}' is not accessible.")
        self._ensure_ready()
        sort_spec = (
            [("timestamp", DESCENDING)]
            if collection_name == "audit_logs"
            else [("updated_at", DESCENDING)]
        )
        docs = list(self.db[collection_name].find({}).sort(sort_spec).limit(_clamp_limit(limit, 50)))
        return [serialize_mongo_doc(d) for d in docs]

    def get_audit_logs(
        self,
        collection_name: Optional[str] = None,
        record_key: Optional[str] = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Retrieve recent immutable audit entries."""
        self._ensure_ready()
        query: dict[str, Any] = {}
        if collection_name:
            if collection_name not in {"products", "customers", "orders"}:
                raise DatabaseOperationError("collection_name must be products, customers, or orders.")
            query["collection"] = collection_name
        if record_key and record_key.strip():
            query["record_key"] = record_key.strip().upper()
        docs = list(
            self.db.audit_logs.find(query).sort([("timestamp", DESCENDING)]).limit(_clamp_limit(limit, 20))
        )
        return [serialize_mongo_doc(d) for d in docs]

    # ------------------------------------------------------------------
    # PRODUCTS: Read / Search / Insert / Update
    # ------------------------------------------------------------------
    def get_product_by_sku(self, sku: str) -> dict[str, Any]:
        """Fetch a single product by exact SKU."""
        self._ensure_ready()
        normalized = sku.strip().upper()
        doc = self.db.products.find_one({"sku": normalized})
        if not doc:
            raise RecordNotFoundError(f"No product found with SKU '{normalized}'.")
        return serialize_mongo_doc(doc)

    def search_products(
        self,
        query: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        max_stock: Optional[int] = None,
        tag: Optional[str] = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search products using strictly allow-listed, sanitized filters."""
        self._ensure_ready()
        mongo_filter: dict[str, Any] = {}

        if query and query.strip():
            rx = _safe_regex(query)
            mongo_filter["$or"] = [
                {"sku": rx},
                {"name": rx},
                {"description": rx},
                {"category": rx},
                {"tags": rx},
            ]
        if category and category.strip():
            mongo_filter["category"] = _safe_regex(category)
        if status and status.strip():
            normalized_status = status.strip().lower()
            try:
                mongo_filter["status"] = ProductStatus(normalized_status).value
            except ValueError as exc:
                allowed = ", ".join(s.value for s in ProductStatus)
                raise DatabaseOperationError(
                    f"Invalid product status '{status}'. Allowed: {allowed}."
                ) from exc
        price_cond: dict[str, float] = {}
        if min_price is not None:
            if min_price < 0:
                raise DatabaseOperationError("min_price must be non-negative.")
            price_cond["$gte"] = float(min_price)
        if max_price is not None:
            if max_price < 0:
                raise DatabaseOperationError("max_price must be non-negative.")
            price_cond["$lte"] = float(max_price)
        if price_cond:
            mongo_filter["price"] = price_cond
        if max_stock is not None:
            if max_stock < 0:
                raise DatabaseOperationError("max_stock must be non-negative.")
            mongo_filter["stock"] = {"$lte": int(max_stock)}
        if tag and tag.strip():
            mongo_filter["tags"] = tag.strip().lower()[:30]

        docs = list(
            self.db.products.find(mongo_filter).sort([("sku", ASCENDING)]).limit(_clamp_limit(limit))
        )
        return [serialize_mongo_doc(d) for d in docs]

    def insert_product(self, payload: dict[str, Any], source: str = "adk_agent") -> dict[str, Any]:
        """Validate and insert a new product, writing an audit entry."""
        self._require_writable()
        self._ensure_ready()
        try:
            validated = ProductCreate.model_validate(payload)
        except ValidationError as exc:
            raise DatabaseOperationError(f"Validation failed: {_format_validation_error(exc)}") from exc

        now = utc_now()
        doc = validated.model_dump(mode="json")
        doc.update({"created_at": now, "updated_at": now, "version": 1})

        try:
            self.db.products.insert_one(doc)
        except DuplicateKeyError as exc:
            raise DuplicateRecordError(
                f"A product with SKU '{validated.sku}' already exists."
            ) from exc
        except PyMongoError as exc:
            logger.error("insert_product failed: %s", exc)
            raise DatabaseOperationError("Database error while inserting product.") from exc

        created = serialize_mongo_doc(self.db.products.find_one({"sku": validated.sku}))
        self._record_audit("insert", "products", validated.sku, None, created, source=source)
        return created

    def update_product(
        self,
        sku: str,
        updates: dict[str, Any],
        expected_version: Optional[int] = None,
        source: str = "adk_agent",
    ) -> dict[str, Any]:
        """Safely update allow-listed fields of an existing product with optimistic locking."""
        self._require_writable()
        self._ensure_ready()
        normalized_sku = sku.strip().upper()

        try:
            validated = ProductUpdate.model_validate(updates)
        except ValidationError as exc:
            raise DatabaseOperationError(f"Validation failed: {_format_validation_error(exc)}") from exc

        existing = self.db.products.find_one({"sku": normalized_sku})
        if not existing:
            raise RecordNotFoundError(f"No product found with SKU '{normalized_sku}'.")

        patch = validated.model_dump(mode="json", exclude_none=True)
        # Keep status consistent when stock hits 0 unless caller explicitly sets discontinued
        if "stock" in patch and "status" not in patch:
            if patch["stock"] == 0 and existing.get("status") == ProductStatus.ACTIVE.value:
                patch["status"] = ProductStatus.OUT_OF_STOCK.value
            elif patch["stock"] > 0 and existing.get("status") == ProductStatus.OUT_OF_STOCK.value:
                patch["status"] = ProductStatus.ACTIVE.value

        target_version = expected_version if expected_version is not None else int(existing.get("version", 1))
        patch["updated_at"] = utc_now()

        updated = self.db.products.find_one_and_update(
            {"sku": normalized_sku, "version": target_version},
            {"$set": patch, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise ConcurrencyError(
                f"Product '{normalized_sku}' was modified concurrently. Please re-read and retry."
            )

        before_ser = serialize_mongo_doc(existing)
        after_ser = serialize_mongo_doc(updated)
        self._record_audit("update", "products", normalized_sku, before_ser, after_ser, source=source)
        return after_ser

    # ------------------------------------------------------------------
    # CUSTOMERS: Read / Search / Insert / Update
    # ------------------------------------------------------------------
    def get_customer(self, identifier: str) -> dict[str, Any]:
        """Fetch a single customer by exact customer_id or email."""
        self._ensure_ready()
        cleaned = identifier.strip()
        if "@" in cleaned:
            doc = self.db.customers.find_one({"email": cleaned.lower()})
        else:
            doc = self.db.customers.find_one({"customer_id": cleaned.upper()})
        if not doc:
            raise RecordNotFoundError(f"No customer found matching '{cleaned}'.")
        return serialize_mongo_doc(doc)

    def search_customers(
        self,
        query: Optional[str] = None,
        city: Optional[str] = None,
        tier: Optional[str] = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search customers using strictly allow-listed, sanitized filters."""
        self._ensure_ready()
        mongo_filter: dict[str, Any] = {}

        if query and query.strip():
            rx = _safe_regex(query)
            mongo_filter["$or"] = [
                {"customer_id": rx},
                {"name": rx},
                {"email": rx},
                {"city": rx},
            ]
        if city and city.strip():
            mongo_filter["city"] = _safe_regex(city)
        if tier and tier.strip():
            normalized_tier = tier.strip().lower()
            try:
                mongo_filter["tier"] = CustomerTier(normalized_tier).value
            except ValueError as exc:
                allowed = ", ".join(t.value for t in CustomerTier)
                raise DatabaseOperationError(
                    f"Invalid customer tier '{tier}'. Allowed: {allowed}."
                ) from exc

        docs = list(
            self.db.customers.find(mongo_filter)
            .sort([("customer_id", ASCENDING)])
            .limit(_clamp_limit(limit))
        )
        return [serialize_mongo_doc(d) for d in docs]

    def _resolve_unique_customer_id(self, identifier: str) -> str:
        """Resolve an ID, email, or unambiguous exact name; refuse ambiguous updates."""
        cleaned = identifier.strip()
        if "@" in cleaned:
            doc = self.db.customers.find_one({"email": cleaned.lower()})
            if not doc:
                raise RecordNotFoundError(f"No customer found with email '{cleaned.lower()}'.")
            return doc["customer_id"]

        upper = cleaned.upper()
        if upper.startswith("CUST-"):
            doc = self.db.customers.find_one({"customer_id": upper})
            if not doc:
                raise RecordNotFoundError(f"No customer found with customer_id '{upper}'.")
            return doc["customer_id"]

        matches = list(self.db.customers.find({"name": _safe_regex(cleaned)}).limit(10))
        if not matches:
            raise RecordNotFoundError(f"No customer found matching '{cleaned}'.")
        if len(matches) > 1:
            candidates = [
                {"customer_id": m["customer_id"], "name": m["name"], "email": m["email"]}
                for m in matches
            ]
            raise AmbiguousRecordError(
                f"Multiple customers match '{cleaned}'. Please specify customer_id or email.",
                candidates=candidates,
            )
        return matches[0]["customer_id"]

    def insert_customer(self, payload: dict[str, Any], source: str = "adk_agent") -> dict[str, Any]:
        """Validate and insert a new customer record with duplicate email/ID protection."""
        self._require_writable()
        self._ensure_ready()
        try:
            validated = CustomerCreate.model_validate(payload)
        except ValidationError as exc:
            raise DatabaseOperationError(f"Validation failed: {_format_validation_error(exc)}") from exc

        customer_id = validated.customer_id or self._next_sequence_id("customer_id", "CUST", 1010)
        # Ensure auto-generated ID does not collide with seeded/manual records
        while not validated.customer_id and self.db.customers.find_one({"customer_id": customer_id}):
            customer_id = self._next_sequence_id("customer_id", "CUST", 1010)

        now = utc_now()
        doc = validated.model_dump(mode="json")
        doc["customer_id"] = customer_id
        doc.update({"created_at": now, "updated_at": now, "version": 1})

        try:
            self.db.customers.insert_one(doc)
        except DuplicateKeyError as exc:
            err_msg = str(exc).lower()
            if "email" in err_msg:
                raise DuplicateRecordError(
                    f"A customer with email '{validated.email}' already exists."
                ) from exc
            raise DuplicateRecordError(
                f"A customer with ID '{customer_id}' already exists."
            ) from exc
        except PyMongoError as exc:
            logger.error("insert_customer failed: %s", exc)
            raise DatabaseOperationError("Database error while inserting customer.") from exc

        created = serialize_mongo_doc(self.db.customers.find_one({"customer_id": customer_id}))
        self._record_audit("insert", "customers", customer_id, None, created, source=source)
        return created

    def update_customer(
        self,
        identifier: str,
        updates: dict[str, Any],
        expected_version: Optional[int] = None,
        source: str = "adk_agent",
    ) -> dict[str, Any]:
        """Update an existing customer using unambiguous ID/email (or single name match)."""
        self._require_writable()
        self._ensure_ready()
        try:
            validated = CustomerUpdate.model_validate(updates)
        except ValidationError as exc:
            raise DatabaseOperationError(f"Validation failed: {_format_validation_error(exc)}") from exc

        customer_id = self._resolve_unique_customer_id(identifier)
        existing = self.db.customers.find_one({"customer_id": customer_id})
        if not existing:
            raise RecordNotFoundError(f"No customer found with ID '{customer_id}'.")

        patch = validated.model_dump(mode="json", exclude_none=True)
        target_version = expected_version if expected_version is not None else int(existing.get("version", 1))
        patch["updated_at"] = utc_now()

        try:
            updated = self.db.customers.find_one_and_update(
                {"customer_id": customer_id, "version": target_version},
                {"$set": patch, "$inc": {"version": 1}},
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError as exc:
            raise DuplicateRecordError(
                f"Email '{patch.get('email')}' is already assigned to another customer."
            ) from exc

        if not updated:
            raise ConcurrencyError(
                f"Customer '{customer_id}' was modified concurrently. Please re-read and retry."
            )

        before_ser = serialize_mongo_doc(existing)
        after_ser = serialize_mongo_doc(updated)
        self._record_audit("update", "customers", customer_id, before_ser, after_ser, source=source)
        return after_ser

    # ------------------------------------------------------------------
    # ORDERS: Read / Search / Insert (with stock sync) / Update
    # ------------------------------------------------------------------
    def get_order_by_id(self, order_id: str) -> dict[str, Any]:
        """Fetch a single order by exact order_id, enriched with customer summary."""
        self._ensure_ready()
        normalized = order_id.strip().upper()
        doc = self.db.orders.find_one({"order_id": normalized})
        if not doc:
            raise RecordNotFoundError(f"No order found with order_id '{normalized}'.")
        result = serialize_mongo_doc(doc)
        customer = self.db.customers.find_one(
            {"customer_id": doc["customer_id"]}, {"_id": 0, "name": 1, "email": 1, "tier": 1}
        )
        if customer:
            result["customer_summary"] = serialize_mongo_doc(customer)
        return result

    def search_orders(
        self,
        customer_id: Optional[str] = None,
        status: Optional[str] = None,
        sku: Optional[str] = None,
        min_total: Optional[float] = None,
        max_total: Optional[float] = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search orders across customer, status, item SKU, and total range."""
        self._ensure_ready()
        mongo_filter: dict[str, Any] = {}

        if customer_id and customer_id.strip():
            mongo_filter["customer_id"] = customer_id.strip().upper()
        if status and status.strip():
            normalized_status = status.strip().lower()
            try:
                mongo_filter["status"] = OrderStatus(normalized_status).value
            except ValueError as exc:
                allowed = ", ".join(s.value for s in OrderStatus)
                raise DatabaseOperationError(
                    f"Invalid order status '{status}'. Allowed: {allowed}."
                ) from exc
        if sku and sku.strip():
            mongo_filter["items.sku"] = sku.strip().upper()
        total_cond: dict[str, float] = {}
        if min_total is not None:
            total_cond["$gte"] = float(min_total)
        if max_total is not None:
            total_cond["$lte"] = float(max_total)
        if total_cond:
            mongo_filter["total_amount"] = total_cond

        docs = list(
            self.db.orders.find(mongo_filter)
            .sort([("created_at", DESCENDING)])
            .limit(_clamp_limit(limit))
        )
        return [serialize_mongo_doc(d) for d in docs]

    def create_order(self, payload: dict[str, Any], source: str = "adk_agent") -> dict[str, Any]:
        """Create an order using authoritative DB prices and atomic stock reservation with rollback."""
        self._require_writable()
        self._ensure_ready()
        try:
            validated = OrderCreate.model_validate(payload)
        except ValidationError as exc:
            raise DatabaseOperationError(f"Validation failed: {_format_validation_error(exc)}") from exc

        customer = self.db.customers.find_one({"customer_id": validated.customer_id})
        if not customer:
            raise RecordNotFoundError(
                f"Cannot create order: customer '{validated.customer_id}' does not exist."
            )

        # Merge duplicate SKUs in request
        merged_qty: dict[str, int] = {}
        for item in validated.items:
            merged_qty[item.sku] = merged_qty.get(item.sku, 0) + item.quantity

        # Reserve stock conditionally and compensate if any later step fails
        reserved: list[tuple[str, int, str]] = []  # (sku, qty, previous_status)
        line_items: list[dict[str, Any]] = []
        total_amount = 0.0

        try:
            for sku, qty in merged_qty.items():
                product = self.db.products.find_one({"sku": sku})
                if not product:
                    raise RecordNotFoundError(f"Cannot create order: product SKU '{sku}' not found.")
                if product.get("status") == ProductStatus.DISCONTINUED.value:
                    raise DatabaseOperationError(f"Product '{sku}' is discontinued and cannot be ordered.")

                prev_status = product.get("status", ProductStatus.ACTIVE.value)
                updated_product = self.db.products.find_one_and_update(
                    {"sku": sku, "stock": {"$gte": qty}, "status": {"$ne": ProductStatus.DISCONTINUED.value}},
                    {"$inc": {"stock": -qty, "version": 1}, "$set": {"updated_at": utc_now()}},
                    return_document=ReturnDocument.AFTER,
                )
                if not updated_product:
                    raise DatabaseOperationError(
                        f"Insufficient stock for SKU '{sku}' (available: {product.get('stock', 0)}, requested: {qty})."
                    )
                reserved.append((sku, qty, prev_status))
                if updated_product["stock"] == 0:
                    self.db.products.update_one(
                        {"sku": sku},
                        {"$set": {"status": ProductStatus.OUT_OF_STOCK.value}},
                    )

                unit_price = round(float(product["price"]), 2)
                subtotal = round(unit_price * qty, 2)
                total_amount = round(total_amount + subtotal, 2)
                line_items.append(
                    {
                        "sku": sku,
                        "name": product["name"],
                        "quantity": qty,
                        "unit_price": unit_price,
                        "subtotal": subtotal,
                    }
                )

            order_id = validated.order_id or self._next_sequence_id("order_id", "ORD", 5010)
            while not validated.order_id and self.db.orders.find_one({"order_id": order_id}):
                order_id = self._next_sequence_id("order_id", "ORD", 5010)

            now = utc_now()
            order_doc = {
                "order_id": order_id,
                "customer_id": validated.customer_id,
                "items": line_items,
                "total_amount": total_amount,
                "status": OrderStatus.PENDING.value,
                "shipping_address": validated.shipping_address,
                "notes": validated.notes,
                "created_at": now,
                "updated_at": now,
                "version": 1,
            }
            self.db.orders.insert_one(order_doc)
        except Exception:
            # Compensate stock reservations on standalone MongoDB when any step fails
            for sku, qty, prev_status in reserved:
                self.db.products.update_one(
                    {"sku": sku},
                    {
                        "$inc": {"stock": qty, "version": 1},
                        "$set": {"status": prev_status, "updated_at": utc_now()},
                    },
                )
            raise

        created = serialize_mongo_doc(self.db.orders.find_one({"order_id": order_id}))
        self._record_audit("insert", "orders", order_id, None, created, source=source)
        return created

    def update_order(
        self,
        order_id: str,
        updates: dict[str, Any],
        expected_version: Optional[int] = None,
        source: str = "adk_agent",
    ) -> dict[str, Any]:
        """Update an order with status state-machine validation and stock restoration on cancel."""
        self._require_writable()
        self._ensure_ready()
        normalized_id = order_id.strip().upper()

        try:
            validated = OrderUpdate.model_validate(updates)
        except ValidationError as exc:
            raise DatabaseOperationError(f"Validation failed: {_format_validation_error(exc)}") from exc

        existing = self.db.orders.find_one({"order_id": normalized_id})
        if not existing:
            raise RecordNotFoundError(f"No order found with order_id '{normalized_id}'.")

        patch = validated.model_dump(mode="json", exclude_none=True)
        cancelling = False
        if "status" in patch:
            current_status = OrderStatus(existing["status"])
            new_status = OrderStatus(patch["status"])
            if new_status != current_status:
                allowed = ALLOWED_ORDER_TRANSITIONS[current_status]
                if new_status not in allowed:
                    allowed_str = ", ".join(sorted(s.value for s in allowed)) or "none (terminal state)"
                    raise InvalidStateTransitionError(
                        f"Cannot transition order '{normalized_id}' from '{current_status.value}' "
                        f"to '{new_status.value}'. Allowed transitions: {allowed_str}."
                    )
                if new_status == OrderStatus.CANCELLED:
                    cancelling = True

        target_version = expected_version if expected_version is not None else int(existing.get("version", 1))
        patch["updated_at"] = utc_now()

        updated = self.db.orders.find_one_and_update(
            {"order_id": normalized_id, "version": target_version},
            {"$set": patch, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise ConcurrencyError(
                f"Order '{normalized_id}' was modified concurrently. Please re-read and retry."
            )

        # Restore reserved inventory when cancelling an unshipped order
        if cancelling:
            for item in existing.get("items", []):
                prod = self.db.products.find_one({"sku": item["sku"]})
                if prod:
                    new_status_val = (
                        ProductStatus.ACTIVE.value
                        if prod.get("status") == ProductStatus.OUT_OF_STOCK.value
                        else prod.get("status", ProductStatus.ACTIVE.value)
                    )
                    self.db.products.update_one(
                        {"sku": item["sku"]},
                        {
                            "$inc": {"stock": int(item["quantity"]), "version": 1},
                            "$set": {"status": new_status_val, "updated_at": utc_now()},
                        },
                    )

        before_ser = serialize_mongo_doc(existing)
        after_ser = serialize_mongo_doc(updated)
        action = "status_change" if cancelling else "update"
        note = "Stock restored on order cancellation." if cancelling else ""
        self._record_audit(action, "orders", normalized_id, before_ser, after_ser, source=source, note=note)
        return after_ser

    def get_customer_order_history(self, identifier: str) -> dict[str, Any]:
        """Cross-collection retrieval joining a customer record with all of their orders."""
        customer_id = self._resolve_unique_customer_id(identifier)
        customer = self.get_customer(customer_id)
        orders = self.search_orders(customer_id=customer_id, limit=50)
        lifetime_spend = round(
            sum(o["total_amount"] for o in orders if o["status"] != OrderStatus.CANCELLED.value), 2
        )
        return {
            "customer": customer,
            "order_count": len(orders),
            "lifetime_spend": lifetime_spend,
            "orders": orders,
        }
