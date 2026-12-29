"""Typed Google ADK tool functions backed by the validated StoreRepository."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Optional

from pymongo.errors import PyMongoError

from db.repository import (
    AmbiguousRecordError,
    DatabaseOperationError,
    StoreRepository,
)

logger = logging.getLogger(__name__)


def _handle_tool_error(exc: Exception) -> dict[str, Any]:
    """Convert internal exceptions into safe, structured tool error payloads."""
    if isinstance(exc, AmbiguousRecordError):
        return {
            "ok": False,
            "error_type": "ambiguous_record",
            "error": str(exc),
            "candidates": exc.candidates,
        }
    if isinstance(exc, DatabaseOperationError):
        return {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    if isinstance(exc, PyMongoError):
        logger.error("MongoDB error in ADK tool: %s", exc)
        return {
            "ok": False,
            "error_type": "database_unavailable",
            "error": "Could not complete the MongoDB operation. Verify MongoDB is running and reachable.",
        }
    logger.exception("Unexpected error in ADK tool: %s", exc)
    return {
        "ok": False,
        "error_type": "unexpected_error",
        "error": "An unexpected internal error occurred while processing the request.",
    }


def build_mongodb_tools(repository: StoreRepository) -> list[Callable[..., dict[str, Any]]]:
    """Create ADK-compatible Python tool functions bound to the given StoreRepository."""

    # ------------------------------------------------------------------
    # Overview & Audit
    # ------------------------------------------------------------------
    def get_database_overview() -> dict[str, Any]:
        """Get live database summary counts, categories, low-stock count, and revenue totals.

        Returns:
            dict: Status flag (`ok`) and live store metrics directly from MongoDB.
        """
        try:
            return {"ok": True, "data": repository.get_database_overview()}
        except Exception as exc:
            return _handle_tool_error(exc)

    def get_recent_audit_logs(
        collection_name: Optional[str] = None,
        record_key: Optional[str] = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Retrieve immutable audit logs of recent insert and update operations.

        Args:
            collection_name: Optional filter: 'products', 'customers', or 'orders'.
            record_key: Optional exact record ID filter (e.g. 'ELEC-101', 'CUST-1001', 'ORD-5001').
            limit: Maximum number of audit entries to return (1-50, default 10).

        Returns:
            dict: Matching audit log entries with before/after snapshots and changed fields.
        """
        try:
            logs = repository.get_audit_logs(
                collection_name=collection_name,
                record_key=record_key,
                limit=limit,
            )
            return {"ok": True, "count": len(logs), "data": logs}
        except Exception as exc:
            return _handle_tool_error(exc)

    # ------------------------------------------------------------------
    # Products Tools
    # ------------------------------------------------------------------
    def get_product_by_sku(sku: str) -> dict[str, Any]:
        """Retrieve a single product record from MongoDB by its exact SKU.

        Args:
            sku: Product SKU code (e.g. 'ELEC-101').

        Returns:
            dict: The exact product document from MongoDB or an error if not found.
        """
        try:
            return {"ok": True, "data": repository.get_product_by_sku(sku)}
        except Exception as exc:
            return _handle_tool_error(exc)

    def search_products(
        query: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        max_stock: Optional[int] = None,
        tag: Optional[str] = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search and filter products stored in MongoDB.

        Args:
            query: Optional case-insensitive text search across SKU, name, description, category, tags.
            category: Optional category filter (e.g. 'Electronics', 'Furniture', 'Accessories').
            status: Optional status filter: 'active', 'out_of_stock', or 'discontinued'.
            min_price: Optional minimum price (inclusive).
            max_price: Optional maximum price (inclusive).
            max_stock: Optional maximum stock quantity (useful for low-stock queries).
            tag: Optional exact lowercase tag filter (e.g. 'audio', 'workspace').
            limit: Maximum number of records to return (1-50, default 20).

        Returns:
            dict: Matching product records and count.
        """
        try:
            items = repository.search_products(
                query=query,
                category=category,
                status=status,
                min_price=min_price,
                max_price=max_price,
                max_stock=max_stock,
                tag=tag,
                limit=limit,
            )
            return {"ok": True, "count": len(items), "data": items}
        except Exception as exc:
            return _handle_tool_error(exc)

    def insert_product(
        sku: str,
        name: str,
        category: str,
        price: float,
        stock: int,
        description: str = "",
        tags_csv: str = "",
        status: str = "active",
    ) -> dict[str, Any]:
        """Insert a new validated product into MongoDB.

        Args:
            sku: Unique uppercase SKU using A-Z, 0-9, '-', '_' (e.g. 'ELEC-205').
            name: Product display name (2-120 characters).
            category: Product category (e.g. 'Electronics', 'Furniture', 'Accessories').
            price: Unit price (must be > 0).
            stock: Initial stock quantity (integer >= 0).
            description: Optional short description.
            tags_csv: Optional comma-separated tags (e.g. 'usb-c,portable').
            status: One of 'active', 'out_of_stock', or 'discontinued'. Defaults to 'active'.

        Returns:
            dict: The persisted product document including version and timestamps.
        """
        try:
            tags = [t.strip() for t in tags_csv.split(",") if t.strip()] if tags_csv else []
            created = repository.insert_product(
                {
                    "sku": sku,
                    "name": name,
                    "category": category,
                    "price": price,
                    "stock": stock,
                    "description": description,
                    "tags": tags,
                    "status": status,
                }
            )
            return {"ok": True, "action": "inserted", "data": created}
        except Exception as exc:
            return _handle_tool_error(exc)

    def update_product(
        sku: str,
        name: Optional[str] = None,
        category: Optional[str] = None,
        price: Optional[float] = None,
        stock: Optional[int] = None,
        description: Optional[str] = None,
        tags_csv: Optional[str] = None,
        status: Optional[str] = None,
        expected_version: Optional[int] = None,
    ) -> dict[str, Any]:
        """Update specific allow-listed fields of an existing product in MongoDB.

        Args:
            sku: Exact SKU of the product to update (immutable key).
            name: Optional new product name.
            category: Optional new category.
            price: Optional new positive price.
            stock: Optional new non-negative stock quantity.
            description: Optional new description.
            tags_csv: Optional replacement comma-separated tag list.
            status: Optional new status: 'active', 'out_of_stock', or 'discontinued'.
            expected_version: Optional optimistic-locking version read before editing.

        Returns:
            dict: The updated product document as actually persisted in MongoDB.
        """
        try:
            patch: dict[str, Any] = {}
            if name is not None:
                patch["name"] = name
            if category is not None:
                patch["category"] = category
            if price is not None:
                patch["price"] = price
            if stock is not None:
                patch["stock"] = stock
            if description is not None:
                patch["description"] = description
            if tags_csv is not None:
                patch["tags"] = [t.strip() for t in tags_csv.split(",") if t.strip()]
            if status is not None:
                patch["status"] = status

            updated = repository.update_product(
                sku=sku,
                updates=patch,
                expected_version=expected_version,
            )
            return {"ok": True, "action": "updated", "data": updated}
        except Exception as exc:
            return _handle_tool_error(exc)

    # ------------------------------------------------------------------
    # Customers Tools
    # ------------------------------------------------------------------
    def get_customer(identifier: str) -> dict[str, Any]:
        """Retrieve a single customer by exact customer_id (e.g. 'CUST-1001') or email.

        Args:
            identifier: Exact customer_id or email address.

        Returns:
            dict: The persisted customer document or an error if not found.
        """
        try:
            return {"ok": True, "data": repository.get_customer(identifier)}
        except Exception as exc:
            return _handle_tool_error(exc)

    def search_customers(
        query: Optional[str] = None,
        city: Optional[str] = None,
        tier: Optional[str] = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search and filter customer records in MongoDB.

        Args:
            query: Optional case-insensitive search across customer_id, name, email, and city.
            city: Optional city filter.
            tier: Optional loyalty tier filter: 'standard', 'silver', 'gold', or 'platinum'.
            limit: Maximum number of records to return (1-50, default 20).

        Returns:
            dict: Matching customer records and count.
        """
        try:
            items = repository.search_customers(query=query, city=city, tier=tier, limit=limit)
            return {"ok": True, "count": len(items), "data": items}
        except Exception as exc:
            return _handle_tool_error(exc)

    def get_customer_order_history(identifier: str) -> dict[str, Any]:
        """Retrieve a customer profile combined with all of their orders and lifetime spend.

        Args:
            identifier: Customer ID (e.g. 'CUST-1001'), email address, or unambiguous customer name.

        Returns:
            dict: Customer details, order list, order count, and non-cancelled lifetime spend.
        """
        try:
            return {"ok": True, "data": repository.get_customer_order_history(identifier)}
        except Exception as exc:
            return _handle_tool_error(exc)

    def insert_customer(
        name: str,
        email: str,
        city: str,
        phone: str = "",
        tier: str = "standard",
        customer_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert a new validated customer record into MongoDB.

        Args:
            name: Full name (2-120 characters).
            email: Unique email address.
            city: City name.
            phone: Optional phone number.
            tier: One of 'standard', 'silver', 'gold', or 'platinum'. Defaults to 'standard'.
            customer_id: Optional unique ID matching 'CUST-XXXX'. Auto-generated if omitted.

        Returns:
            dict: The newly persisted customer record.
        """
        try:
            payload: dict[str, Any] = {
                "name": name,
                "email": email,
                "city": city,
                "phone": phone,
                "tier": tier,
            }
            if customer_id:
                payload["customer_id"] = customer_id
            created = repository.insert_customer(payload)
            return {"ok": True, "action": "inserted", "data": created}
        except Exception as exc:
            return _handle_tool_error(exc)

    def update_customer(
        identifier: str,
        name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        city: Optional[str] = None,
        tier: Optional[str] = None,
        expected_version: Optional[int] = None,
    ) -> dict[str, Any]:
        """Update specific fields of an existing customer record in MongoDB.

        Args:
            identifier: Customer ID (preferred), email address, or unique exact customer name.
            name: Optional new full name.
            email: Optional new unique email address.
            phone: Optional new phone number.
            city: Optional new city.
            tier: Optional new loyalty tier: 'standard', 'silver', 'gold', or 'platinum'.
            expected_version: Optional optimistic-locking version read before editing.

        Returns:
            dict: The updated customer record persisted in MongoDB.
        """
        try:
            patch: dict[str, Any] = {}
            if name is not None:
                patch["name"] = name
            if email is not None:
                patch["email"] = email
            if phone is not None:
                patch["phone"] = phone
            if city is not None:
                patch["city"] = city
            if tier is not None:
                patch["tier"] = tier

            updated = repository.update_customer(
                identifier=identifier,
                updates=patch,
                expected_version=expected_version,
            )
            return {"ok": True, "action": "updated", "data": updated}
        except Exception as exc:
            return _handle_tool_error(exc)

    # ------------------------------------------------------------------
    # Orders Tools
    # ------------------------------------------------------------------
    def get_order_by_id(order_id: str) -> dict[str, Any]:
        """Retrieve a single order by exact order_id enriched with customer summary.

        Args:
            order_id: Exact order ID (e.g. 'ORD-5001').

        Returns:
            dict: Full order document including items, total, status, and customer summary.
        """
        try:
            return {"ok": True, "data": repository.get_order_by_id(order_id)}
        except Exception as exc:
            return _handle_tool_error(exc)

    def search_orders(
        customer_id: Optional[str] = None,
        status: Optional[str] = None,
        sku: Optional[str] = None,
        min_total: Optional[float] = None,
        max_total: Optional[float] = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search and filter orders stored in MongoDB.

        Args:
            customer_id: Optional customer ID filter (e.g. 'CUST-1001').
            status: Optional status filter: 'pending', 'processing', 'shipped', 'delivered', 'cancelled'.
            sku: Optional product SKU filter to find orders containing that item.
            min_total: Optional minimum total order amount.
            max_total: Optional maximum total order amount.
            limit: Maximum number of records to return (1-50, default 20).

        Returns:
            dict: Matching order records and count.
        """
        try:
            items = repository.search_orders(
                customer_id=customer_id,
                status=status,
                sku=sku,
                min_total=min_total,
                max_total=max_total,
                limit=limit,
            )
            return {"ok": True, "count": len(items), "data": items}
        except Exception as exc:
            return _handle_tool_error(exc)

    def create_order(
        customer_id: str,
        items_json: str,
        shipping_address: str,
        notes: str = "",
        order_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create a new order in MongoDB, computing totals from authoritative DB prices and reserving stock.

        Args:
            customer_id: Existing customer ID (e.g. 'CUST-1001').
            items_json: JSON array of items, e.g. '[{"sku": "ELEC-101", "quantity": 2}]'.
            shipping_address: Delivery address (5-250 characters).
            notes: Optional delivery notes.
            order_id: Optional unique order ID matching 'ORD-XXXX'. Auto-generated if omitted.

        Returns:
            dict: The created order document with server-calculated totals and timestamps.
        """
        try:
            try:
                parsed_items = json.loads(items_json)
            except json.JSONDecodeError as exc:
                return {
                    "ok": False,
                    "error_type": "ValidationError",
                    "error": f"items_json must be valid JSON array of {{sku, quantity}} objects: {exc.msg}",
                }
            if not isinstance(parsed_items, list):
                return {
                    "ok": False,
                    "error_type": "ValidationError",
                    "error": "items_json must be a JSON array, e.g. '[{\"sku\": \"ELEC-101\", \"quantity\": 1}]'.",
                }
            payload: dict[str, Any] = {
                "customer_id": customer_id,
                "items": parsed_items,
                "shipping_address": shipping_address,
                "notes": notes,
            }
            if order_id:
                payload["order_id"] = order_id
            created = repository.create_order(payload)
            return {"ok": True, "action": "inserted", "data": created}
        except Exception as exc:
            return _handle_tool_error(exc)

    def update_order(
        order_id: str,
        status: Optional[str] = None,
        shipping_address: Optional[str] = None,
        notes: Optional[str] = None,
        expected_version: Optional[int] = None,
    ) -> dict[str, Any]:
        """Update an existing order's status, shipping address, or notes in MongoDB.

        Note: Order status follows a strict lifecycle:
        pending -> processing | cancelled
        processing -> shipped | cancelled
        shipped -> delivered
        Cancelling an order automatically restores reserved product stock.

        Args:
            order_id: Exact order ID (e.g. 'ORD-5003').
            status: Optional new status.
            shipping_address: Optional updated delivery address.
            notes: Optional updated order notes.
            expected_version: Optional optimistic-locking version read before editing.

        Returns:
            dict: The updated order document actually persisted in MongoDB.
        """
        try:
            patch: dict[str, Any] = {}
            if status is not None:
                patch["status"] = status
            if shipping_address is not None:
                patch["shipping_address"] = shipping_address
            if notes is not None:
                patch["notes"] = notes

            updated = repository.update_order(
                order_id=order_id,
                updates=patch,
                expected_version=expected_version,
            )
            return {"ok": True, "action": "updated", "data": updated}
        except Exception as exc:
            return _handle_tool_error(exc)

    return [
        get_database_overview,
        get_recent_audit_logs,
        get_product_by_sku,
        search_products,
        insert_product,
        update_product,
        get_customer,
        search_customers,
        get_customer_order_history,
        insert_customer,
        update_customer,
        get_order_by_id,
        search_orders,
        create_order,
        update_order,
    ]
