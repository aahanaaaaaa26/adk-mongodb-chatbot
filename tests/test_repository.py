"""Unit tests for schemas, validation, concurrency, rollback, and security guards.

Uses a lightweight in-memory Mongo-compatible fake collection so unit tests run
fast anywhere without requiring a running MongoDB server. Real MongoDB 8.2
persistence is tested separately in `tests/test_live_mongod.py`.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config import redact_mongo_uri
from db.repository import (
    AmbiguousRecordError,
    ConcurrencyError,
    DatabaseOperationError,
    DuplicateRecordError,
    InvalidStateTransitionError,
    ReadOnlyModeError,
    RecordNotFoundError,
    StoreRepository,
)


def _match_filter(doc: dict[str, Any], flt: dict[str, Any]) -> bool:
    for key, cond in flt.items():
        if key == "$or":
            if not any(_match_filter(doc, sub) for sub in cond):
                return False
            continue
        # Support nested dot paths like "items.sku"
        parts = key.split(".")
        value: Any = doc
        exists = True
        for p in parts:
            if isinstance(value, list):
                value = [el.get(p) for el in value if isinstance(el, dict)]
            elif isinstance(value, dict) and p in value:
                value = value[p]
            else:
                exists = False
                value = None
                break

        if isinstance(cond, dict):
            if "$regex" in cond:
                flags = re.IGNORECASE if "i" in cond.get("$options", "") else 0
                pat = re.compile(cond["$regex"], flags)
                if isinstance(value, list):
                    if not any(isinstance(v, str) and pat.search(v) for v in value):
                        return False
                elif not (isinstance(value, str) and pat.search(value)):
                    return False
            if "$gte" in cond and (not exists or value < cond["$gte"]):
                return False
            if "$lte" in cond and (not exists or value > cond["$lte"]):
                return False
            if "$ne" in cond and value == cond["$ne"]:
                return False
        else:
            if isinstance(value, list):
                if cond not in value:
                    return False
            elif not exists or value != cond:
                return False
    return True


class _FakeCursor(list):
    def sort(self, spec):
        for field, direction in reversed(spec):
            reverse = direction < 0
            self.sort_in_place(field, reverse)
        return self

    def sort_in_place(self, field: str, reverse: bool) -> None:
        list.sort(self, key=lambda d: str(d.get(field, "")), reverse=reverse)

    def limit(self, n: int):
        return _FakeCursor(self[:n])


class _FakeCollection:
    def __init__(self, unique_fields: list[str] | None = None) -> None:
        self.docs: list[dict[str, Any]] = []
        self.unique_fields = unique_fields or []

    def create_index(self, *args, **kwargs) -> None:
        return None

    def _check_unique(self, doc: dict[str, Any], exclude_id: Any = None) -> None:
        for field in self.unique_fields:
            if field in doc:
                for other in self.docs:
                    if exclude_id is not None and other.get("_id") == exclude_id:
                        continue
                    if other.get(field) == doc[field]:
                        raise DuplicateKeyError(f"E11000 duplicate key error on field '{field}'")

    def find_one(self, flt: dict[str, Any], projection: dict[str, Any] | None = None):
        for doc in self.docs:
            if _match_filter(doc, flt):
                res = copy.deepcopy(doc)
                if projection:
                    if any(v == 1 for k, v in projection.items() if k != "_id"):
                        keep = {k for k, v in projection.items() if v == 1}
                        res = {k: v for k, v in res.items() if k in keep}
                    for k, v in projection.items():
                        if v == 0:
                            res.pop(k, None)
                return res
        return None

    def find(self, flt: dict[str, Any]):
        return _FakeCursor(copy.deepcopy(d) for d in self.docs if _match_filter(d, flt))

    def insert_one(self, doc: dict[str, Any]):
        new_doc = copy.deepcopy(doc)
        new_doc.setdefault("_id", ObjectId())
        self._check_unique(new_doc)
        self.docs.append(new_doc)
        return type("InsertRes", (), {"inserted_id": new_doc["_id"]})()

    def update_one(self, flt: dict[str, Any], update: dict[str, Any], upsert: bool = False):
        for doc in self.docs:
            if _match_filter(doc, flt):
                if "$set" in update:
                    doc.update(copy.deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, v in update["$inc"].items():
                        doc[k] = doc.get(k, 0) + v
                if "$max" in update:
                    for k, v in update["$max"].items():
                        doc[k] = max(doc.get(k, v), v)
                return type("UpdateRes", (), {"upserted_id": None, "modified_count": 1})()
        if upsert:
            new_doc = copy.deepcopy(flt)
            new_doc.setdefault("_id", ObjectId())
            if "$setOnInsert" in update:
                new_doc.update(copy.deepcopy(update["$setOnInsert"]))
            if "$max" in update:
                new_doc.update(copy.deepcopy(update["$max"]))
            self.docs.append(new_doc)
            return type("UpdateRes", (), {"upserted_id": new_doc["_id"], "modified_count": 0})()
        return type("UpdateRes", (), {"upserted_id": None, "modified_count": 0})()

    def find_one_and_update(
        self,
        flt: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
        return_document=ReturnDocument.BEFORE,
    ):
        for doc in self.docs:
            if _match_filter(doc, flt):
                before = copy.deepcopy(doc)
                candidate = copy.deepcopy(doc)
                if "$set" in update:
                    candidate.update(copy.deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, v in update["$inc"].items():
                        candidate[k] = candidate.get(k, 0) + v
                self._check_unique(candidate, exclude_id=doc["_id"])
                doc.clear()
                doc.update(candidate)
                return copy.deepcopy(doc if return_document == ReturnDocument.AFTER else before)
        return None

    def count_documents(self, flt: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if _match_filter(d, flt))

    def distinct(self, field: str) -> list[Any]:
        return list({d[field] for d in self.docs if field in d})

    def aggregate(self, pipeline: list[dict[str, Any]]):
        rows = list(self.docs)
        for stage in pipeline:
            if "$match" in stage:
                rows = [r for r in rows if _match_filter(r, stage["$match"])]
            elif "$group" in stage:
                g = stage["$group"]
                key_expr = g["_id"]
                buckets: dict[Any, list[dict[str, Any]]] = {}
                for r in rows:
                    k = None if key_expr is None else r.get(key_expr.lstrip("$"))
                    buckets.setdefault(k, []).append(r)
                out = []
                for k, items in buckets.items():
                    entry = {"_id": k}
                    for field, expr in g.items():
                        if field == "_id":
                            continue
                        if "$sum" in expr:
                            target = expr["$sum"]
                            entry[field] = sum(
                                target if isinstance(target, (int, float)) else r.get(target.lstrip("$"), 0)
                                for r in items
                            )
                    out.append(entry)
                rows = out
        return rows


class FakeDBManager:
    def __init__(self) -> None:
        self.db_name = "test_store_db"
        self.products = _FakeCollection(["sku"])
        self.customers = _FakeCollection(["customer_id", "email"])
        self.orders = _FakeCollection(["order_id"])
        self.audit_logs = _FakeCollection()
        self.counters = _FakeCollection(["_id"])
        self.db = self

    def __getitem__(self, name: str):
        return getattr(self, name)

    def ensure_indexes(self) -> None:
        return None


@pytest.fixture
def repo_env():
    mgr = FakeDBManager()
    state = {"read_only": False}
    repo = StoreRepository(mgr, read_only_provider=lambda: state["read_only"])
    # Seed baseline records
    repo.insert_product(
        {"sku": "ELEC-101", "name": "Headphones", "category": "Electronics", "price": 100.0, "stock": 5}
    )
    repo.insert_customer(
        {"customer_id": "CUST-1001", "name": "Alice Rao", "email": "alice.rao@example.com", "city": "Pune"}
    )
    repo.insert_customer(
        {"customer_id": "CUST-1002", "name": "Alice Mehta", "email": "alice.mehta@example.com", "city": "Delhi"}
    )
    return repo, mgr, state


def test_uri_credential_redaction():
    uri = "mongodb+srv://admin:s3cr3tP@ss@cluster0.example.mongodb.net/db?retryWrites=true"
    redacted = redact_mongo_uri(uri)
    assert "s3cr3t" not in redacted
    assert "admin" not in redacted
    assert "***:***" in redacted


def test_product_insert_validation_and_duplicate(repo_env):
    repo, _, _ = repo_env
    # Negative price rejected
    with pytest.raises(DatabaseOperationError, match="price"):
        repo.insert_product(
            {"sku": "ELEC-999", "name": "Bad Price", "category": "Electronics", "price": -10, "stock": 5}
        )
    # Unexpected field rejected (extra="forbid")
    with pytest.raises(DatabaseOperationError, match="(?i)extra"):
        repo.insert_product(
            {
                "sku": "ELEC-998",
                "name": "Extra",
                "category": "Electronics",
                "price": 10,
                "stock": 5,
                "__proto__": "evil",
            }
        )
    # Duplicate SKU rejected
    with pytest.raises(DuplicateRecordError):
        repo.insert_product(
            {"sku": "ELEC-101", "name": "Dup", "category": "Electronics", "price": 50, "stock": 1}
        )


def test_product_update_concurrency_and_auto_status(repo_env):
    repo, _, _ = repo_env
    updated = repo.update_product("elec-101", {"stock": 0, "price": 95.5}, expected_version=1)
    assert updated["stock"] == 0
    assert updated["status"] == "out_of_stock"
    assert updated["price"] == 95.5
    assert updated["version"] == 2

    # Stale version fails with ConcurrencyError
    with pytest.raises(ConcurrencyError):
        repo.update_product("ELEC-101", {"price": 80.0}, expected_version=1)

    # Restocking flips out_of_stock back to active
    restocked = repo.update_product("ELEC-101", {"stock": 10})
    assert restocked["status"] == "active"
    assert restocked["version"] == 3


def test_regex_injection_safely_escaped(repo_env):
    repo, _, _ = repo_env
    # Malicious regex pattern should return no matches rather than crashing or matching everything
    assert repo.search_products(query=".*") == []
    assert repo.search_products(query="(a+)+$") == []


def test_customer_disambiguation_blocks_ambiguous_update(repo_env):
    repo, _, _ = repo_env
    with pytest.raises(AmbiguousRecordError) as exc_info:
        repo.update_customer("Alice", {"city": "Goa"})
    assert len(exc_info.value.candidates) == 2

    # Exact ID succeeds cleanly
    updated = repo.update_customer("CUST-1001", {"city": "Goa"})
    assert updated["city"] == "Goa"


def test_order_creation_pricing_stock_rollback_and_cancel(repo_env):
    repo, _, _ = repo_env
    # Create second item with limited stock
    repo.insert_product(
        {"sku": "ACC-201", "name": "Stand", "category": "Accessories", "price": 20.0, "stock": 1}
    )

    # Attempting to order both when second lacks stock must roll back first item's stock!
    with pytest.raises(DatabaseOperationError, match="Insufficient stock"):
        repo.create_order(
            {
                "customer_id": "CUST-1001",
                "items": [{"sku": "ELEC-101", "quantity": 2}, {"sku": "ACC-201", "quantity": 5}],
                "shipping_address": "123 Main Street, Pune",
            }
        )
    assert repo.get_product_by_sku("ELEC-101")["stock"] == 5
    assert repo.get_product_by_sku("ACC-201")["stock"] == 1

    # Valid order calculates authoritative total and reserves stock
    order = repo.create_order(
        {
            "customer_id": "CUST-1001",
            "items": [{"sku": "ELEC-101", "quantity": 2}, {"sku": "ACC-201", "quantity": 1}],
            "shipping_address": "123 Main Street, Pune",
        }
    )
    assert order["total_amount"] == 220.0
    assert order["status"] == "pending"
    assert repo.get_product_by_sku("ELEC-101")["stock"] == 3
    assert repo.get_product_by_sku("ACC-201")["stock"] == 0
    assert repo.get_product_by_sku("ACC-201")["status"] == "out_of_stock"

    # Invalid jump pending -> delivered is blocked
    with pytest.raises(InvalidStateTransitionError):
        repo.update_order(order["order_id"], {"status": "delivered"})

    # Cancelling restores stock and status
    cancelled = repo.update_order(order["order_id"], {"status": "cancelled"})
    assert cancelled["status"] == "cancelled"
    assert repo.get_product_by_sku("ELEC-101")["stock"] == 5
    assert repo.get_product_by_sku("ACC-201")["stock"] == 1
    assert repo.get_product_by_sku("ACC-201")["status"] == "active"

    # Audit log captured inserts and status change
    logs = repo.get_audit_logs(collection_name="orders", record_key=order["order_id"])
    actions = {l["action"] for l in logs}
    assert {"insert", "status_change"}.issubset(actions)


def test_read_only_mode_blocks_all_writes(repo_env):
    repo, _, state = repo_env
    state["read_only"] = True

    # Reads still succeed
    assert repo.get_product_by_sku("ELEC-101")["sku"] == "ELEC-101"

    # Writes are blocked at repository boundary
    with pytest.raises(ReadOnlyModeError):
        repo.insert_product(
            {"sku": "NEW-1", "name": "Blocked", "category": "Test", "price": 10, "stock": 1}
        )
    with pytest.raises(ReadOnlyModeError):
        repo.update_product("ELEC-101", {"price": 999.0})
    with pytest.raises(ReadOnlyModeError):
        repo.insert_customer({"name": "Bob", "email": "bob@example.com", "city": "Mumbai"})


def test_missing_record_raises_not_found(repo_env):
    repo, _, _ = repo_env
    with pytest.raises(RecordNotFoundError):
        repo.get_product_by_sku("DOES-NOT-EXIST")
    with pytest.raises(RecordNotFoundError):
        repo.get_order_by_id("ORD-9999")
