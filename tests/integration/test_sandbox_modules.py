from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.main import create_app
from quorum_api.sandbox_db import SandboxOMSReplacement, SandboxPaymentRefundDraft, SandboxTicket
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


def _make_isolated_client(db_path: Path) -> tuple[TestClient, sessionmaker]:
    db_url = f"sqlite:///{db_path.as_posix()}"
    settings.quorum_database_url = db_url
    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    cfg = Config(str(alembic_ini))
    command.upgrade(cfg, "head")

    eng = api_db.create_db_engine(db_url)
    session_factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    api_db.engine = eng
    api_db.SessionLocal = session_factory

    with session_factory() as session:
        seed_security_directory(session)
        seed_sandbox_data(session)

    app = create_app()
    return TestClient(app), session_factory


def test_seed_reproducibility_flagship_and_200_plus_cases(tmp_path: Path):
    db_a = tmp_path / "seed_a.db"
    db_b = tmp_path / "seed_b.db"
    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"

    def _seed_and_snapshot(path: Path):
        url = f"sqlite:///{path.as_posix()}"
        old_url = settings.quorum_database_url
        settings.quorum_database_url = url
        try:
            command.upgrade(Config(str(alembic_ini)), "head")
            eng = api_db.create_db_engine(url)
            sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
            with sf() as s:
                summary = seed_sandbox_data(s)
                tickets = s.query(SandboxTicket).order_by(SandboxTicket.ticket_id.asc()).all()
                snapshot = [
                    (t.ticket_id, t.customer_id, t.order_id, t.master_ticket_id, t.channel, t.scenario_label)
                    for t in tickets
                ]
            eng.dispose()
            return summary, snapshot
        finally:
            settings.quorum_database_url = old_url

    sum_a, snap_a = _seed_and_snapshot(db_a)
    sum_b, snap_b = _seed_and_snapshot(db_b)

    assert sum_a == sum_b
    assert sum_a["tickets"] >= 200
    assert snap_a == snap_b

    # Verify flagship #8841 web + chat duplicate pair
    by_id = {row[0]: row for row in snap_a}
    assert by_id["TKT-8841-WEB"][2] == "#8841"
    assert by_id["TKT-8841-WEB"][4] == "web_form"
    assert by_id["TKT-8841-CHAT"][3] == "TKT-8841-WEB"
    assert by_id["TKT-8841-CHAT"][4] == "chat"


