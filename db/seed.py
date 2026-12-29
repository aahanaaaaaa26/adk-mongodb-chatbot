"""Idempotent database seed script populating realistic sample records."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from config import load_settings
from db.client import MongoDatabaseManager, utc_now

SAMPLE_PRODUCTS: list[dict[str, Any]] = [
    {
        "sku": "ELEC-101",
        "name": "Wireless Noise-Cancelling Headphones",
        "category": "Electronics",
        "price": 149.99,
        "stock": 28,
        "description": "Over-ear Bluetooth 5.3 headphones with 35-hour battery life.",
        "tags": ["audio", "bluetooth", "bestseller"],
        "status": "active",
    },
    {
        "sku": "ELEC-102",
        "name": "USB-C Mechanical Keyboard",
        "category": "Electronics",
        "price": 89.50,
        "stock": 8,
        "description": "Compact 75% tactile mechanical keyboard with white backlight.",
        "tags": ["keyboard", "workspace", "usb-c"],
        "status": "active",
    },
    {
        "sku": "ELEC-103",
        "name": "4K Webcam Pro",
        "category": "Electronics",
        "price": 119.00,
        "stock": 0,
        "description": "Ultra HD webcam with dual noise-reducing microphones.",
        "tags": ["video", "remote-work"],
        "status": "out_of_stock",
    },
    {
        "sku": "HOME-201",
        "name": "Ergonomic Mesh Office Chair",
        "category": "Furniture",
        "price": 249.00,
        "stock": 12,
        "description": "Adjustable lumbar support chair with breathable mesh backrest.",
        "tags": ["chair", "ergonomic", "office"],
        "status": "active",
    },
    {
        "sku": "HOME-202",
        "name": "LED Desk Lamp with Wireless Charger",
        "category": "Furniture",
        "price": 45.00,
        "stock": 6,
        "description": "Dimmable eye-care desk lamp with integrated 10W Qi charging pad.",
        "tags": ["lighting", "workspace"],
        "status": "active",
    },
    {
        "sku": "ACC-301",
        "name": "Aluminum Laptop Stand",
        "category": "Accessories",
        "price": 34.99,
        "stock": 42,
        "description": "Foldable anodized aluminum riser compatible with 10-17 inch laptops.",
        "tags": ["laptop", "stand", "portable"],
        "status": "active",
    },
]

SAMPLE_CUSTOMERS: list[dict[str, Any]] = [
    {
        "customer_id": "CUST-1001",
        "name": "Aarav Sharma",
        "email": "aarav.sharma@example.com",
        "phone": "+91 98201 11223",
        "city": "Bengaluru",
        "tier": "gold",
    },
    {
        "customer_id": "CUST-1002",
        "name": "Priya Nair",
        "email": "priya.nair@example.com",
        "phone": "+91 98450 44556",
        "city": "Mumbai",
        "tier": "platinum",
    },
    {
        "customer_id": "CUST-1003",
        "name": "Rohan Verma",
        "email": "rohan.verma@example.com",
        "phone": "+91 98111 77889",
        "city": "Delhi",
        "tier": "standard",
    },
    {
        "customer_id": "CUST-1004",
        "name": "Ananya Iyer",
        "email": "ananya.iyer@example.com",
        "phone": "+91 97909 33445",
        "city": "Chennai",
        "tier": "silver",
    },
]

SAMPLE_ORDERS: list[dict[str, Any]] = [
    {
        "order_id": "ORD-5001",
        "customer_id": "CUST-1001",
        "items": [
            {
                "sku": "ELEC-101",
                "name": "Wireless Noise-Cancelling Headphones",
                "quantity": 1,
                "unit_price": 149.99,
                "subtotal": 149.99,
            },
            {
                "sku": "ACC-301",
                "name": "Aluminum Laptop Stand",
                "quantity": 2,
                "unit_price": 34.99,
                "subtotal": 69.98,
            },
        ],
        "total_amount": 219.97,
        "status": "delivered",
        "shipping_address": "42 Indiranagar 100ft Rd, Bengaluru",
        "notes": "Delivered at front desk.",
        "days_ago": 9,
    },
    {
        "order_id": "ORD-5002",
        "customer_id": "CUST-1002",
        "items": [
            {
                "sku": "HOME-201",
                "name": "Ergonomic Mesh Office Chair",
                "quantity": 1,
                "unit_price": 249.00,
                "subtotal": 249.00,
            }
        ],
        "total_amount": 249.00,
        "status": "shipped",
        "shipping_address": "18 Bandra West, Mumbai",
        "notes": "Express courier requested.",
        "days_ago": 4,
    },
    {
        "order_id": "ORD-5003",
        "customer_id": "CUST-1003",
        "items": [
            {
                "sku": "ELEC-102",
                "name": "USB-C Mechanical Keyboard",
                "quantity": 1,
                "unit_price": 89.50,
                "subtotal": 89.50,
            }
        ],
        "total_amount": 89.50,
        "status": "pending",
        "shipping_address": "7 Connaught Place, New Delhi",
        "notes": "Call before delivery.",
        "days_ago": 1,
    },
    {
        "order_id": "ORD-5004",
        "customer_id": "CUST-1002",
        "items": [
            {
                "sku": "HOME-202",
                "name": "LED Desk Lamp with Wireless Charger",
                "quantity": 2,
                "unit_price": 45.00,
                "subtotal": 90.00,
            }
        ],
        "total_amount": 90.00,
        "status": "processing",
        "shipping_address": "18 Bandra West, Mumbai",
        "notes": "Gift wrap requested.",
        "days_ago": 2,
    },
]


def seed_database(db_manager: MongoDatabaseManager) -> dict[str, int]:
    """Insert sample records idempotently (never overwrites existing user edits)."""
    db_manager.ensure_indexes()
    db = db_manager.db
    now = utc_now()
    inserted = {"products": 0, "customers": 0, "orders": 0}

    for prod in SAMPLE_PRODUCTS:
        res = db.products.update_one(
            {"sku": prod["sku"]},
            {"$setOnInsert": {**prod, "created_at": now, "updated_at": now, "version": 1}},
            upsert=True,
        )
        if res.upserted_id is not None:
            inserted["products"] += 1

    for cust in SAMPLE_CUSTOMERS:
        res = db.customers.update_one(
            {"customer_id": cust["customer_id"]},
            {"$setOnInsert": {**cust, "created_at": now, "updated_at": now, "version": 1}},
            upsert=True,
        )
        if res.upserted_id is not None:
            inserted["customers"] += 1

    for order in SAMPLE_ORDERS:
        days_ago = int(order.get("days_ago", 0))
        ts = now - timedelta(days=days_ago)
        order_copy = {
            **{k: v for k, v in order.items() if k != "days_ago"},
            "created_at": ts,
            "updated_at": ts,
            "version": 1,
        }
        res = db.orders.update_one(
            {"order_id": order["order_id"]},
            {"$setOnInsert": order_copy},
            upsert=True,
        )
        if res.upserted_id is not None:
            inserted["orders"] += 1

    # Ensure sequence counters start safely above seeded IDs
    db.counters.update_one({"_id": "customer_id"}, {"$max": {"seq": 1004}}, upsert=True)
    db.counters.update_one({"_id": "order_id"}, {"$max": {"seq": 5004}}, upsert=True)

    return inserted


if __name__ == "__main__":
    settings = load_settings()
    manager = MongoDatabaseManager(
        uri=settings.mongodb_uri,
        db_name=settings.mongodb_db_name,
        timeout_ms=settings.mongodb_timeout_ms,
    )
    try:
        health = manager.ping()
        if not health["connected"]:
            raise SystemExit(f"MongoDB connection failed: {health['error']}")
        counts = seed_database(manager)
        print(f"Seeded database '{settings.mongodb_db_name}' successfully: {counts}")
    finally:
        manager.close()
