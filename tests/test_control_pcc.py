"""C-20261214-17 (PATCH /control/v1/tenants/{id}) and C-20261214-18 (drivers + subscription) with the HMAC guard bypassed."""
from datetime import date, timedelta
from decimal import Decimal

import pytest_asyncio

from app.constants import AccountStatus, Role
from app.database import SessionLocal
from app.main import app
from app.models import AdminAuditLog, DriverPremiumPayment, DriverProfile, Notification, Order, User, Vehicle, utcnow
from app.routers import control


@pytest_asyncio.fixture
async def pcc(client):
    app.dependency_overrides[control.guard] = lambda: None
    yield client
    app.dependency_overrides.pop(control.guard, None)


async def _seed() -> tuple[int, int]:
    async with SessionLocal() as db:
        c = User(full_name="Ali Customer", phone="+97333000001", password_hash="x", role=Role.CUSTOMER, account_status=AccountStatus.APPROVED, language="en")
        other = User(full_name="Other", phone="+97333000002", password_hash="x", role=Role.CUSTOMER, account_status=AccountStatus.APPROVED)
        d = User(full_name="Driver One", phone="+97334000001", password_hash="x", role=Role.DRIVER, account_status=AccountStatus.APPROVED,
                 language="ar", wallet_balance=Decimal("1.235"))
        db.add_all([c, other, d])
        await db.flush()
        now = utcnow()
        db.add(DriverProfile(user_id=d.id, license_number_encrypted="x", license_expiry_date=date(2099, 1, 1), license_document="k",
                             is_online=True, premium_until=now + timedelta(days=10)))
        db.add(Vehicle(driver_id=d.id, make="Toyota", model="Camry", year=2020, color="White", plate_number="12345", passenger_capacity=4))
        db.add(DriverPremiumPayment(id="p1", driver_id=d.id, plan_key="premium_1m", months=1, amount=Decimal("4"), vat=Decimal("0.4"),
                                    total=Decimal("4.4"), status="paid", paid_at=now - timedelta(days=20), method="BENEFIT", receipt_no="R-1"))
        for ft in (False, True):
            db.add(Order(customer_id=c.id, driver_id=d.id, service_type="PERSON", pickup_address="Seef", destination_address="Juffair",
                         order_status="COMPLETED", driver_earning=Decimal("2.5"), price_per_unit=Decimal("0.1"), unit_duration_seconds=60, min_price=Decimal("1"), completed_at=now, finance_test=ft))
        await db.commit()
        return c.id, d.id


async def test_patch_tenant(pcc):
    cid, _ = await _seed()
    r = await pcc.patch(f"/control/v1/tenants/{cid}", json={"phone": "33001122"})
    assert r.status_code == 422 and r.json()["code"] == "INVALID_PHONE"
    r = await pcc.patch(f"/control/v1/tenants/{cid}", json={"phone": "+97333000002"})
    assert r.status_code == 409 and r.json()["code"] == "PHONE_TAKEN"
    assert (await pcc.patch(f"/control/v1/tenants/{cid}", json={"email": "bad"})).json()["code"] == "INVALID_EMAIL"
    assert (await pcc.patch(f"/control/v1/tenants/{cid}", json={"country": "BHR"})).json()["code"] == "INVALID_COUNTRY"
    assert (await pcc.patch(f"/control/v1/tenants/{cid}", json={"language": "fr"})).json()["code"] == "INVALID_LANGUAGE"
    r = await pcc.patch(f"/control/v1/tenants/{cid}", json={"name": "  Ali  Hasan ", "phone": "+973 3300 9999", "language": "ar",
                                                            "email": "a@b.co", "country": "BH", "cr_number": "1", "unknown": 1})
    assert r.status_code == 200, r.text
    got = await pcc.get(f"/control/v1/tenants/{cid}")
    assert r.json() == got.json()
    assert r.json()["name"] == "Ali Hasan" and r.json()["phone"] == "+97333009999"
    async with SessionLocal() as db:
        u = await db.get(User, cid)
        assert u.language == "ar"
        row = (await db.execute(AdminAuditLog.__table__.select().where(AdminAuditLog.action == "PCC_TENANT_EDITED"))).first()
        assert row.reason == "edited by owner from PCC" and "cr_number" in row.details["ignored"]


