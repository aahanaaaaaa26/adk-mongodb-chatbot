"""Unit tests verifying ADK tool wrappers, schemas, and structured error handling."""

from __future__ import annotations

from agent.tools import build_mongodb_tools
from db.repository import StoreRepository
from tests.test_repository import FakeDBManager


def _tools_by_name(read_only: bool = False):
    mgr = FakeDBManager()
    repo = StoreRepository(mgr, read_only_provider=lambda: read_only)
    tools = build_mongodb_tools(repo)
    return {fn.__name__: fn for fn in tools}, repo


def test_tool_suite_completeness():
    tools, _ = _tools_by_name()
    expected = {
        "get_database_overview",
        "get_recent_audit_logs",
        "get_product_by_sku",
        "search_products",
        "insert_product",
        "update_product",
        "get_customer",
        "search_customers",
        "get_customer_order_history",
        "insert_customer",
        "update_customer",
        "get_order_by_id",
        "search_orders",
        "create_order",
        "update_order",
    }
    assert expected == set(tools.keys())


def test_tools_roundtrip_crud_and_error_shaping():
    tools, _ = _tools_by_name()

    # Insert product & customer
    res_p = tools["insert_product"](
        sku="ACC-400",
        name="Laptop Sleeve",
        category="Accessories",
        price=25.0,
        stock=15,
        tags_csv="laptop, travel",
    )
    assert res_p["ok"] is True
    assert res_p["data"]["tags"] == ["laptop", "travel"]

    res_c = tools["insert_customer"](
        name="Meera Joshi",
        email="MEERA@example.com",
        city="Hyderabad",
        tier="silver",
    )
    assert res_c["ok"] is True
    cust_id = res_c["data"]["customer_id"]
    assert res_c["data"]["email"] == "meera@example.com"

    # Malformed items_json returns safe ValidationError payload
    bad_order = tools["create_order"](
        customer_id=cust_id,
        items_json="not-json",
        shipping_address="Hitech City, Hyderabad",
    )
    assert bad_order["ok"] is False
    assert bad_order["error_type"] == "ValidationError"

    # Valid order
    ok_order = tools["create_order"](
        customer_id=cust_id,
        items_json='[{"sku": "ACC-400", "quantity": 3}]',
        shipping_address="Hitech City, Hyderabad",
    )
    assert ok_order["ok"] is True
    assert ok_order["data"]["total_amount"] == 75.0

    # Cross-collection history
    hist = tools["get_customer_order_history"](identifier=cust_id)
    assert hist["ok"] is True
    assert hist["data"]["order_count"] == 1
    assert hist["data"]["lifetime_spend"] == 75.0


def test_tools_enforce_read_only_mode():
    tools, _ = _tools_by_name(read_only=True)
    res = tools["insert_product"](
        sku="RO-1", name="Blocked", category="Test", price=10.0, stock=1
    )
    assert res["ok"] is False
    assert res["error_type"] == "ReadOnlyModeError"
