"""PCC documents API for Wasaly student/employee subscriptions (C-20261211-11, section 6_pcc_documents_api).

PCC renders and stamps the contract and the receipts; Wasaly only sends the data and keeps the answers.
Signed exactly like POST /ingest/wasaly/events.
"""
import json
import time
from datetime import date

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Subscription, User
from . import command

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SCHOOL_DOC = "STUDENT_TRANSPORT_LICENSE"  # Traffic Directorate student transport licence (vehicle document type)


def _d(x) -> str:
    return x.strftime("%d/%m/%Y") if x else ""


async def _call(path: str, payload: dict) -> tuple[int, dict | bytes]:
    link = await command.get_link()
    if not link or not link.get("enabled"):
        return 503, {"code": "PCC_UNAVAILABLE"}
    full = f"/ingest/{command.SYSTEM_CODE}{path}"
    body = json.dumps(payload, ensure_ascii=False, default=str).encode()
    ts = str(int(time.time()))
    headers = {"Content-Type": "application/json", "X-Phoenix-Key": link["key_id"], "X-Phoenix-Timestamp": ts,
               "X-Phoenix-Signature": command.sign(link["secret"], "POST", full, body, ts)}
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(f"{link['command_url'].rstrip('/')}/api/v1{full}", content=body, headers=headers)
    except Exception:  # noqa: BLE001
        return 503, {"code": "PCC_UNAVAILABLE"}
    if r.headers.get("content-type", "").startswith("application/pdf"):
        return r.status_code, r.content
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def _lic(p) -> str:
    try:
        from ..security import decrypt
        return decrypt(p.license_number_encrypted) if p and p.license_number_encrypted else ""
    except Exception:  # noqa: BLE001
        return ""


def school_licence(driver: User, today: date | None = None):
    """The driver's approved, unexpired student transport licence document, else None."""
    today = today or date.today()
    v = driver.vehicle
    for d in reversed(v.documents if v else []):
        if d.document_type == SCHOOL_DOC:
            ok = str(d.review_status).upper().endswith("APPROVED") and (not d.expiry_date or d.expiry_date >= today)
            return d if ok else None
    return None


async def issue(db: AsyncSession, s: Subscription) -> dict:
    cust = await db.get(User, s.customer_id)
    drv = await db.get(User, s.driver_id) if s.driver_id else None
    v = drv.vehicle if drv else None
    p = drv.driver_profile if drv else None
    lic = school_licence(drv) if (drv and s.category == "SCHOOL") else None
    data = {
        "external_id": str(s.id), "subscription_type": "student" if s.category == "SCHOOL" else "employee",
        "customer_name": cust.full_name if cust else "", "customer_id_no": (cust.cpr_last3 and f"***{cust.cpr_last3}") or "",
        "customer_mobile": cust.phone or "" if cust else "", "customer_address": s.pickup_address, "customer_account_id": str(s.customer_id),
        "driver_name": drv.full_name if drv else "", "driver_id_no": (drv.cpr_last3 and f"***{drv.cpr_last3}") or "" if drv else "",
        "driver_mobile": (drv.phone or "") if drv else "", "driver_account_id": str(drv.id) if drv else "",
        "driving_licence_no": _lic(p), "transport_licence_no": "", "transport_licence_expiry": "",
        "vehicle_model": f"{getattr(v, 'make', '') or ''} {getattr(v, 'model', '') or ''} {getattr(v, 'year', '') or ''}".strip() if v else "",
        "vehicle_plate": getattr(v, "plate_number", "") or "" if v else "", "mulkiya_no": "",
        "pickup_point": s.pickup_address, "destination": s.destination_address, "trips": "return" if s.return_trip else "one_way",
        "days": [DAYS[i] for i in (s.weekdays or []) if 0 <= int(i) < 7], "pickup_time": s.pickup_time,
        "passengers_count": str(s.passengers_count or 1), "start_date": _d(s.starts_on),
        "monthly_price": f"{s.customer_total or s.monthly_price or 0:.3f}", "pay_day": "1"}
    if s.return_trip and s.return_time:
        data["return_time"] = s.return_time
    if s.category == "SCHOOL":
        data.update({"student_name": s.passenger_name or "", "school_name": s.school_name or "",
                     "student_transport_licence_no": getattr(lic, "document_number", "") or "" if lic else "",
                     "student_transport_licence_expiry": _d(lic.expiry_date) if lic else ""})
    else:
        data["employer_name"] = s.school_name or ""
    st, j = await _call("/contracts", {"kind": "wasaly_transport", "data": data})
    if st in (200, 201) and isinstance(j, dict) and j.get("ref"):
        s.contract_ref, s.contract_status = str(j["ref"])[:60], str(j.get("status") or "issued")[:12]
        s.contract_pdf_url = str(j.get("pdf_url") or "")[:500] or None
        s.contract_parties = []
    return {"status": st, "answer": j if isinstance(j, dict) else {}}