async def test_drivers_list_detail_and_subscription(pcc):
    _, did = await _seed()
    r = await pcc.get("/control/v1/drivers", params={"q": "12345"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    d = body["items"][0]
    assert d["id"] == str(did) and d["status"] == "active" and d["online"] is True
    assert d["vehicle"] == {"type": "SEDAN", "plate": "12345", "model": "Toyota Camry 2020", "color": "White"}
    assert d["trips_total"] == 2 and d["trips_month"] == 2 and d["earnings_month"] == 2.5  # finance_test trip excluded from earnings
    assert d["wallet_balance"] == 1.235 and d["rating"] is None and d["area"] is None
    s = d["subscription"]
    assert s["plan"] == "premium_1m" and s["status"] == "active" and s["price"] == 4.0 and s["auto_renew"] is False
    assert (await pcc.get("/control/v1/drivers", params={"status": "suspended"})).json()["total"] == 0
    assert (await pcc.get("/control/v1/drivers", params={"status": "nope"})).json()["code"] == "INVALID_STATUS"

    full = (await pcc.get(f"/control/v1/drivers/{did}")).json()
    assert {x["type"] for x in full["documents"]} == {"DRIVING_LICENSE", "ID_CARD"}
    assert full["subscription_history"][0]["receipt_no"] == "R-1" and full["payments"][0]["amount"] == 4.4
    assert len(full["trips_recent"]) == 2 and full["notes"] is None

    r = await pcc.post(f"/control/v1/drivers/{did}/subscription", json={"action": "suspend"})
    assert r.status_code == 422 and r.json()["code"] == "REASON_REQUIRED"
    r = await pcc.post(f"/control/v1/drivers/{did}/subscription", json={"action": "suspend", "reason": "Documents check"})
    assert r.status_code == 200, r.text
    assert r.json()["subscription"]["status"] == "suspended" and "Documents check" in r.json()["notes"]
    async with SessionLocal() as db:
        n = (await db.execute(Notification.__table__.select().where(Notification.user_id == did))).first()
        assert n.message == "أوقفت وصلي اشتراكك المميز. السبب: Documents check"  # driver's saved language: ar
    r = await pcc.post(f"/control/v1/drivers/{did}/subscription", json={"action": "renew", "days": 5})
    r = await pcc.post(f"/control/v1/drivers/{did}/subscription", json={"action": "activate"})
    sub = r.json()["subscription"]
    assert sub["status"] == "active"
    async with SessionLocal() as db:
        p = (await db.execute(DriverProfile.__table__.select().where(DriverProfile.user_id == did))).first()
        left = (p.premium_until.replace(tzinfo=None) - utcnow().replace(tzinfo=None)).days
        assert 14 <= left <= 15  # 10 days kept through the suspension + 5 renewed
    r = await pcc.post(f"/control/v1/drivers/{did}/subscription", json={"action": "change_plan", "plan": "premium_3m"})
    assert r.json()["subscription"]["plan"] == "premium_3m" and r.json()["subscription"]["plan_name"] == "Premium 3 months"
    assert (await pcc.post(f"/control/v1/drivers/{did}/subscription", json={"action": "x"})).json()["code"] == "INVALID_ACTION"
    assert (await pcc.get("/control/v1/drivers/999999")).json()["code"] == "DRIVER_NOT_FOUND"


async def test_manifest_has_drivers(pcc):
    m = (await pcc.get("/control/v1/manifest")).json()
    assert {"id": "drivers", "label": "Drivers", "type": "drivers"}.items() <= next(s for s in m["sections"] if s["id"] == "drivers").items()
