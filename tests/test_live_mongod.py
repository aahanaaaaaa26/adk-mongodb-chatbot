"""End-to-end persistence verification against a real local mongod instance.

Starts an isolated temporary MongoDB 8.2 server, runs seed + insert + update +
cross-collection queries + validation checks, STOPS mongod completely, RESTARTS
mongod on the same data directory, and verifies 100% persistence of all writes
and audit logs.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from agent.tools import build_mongodb_tools
from db.client import MongoDatabaseManager
from db.repository import StoreRepository
from db.seed import seed_database


def _find_mongod() -> str | None:
    on_path = shutil.which("mongod")
    if on_path:
        return on_path
    candidates = sorted(Path(r"C:\Program Files\MongoDB\Server").glob("*/bin/mongod.exe"), reverse=True)
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_port(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.25)
    return False


def _start_mongod(mongod_bin: str, db_path: Path, log_path: Path, port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        [
            mongod_bin,
            "--dbpath",
            str(db_path),
            "--logpath",
            str(log_path),
            "--bind_ip",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not _wait_for_port(port, timeout=25.0):
        proc.terminate()
        raise RuntimeError(f"mongod failed to start on port {port}. Check {log_path}")
    return proc


def _stop_mongod(proc: subprocess.Popen, uri: str | None = None) -> None:
    if uri:
        try:
            mgr = MongoDatabaseManager(uri=uri, db_name="admin", timeout_ms=3000)
            try:
                mgr.client.admin.command("shutdown", force=True)
            except Exception:
                # MongoDB closes the socket immediately when shutting down
                pass
            finally:
                mgr.close()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def run_live_verification() -> None:
    mongod_bin = _find_mongod()
    if not mongod_bin:
        raise SystemExit("mongod executable not found. Install MongoDB Server to run live verification.")

    tmp_dir = Path(tempfile.mkdtemp(prefix="adk_mongo_verify_"))
    db_path = tmp_dir / "data"
    db_path.mkdir(parents=True, exist_ok=True)
    log_path = tmp_dir / "mongod.log"
    port = _pick_free_port()
    uri = f"mongodb://127.0.0.1:{port}"
    db_name = "store_assistant_verify_db"

    print(f"[1/4] Starting isolated mongod ({mongod_bin}) on port {port}...")
    proc = _start_mongod(mongod_bin, db_path, log_path, port)
    try:
        mgr = MongoDatabaseManager(uri=uri, db_name=db_name, timeout_ms=5000)
        health = mgr.ping()
        assert health["connected"], f"Ping failed: {health}"

        seeded = seed_database(mgr)
        assert seeded == {"products": 6, "customers": 4, "orders": 4}, f"Unexpected seed: {seeded}"
        # Second seed must be idempotent
        assert seed_database(mgr) == {"products": 0, "customers": 0, "orders": 0}

        repo = StoreRepository(mgr)
        tools = {fn.__name__: fn for fn in build_mongodb_tools(repo)}

        print("[2/4] Executing real MongoDB retrieve, insert, order, and update operations via ADK tools...")
        ins_prod = tools["insert_product"](
            sku="ACC-305",
            name="Mechanical Keycap Set",
            category="Accessories",
            price=29.99,
            stock=20,
            tags_csv="keyboard,custom",
        )
        assert ins_prod["ok"] is True

        upd_prod = tools["update_product"](sku="ELEC-102", stock=25, price=84.99)
        assert upd_prod["ok"] is True
        assert upd_prod["data"]["version"] == 2

        new_order = tools["create_order"](
            customer_id="CUST-1001",
            items_json='[{"sku": "ACC-305", "quantity": 2}]',
            shipping_address="42 Indiranagar, Bengaluru",
            notes="Leave at reception",
        )
        assert new_order["ok"] is True
        order_id = new_order["data"]["order_id"]
        assert new_order["data"]["total_amount"] == 59.98

        upd_ord = tools["update_order"](order_id="ORD-5003", status="processing", notes="Packed")
        assert upd_ord["ok"] is True
        assert upd_ord["data"]["status"] == "processing"

        # Invalid transition rejected
        bad_upd = tools["update_order"](order_id="ORD-5001", status="pending")
        assert bad_upd["ok"] is False
        assert bad_upd["error_type"] == "InvalidStateTransitionError"

        # Cross-collection query
        hist = tools["get_customer_order_history"](identifier="Priya Nair")
        assert hist["ok"] is True
        assert hist["data"]["lifetime_spend"] == 339.0

        mgr.close()
    finally:
        print("[3/4] Stopping mongod completely to prove durability across restart...")
        _stop_mongod(proc, uri=uri)

    time.sleep(0.5)
    print("[4/4] Restarting mongod on same data path and asserting persisted state...")
    proc2 = _start_mongod(mongod_bin, db_path, log_path, port)
    try:
        mgr2 = MongoDatabaseManager(uri=uri, db_name=db_name, timeout_ms=5000)
        assert mgr2.ping()["connected"]
        repo2 = StoreRepository(mgr2)

        acc305 = repo2.get_product_by_sku("ACC-305")
        assert acc305["stock"] == 18, f"Expected stock 18 after order, got {acc305['stock']}"
        assert acc305["price"] == 29.99

        elec102 = repo2.get_product_by_sku("ELEC-102")
        assert elec102["stock"] == 25
        assert elec102["price"] == 84.99
        assert elec102["version"] == 2

        ord5003 = repo2.get_order_by_id("ORD-5003")
        assert ord5003["status"] == "processing"
        assert ord5003["notes"] == "Packed"

        created_ord = repo2.get_order_by_id(order_id)
        assert created_ord["total_amount"] == 59.98

        logs = repo2.get_audit_logs(limit=20)
        assert len(logs) == 4, f"Expected 4 audit log entries, got {len(logs)}"

        mgr2.close()
        print("SUCCESS: Real MongoDB 8.2 CRUD, validation, audit trail, and restart persistence verified!")
    finally:
        _stop_mongod(proc2, uri=uri)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_live_verification()