def test_all_six_sandbox_modules_state_transitions_and_persistence(tmp_path: Path):
    old_url = settings.quorum_database_url
    db_path = tmp_path / "sandbox_modules.db"
    client, _sf = _make_isolated_client(db_path)
    hdr = login_headers(client, username="admin1@quorum.local")

    try:
        # 1. CRM module: list, filter, valid transition, optimistic concurrency, invalid transition
        crm_list = client.get(
            "/api/v1/sandbox/crm/customers",
            headers=hdr,
            params={"email": "priya.nair@example.invalid"},
        )
        assert crm_list.status_code == 200
        assert crm_list.json()["total"] == 1
        cust = crm_list.json()["items"][0]
        assert cust["customer_id"] == "CUST-1001"
        assert cust["email"].endswith("@example.invalid")

        bad_crm_stale = client.patch(
            "/api/v1/sandbox/crm/customers/CUST-1002/status",
            headers={**hdr, "Idempotency-Key": "crm-stale-1"},
            json={"account_status": "SUSPENDED", "expected_version": 99, "reason": "Stale test"},
        )
        assert bad_crm_stale.status_code == 409

        ok_crm = client.patch(
            "/api/v1/sandbox/crm/customers/CUST-1002/status",
            headers={**hdr, "Idempotency-Key": "crm-susp-1"},
            json={"account_status": "SUSPENDED", "expected_version": 1, "reason": "Fraud review pause"},
        )
        assert ok_crm.status_code == 200
        assert ok_crm.json()["account_status"] == "SUSPENDED"
        assert ok_crm.json()["version"] == 2

        # 2. OMS module: flagship #8841 (INR 54,990 = 5499000 minor), replacement & inventory update, invalid address update
        flagship_order = client.get("/api/v1/sandbox/oms/orders/%238841", headers=hdr)
        assert flagship_order.status_code == 200
        assert flagship_order.json()["total_minor"] == 5499000
        assert flagship_order.json()["currency"] == "INR"

        # Invalid address update on DELIVERED order #8841 -> 409
        bad_addr = client.patch(
            "/api/v1/sandbox/oms/orders/%238841/address",
            headers={**hdr, "Idempotency-Key": "addr-bad-1"},
            json={"shipping_address": "New Street 123, Mumbai", "expected_version": 1},
        )
        assert bad_addr.status_code == 409

        # Valid address update on PACKED order #8843
        ok_addr = client.patch(
            "/api/v1/sandbox/oms/orders/%238843/address",
            headers={**hdr, "Idempotency-Key": "addr-ok-1"},
            json={"shipping_address": "99 Church Street, Bengaluru 560001", "expected_version": 1},
        )
        assert ok_addr.status_code == 200
        assert ok_addr.json()["shipping_address"] == "99 Church Street, Bengaluru 560001"

        # Flagship replacement creation for #8841 decrements inventory (12 -> 11)
        inv_before = client.get(
            "/api/v1/sandbox/oms/inventory", headers=hdr, params={"sku": "SKU-LAP-X15"}
        ).json()["items"][0]
        assert inv_before["stock_on_hand"] == 12

        rep_resp = client.post(
            "/api/v1/sandbox/oms/replacements",
            headers={**hdr, "Idempotency-Key": "rep-8841-1"},
            json={
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "customer_id": "CUST-1001",
                "sku": "SKU-LAP-X15",
                "quantity": 1,
                "reason": "Damaged screen replacement",
            },
        )
        assert rep_resp.status_code == 201
        rep_id = rep_resp.json()["replacement_id"]

        # Replay with same Idempotency-Key returns same replacement_id; different payload -> 409
        rep_replay = client.post(
            "/api/v1/sandbox/oms/replacements",
            headers={**hdr, "Idempotency-Key": "rep-8841-1"},
            json={
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "customer_id": "CUST-1001",
                "sku": "SKU-LAP-X15",
                "quantity": 1,
                "reason": "Damaged screen replacement",
            },
        )
        assert rep_replay.status_code == 201
        assert rep_replay.json()["replacement_id"] == rep_id

        rep_conflict = client.post(
            "/api/v1/sandbox/oms/replacements",
            headers={**hdr, "Idempotency-Key": "rep-8841-1"},
            json={
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "customer_id": "CUST-1001",
                "sku": "SKU-LAP-X15",
                "quantity": 2,
                "reason": "Changed quantity",
            },
        )
        assert rep_conflict.status_code == 409

        # Out-of-stock replacement (#8847, SKU-OOS-CAM) -> 409
        oos_rep = client.post(
            "/api/v1/sandbox/oms/replacements",
            headers={**hdr, "Idempotency-Key": "rep-oos-1"},
            json={
                "order_id": "#8847",
                "ticket_id": "TKT-0001",
                "customer_id": "CUST-1005",
                "sku": "SKU-OOS-CAM",
                "quantity": 1,
                "reason": "Out of stock test",
            },
        )
        assert oos_rep.status_code == 409

        # 3. Billing module: invoice read & state transitions
        inv_resp = client.get("/api/v1/sandbox/billing/invoices/INV-8841", headers=hdr)
        assert inv_resp.status_code == 200
        assert inv_resp.json()["amount_minor"] == 5499000

        ok_bill = client.patch(
            "/api/v1/sandbox/billing/invoices/INV-8842/status",
            headers={**hdr, "Idempotency-Key": "bill-1"},
            json={"payment_status": "PARTIALLY_REFUNDED", "expected_version": 1},
        )
        assert ok_bill.status_code == 200
        bad_bill = client.patch(
            "/api/v1/sandbox/billing/invoices/INV-8842/status",
            headers={**hdr, "Idempotency-Key": "bill-bad-1"},
            json={"payment_status": "VOID", "expected_version": 2},
        )
        assert bad_bill.status_code == 409

        # 4. Carrier module: valid tracking event & invalid DELIVERED -> IN_TRANSIT transition
        bad_car = client.post(
            "/api/v1/sandbox/carrier/shipments/TRK-8841/events",
            headers={**hdr, "Idempotency-Key": "car-bad-1"},
            json={
                "status": "IN_TRANSIT",
                "location": "Hub",
                "description": "Invalid regression",
                "expected_version": 1,
            },
        )
        assert bad_car.status_code == 409

        ok_car = client.post(
            "/api/v1/sandbox/carrier/shipments/TRK-8846/events",
            headers={**hdr, "Idempotency-Key": "car-ok-1"},
            json={
                "status": "RETURNED_TO_SENDER",
                "location": "Bengaluru Hub",
                "description": "Returned after claim",
                "expected_version": 1,
            },
        )
        assert ok_car.status_code == 200
        assert ok_car.json()["shipment_status"] == "RETURNED_TO_SENDER"

        # 5. Ticketing module: pagination, filtering, valid & invalid transitions
        tkt_page = client.get(
            "/api/v1/sandbox/ticketing/tickets", headers=hdr, params={"limit": 10, "offset": 0}
        )
        assert tkt_page.status_code == 200
        assert tkt_page.json()["total"] == 210
        assert len(tkt_page.json()["items"]) == 10

        t1 = client.post(
            "/api/v1/sandbox/ticketing/tickets/TKT-8841-WEB/transition",
            headers={**hdr, "Idempotency-Key": "tkt-tr-1"},
            json={
                "to_status": "INVESTIGATING",
                "actor": "triage-bot",
                "reason": "Start investigation",
                "expected_version": 1,
            },
        )
        assert t1.status_code == 200
        t2 = client.post(
            "/api/v1/sandbox/ticketing/tickets/TKT-8841-WEB/transition",
            headers={**hdr, "Idempotency-Key": "tkt-tr-2"},
            json={
                "to_status": "RESOLVED",
                "actor": "verifier",
                "reason": "Verified replacement",
                "expected_version": 2,
            },
        )
        assert t2.status_code == 200
        t3 = client.post(
            "/api/v1/sandbox/ticketing/tickets/TKT-8841-WEB/transition",
            headers={**hdr, "Idempotency-Key": "tkt-tr-3"},
            json={
                "to_status": "CLOSED",
                "actor": "system",
                "reason": "Closed after proof",
                "expected_version": 3,
            },
        )
        assert t3.status_code == 200
        bad_t4 = client.post(
            "/api/v1/sandbox/ticketing/tickets/TKT-8841-WEB/transition",
            headers={**hdr, "Idempotency-Key": "tkt-tr-bad"},
            json={
                "to_status": "INVESTIGATING",
                "actor": "system",
                "reason": "Reopen terminal",
                "expected_version": 4,
            },
        )
        assert bad_t4.status_code == 409

        # 6. Payments module: eligibility, draft staging, dual approver check, no auto fund release
        elig = client.get("/api/v1/sandbox/payments/eligibility/%238845", headers=hdr)
        assert elig.status_code == 200
        assert elig.json()["eligible"] is True
        assert elig.json()["max_refundable_minor"] == 1850000

        # Missing Idempotency-Key rejected
        no_idem = client.post(
            "/api/v1/sandbox/payments/refund-drafts",
            headers=hdr,
            json={
                "order_id": "#8845",
                "invoice_id": "INV-8845",
                "ticket_id": "TKT-0001",
                "customer_id": "CUST-1004",
                "amount_minor": 1850000,
                "currency": "INR",
                "reason": "Monitor refund",
                "requires_second_approver": True,
            },
        )
        assert no_idem.status_code == 400

        draft = client.post(
            "/api/v1/sandbox/payments/refund-drafts",
            headers={**hdr, "Idempotency-Key": "pay-draft-1"},
            json={
                "order_id": "#8845",
                "invoice_id": "INV-8845",
                "ticket_id": "TKT-0001",
                "customer_id": "CUST-1004",
                "amount_minor": 1850000,
                "currency": "INR",
                "reason": "Monitor refund",
                "requires_second_approver": True,
            },
        )
        assert draft.status_code == 201
        assert draft.json()["status"] == "DRAFT"
        refund_id = draft.json()["refund_id"]

        # Same approver rejected for dual-approver draft
        bad_dual = client.patch(
            f"/api/v1/sandbox/payments/refund-drafts/{refund_id}/status",
            headers={**hdr, "Idempotency-Key": "pay-apr-bad"},
            json={
                "status": "APPROVED_FOR_EXTERNAL_RELEASE",
                "approver_id": "sup-1",
                "second_approver_id": "sup-1",
                "expected_version": 1,
            },
        )
        assert bad_dual.status_code == 422

        ok_dual = client.patch(
            f"/api/v1/sandbox/payments/refund-drafts/{refund_id}/status",
            headers={**hdr, "Idempotency-Key": "pay-apr-ok"},
            json={
                "status": "APPROVED_FOR_EXTERNAL_RELEASE",
                "approver_id": "sup-1",
                "second_approver_id": "sup-2",
                "expected_version": 1,
            },
        )
        assert ok_dual.status_code == 200
        assert ok_dual.json()["status"] == "APPROVED_FOR_EXTERNAL_RELEASE"

        # Simulate process restart: dispose engine & create brand-new engine/app against same DB file
        api_db.engine.dispose()
        fresh_eng = create_engine(
            f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}
        )
        fresh_sf = sessionmaker(bind=fresh_eng)
        api_db.engine = fresh_eng
        api_db.SessionLocal = fresh_sf
        fresh_client = TestClient(create_app())
        fresh_hdr = login_headers(fresh_client, username="admin1@quorum.local")

        inv_after_restart = fresh_client.get(
            "/api/v1/sandbox/oms/inventory", headers=fresh_hdr, params={"sku": "SKU-LAP-X15"}
        )
        assert inv_after_restart.json()["items"][0]["stock_on_hand"] == 11
        tkt_after_restart = fresh_client.get(
            "/api/v1/sandbox/ticketing/tickets/TKT-8841-WEB", headers=fresh_hdr
        )
        assert tkt_after_restart.json()["status"] == "CLOSED"
        assert "sandbox_oms_replacements" in set(inspect(fresh_eng).get_table_names())
        fresh_eng.dispose()
    finally:
        settings.quorum_database_url = old_url


