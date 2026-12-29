"""Thread-safe MongoDB connection manager, indexing, and safe serialization."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database
from pymongo.errors import ConnectionFailure, PyMongoError, ServerSelectionTimeoutError

from config import redact_mongo_uri

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Return a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def serialize_mongo_doc(value: Any) -> Any:
    """Recursively convert MongoDB/BSON types (ObjectId, datetime) into JSON-safe values."""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    if isinstance(value, dict):
        return {k: serialize_mongo_doc(v) for k, v in value.items()}
    if isinstance(value, list):
        return [serialize_mongo_doc(item) for item in value]
    return value


class MongoDatabaseManager:
    """Manages a single pooled MongoClient, health checks, and schema indexes."""

    def __init__(self, uri: str, db_name: str, timeout_ms: int = 5000) -> None:
        if not uri or not uri.strip():
            raise ValueError("MONGODB_URI must not be empty.")
        if not db_name or not db_name.strip():
            raise ValueError("MONGODB_DB_NAME must not be empty.")

        self.uri = uri.strip()
        self.safe_uri = redact_mongo_uri(self.uri)
        self.db_name = db_name.strip()
        self.timeout_ms = timeout_ms
        self._indexes_initialized = False

        self.client: MongoClient = MongoClient(
            self.uri,
            serverSelectionTimeoutMS=self.timeout_ms,
            connectTimeoutMS=self.timeout_ms,
            socketTimeoutMS=max(self.timeout_ms, 10_000),
            retryWrites=True,
            journal=True,
            tz_aware=True,
        )
        self.db: Database = self.client[self.db_name]

    def ping(self) -> dict[str, Any]:
        """Check live database connectivity without exposing credentials."""
        try:
            self.client.admin.command("ping")
            return {
                "connected": True,
                "database": self.db_name,
                "uri": self.safe_uri,
                "error": None,
            }
        except (ServerSelectionTimeoutError, ConnectionFailure) as exc:
            logger.warning("MongoDB connection failed (%s): %s", self.safe_uri, exc)
            return {
                "connected": False,
                "database": self.db_name,
                "uri": self.safe_uri,
                "error": f"Unable to reach MongoDB at {self.safe_uri}. Verify the server is running.",
            }
        except PyMongoError as exc:
            logger.warning("MongoDB ping error: %s", exc)
            return {
                "connected": False,
                "database": self.db_name,
                "uri": self.safe_uri,
                "error": "MongoDB authentication or protocol error. Check MONGODB_URI.",
            }

    def ensure_indexes(self) -> None:
        """Create unique and query-performance indexes idempotently."""
        if self._indexes_initialized:
            return
        # Products indexes
        self.db.products.create_index([("sku", ASCENDING)], unique=True, name="uniq_product_sku")
        self.db.products.create_index([("category", ASCENDING)], name="idx_product_category")
        self.db.products.create_index([("name", ASCENDING)], name="idx_product_name")
        self.db.products.create_index([("status", ASCENDING)], name="idx_product_status")

        # Customers indexes
        self.db.customers.create_index(
            [("customer_id", ASCENDING)], unique=True, name="uniq_customer_id"
        )
        self.db.customers.create_index([("email", ASCENDING)], unique=True, name="uniq_customer_email")
        self.db.customers.create_index([("name", ASCENDING)], name="idx_customer_name")
        self.db.customers.create_index([("city", ASCENDING)], name="idx_customer_city")

        # Orders indexes
        self.db.orders.create_index([("order_id", ASCENDING)], unique=True, name="uniq_order_id")
        self.db.orders.create_index([("customer_id", ASCENDING)], name="idx_order_customer_id")
        self.db.orders.create_index([("status", ASCENDING)], name="idx_order_status")
        self.db.orders.create_index([("created_at", DESCENDING)], name="idx_order_created_at")

        # Audit logs index
        self.db.audit_logs.create_index([("timestamp", DESCENDING)], name="idx_audit_timestamp")
        self.db.audit_logs.create_index(
            [("collection", ASCENDING), ("record_key", ASCENDING)], name="idx_audit_record"
        )

        self._indexes_initialized = True

    def close(self) -> None:
        """Close underlying MongoClient connections gracefully."""
        self.client.close()
        self._indexes_initialized = False