async def accept(db: AsyncSession, s: Subscription, party: str, account_id: int) -> dict:
    st, j = await _call("/contracts/accept", {"ref": s.contract_ref, "party": party, "account_id": str(account_id)})
    if st in (200, 201) and isinstance(j, dict):
        s.contract_status = str(j.get("status") or s.contract_status)[:12]
        s.contract_pdf_url = str(j.get("pdf_url") or s.contract_pdf_url or "")[:500] or None
        s.contract_parties = sorted({*(s.contract_parties or []), party})
    return {"status": st, "answer": j if isinstance(j, dict) else {}}


async def receipt(db: AsyncSession, s: Subscription, payment, period_start: date, period_end: date) -> None:
    """PCC issues the stamped receipt PDF (no signature); stored privately and listed for customer, driver and admin."""
    if not s.contract_ref:
        return
    no = f"WSL-{s.id}-{payment.id}"
    st, pdf = await _call("/contracts/receipt", {"ref": s.contract_ref, "payment": {
        "receipt_no": no, "amount": f"{payment.amount:.3f}" if getattr(payment, "amount", None) is not None else "",
        "period_start": _d(period_start), "period_end": _d(period_end), "payment_ref": str(getattr(payment, "id", "")),
        "method": str(getattr(payment, "payment_method", "") or "Phoenix Pay"), "paid_at": _d(date.today())}})
    if st == 200 and isinstance(pdf, bytes):
        from .files import put_bytes
        key = f"receipts/subscriptions/{s.id}/{no}.pdf"
        await put_bytes(key, pdf, "application/pdf")
        s.receipts = [*(s.receipts or []), {"receipt_no": no, "file_key": key, "period": [period_start.isoformat(), period_end.isoformat()]}]
    else:
        command.emit("warning", "subscription.receipt_failed", "Subscription receipt not issued", data={"subscription_id": s.id, "status": st})


# ---------------------------------------------------------------- PCC document register (C-20261215-06) ----------
async def issue_number(type_: str, title: str, party: str = "", replaces: str | None = None) -> dict | None:
    """PCC alone issues 'ORIGINAL BY PHOENIX' numbers. Returns {doc_no, watermark, verify_url, issued_at} or None.

    Never compute or reuse a number locally; on failure the caller must not produce the official document.
    """
    from .phoenix360 import pcc_call
    payload = {"type": type_, "title": title[:200], "party": party[:200]}
    if replaces:
        payload["replaces"] = replaces
    st, j = await pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/documents", payload=payload)
    if st in (200, 201) and isinstance(j, dict) and j.get("doc_no"):
        return {k: str(j.get(k) or "") for k in ("doc_no", "watermark", "verify_url", "issued_at")}
    command.emit("warning", "document.number_failed", "PCC document number not issued",
                 f"POST /sys360/{command.SYSTEM_CODE}/documents answered {st}", {"type": type_, "status": st})
    return None