def test_concurrent_requests_prevent_duplicate_replacements_and_refund_drafts(tmp_path: Path):
    old_url = settings.quorum_database_url
    db_path = tmp_path / "sandbox_concurrent.db"
    client, sf = _make_isolated_client(db_path)
    hdr = login_headers(client, username="admin1@quorum.local")

    try:
        # Concurrent replacement requests with distinct Idempotency-Keys for #8842
        def _fire_replacement(i: int) -> int:
            r = client.post(
                "/api/v1/sandbox/oms/replacements",
                headers={**hdr, "Idempotency-Key": f"conc-rep-{i}"},
                json={
                    "order_id": "#8842",
                    "ticket_id": "TKT-0002",
                    "customer_id": "CUST-1002",
                    "sku": "SKU-HUB-USBC",
                    "quantity": 1,
                    "reason": "Concurrent replacement test",
                },
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            rep_codes = list(pool.map(_fire_replacement, range(6)))

        assert rep_codes.count(201) == 1
        assert all(c in (201, 409) for c in rep_codes)

        # Concurrent refund draft requests with distinct Idempotency-Keys for #8845
        def _fire_refund(i: int) -> int:
            r = client.post(
                "/api/v1/sandbox/payments/refund-drafts",
                headers={**hdr, "Idempotency-Key": f"conc-ref-{i}"},
                json={
                    "order_id": "#8845",
                    "invoice_id": "INV-8845",
                    "ticket_id": "TKT-0005",
                    "customer_id": "CUST-1004",
                    "amount_minor": 1850000,
                    "currency": "INR",
                    "reason": "Concurrent refund draft test",
                    "requires_second_approver": True,
                },
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            ref_codes = list(pool.map(_fire_refund, range(6)))

        assert ref_codes.count(201) == 1
        assert all(c in (201, 409) for c in ref_codes)

        with sf() as s:
            assert (
                s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8842").count() == 1
            )
            assert (
                s.query(SandboxPaymentRefundDraft)
                .filter(SandboxPaymentRefundDraft.order_id == "#8845")
                .count()
                == 1
            )
    finally:
        api_db.engine.dispose()
        settings.quorum_database_url = old_url


def test_sandbox_strictly_disabled_in_production_mode(api_client, monkeypatch):
    hdr = login_headers(api_client, username="admin1@quorum.local")
    monkeypatch.setattr(settings, "quorum_env", "production")
    resp = api_client.get("/api/v1/sandbox/crm/customers", headers=hdr)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "HTTP_403"
