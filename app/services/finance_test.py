"""Test-period data (C-20261214-03): everything created before PCC's finance.count_from is test and never counts as revenue.

- finance.count_from (UTC ISO 8601) arrives in the PCC unified config (owner key finance_count_from) and is applied at
  once: finance_test = created_at < count_from on every financial table (amounts never change, rows never deleted).
- Self-watch: at startup and hourly (watch loop) the flag is re-applied; rows that drifted are fixed and PCC gets
  'finance.test_flag_fixed'.
- Reports/counters use real(Model); lists show test rows only with show_test=true (filter off by default).
"""
import logging
from datetime import UTC, datetime

from sqlalchemy import and_, update

log = logging.getLogger(__name__)
DEFAULT = "2026-12-13T22:00:28Z"


def _models() -> list:
    from ..models import DriverPayout, DriverPremiumPayment, Order, PartnerPayout, Payment, Subscription, VipCustomerPayment, WalletEntry
    return [Order, Payment, DriverPayout, Subscription, WalletEntry, PartnerPayout, DriverPremiumPayment, VipCustomerPayment]


def parse(v: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


async def count_from() -> datetime:
    from . import command
    return parse((await command.owner_all()).get("finance_count_from")) or parse(DEFAULT)


def real(model):
    """SQL condition: rows that count as revenue (not test-period, not stress/trial test orders)."""
    cond = model.finance_test.is_(False)
    return and_(cond, model.is_test.is_(False)) if hasattr(model, "is_test") else cond


def visible(model, show_test: bool):
    """List filter: all rows with show_test, else only real ones."""
    return True if show_test else model.finance_test.is_(False)


async def apply(db, ts: datetime | None = None) -> int:
    """finance_test = created_at < ts on every financial table; returns rows changed."""
    ts = ts or await count_from()
    n = 0
    for m in _models():
        r1 = await db.execute(update(m).where(m.created_at < ts, m.finance_test.is_(False)).values(finance_test=True))
        r2 = await db.execute(update(m).where(m.created_at >= ts, m.finance_test.is_(True)).values(finance_test=False))
        n += (r1.rowcount or 0) + (r2.rowcount or 0)
    await db.commit()
    return n


async def watch(reason: str = "watch") -> int:
    """Re-applies the flag; reports drift to PCC. Never raises."""
    from ..database import SessionLocal
    from . import command
    try:
        ts = await count_from()
        async with SessionLocal() as db:
            n = await apply(db, ts)
        if n:
            command.emit("info" if reason == "config" else "warning", "finance.test_flag_fixed",
                         f"Wasaly: {n} financial rows re-flagged for finance.count_from", ts.isoformat(),
                         {"rows": n, "count_from": ts.isoformat(), "reason": reason})
        return n
    except Exception:  # noqa: BLE001
        log.exception("finance test flag watch failed")
        return 0


__all__ = ["DEFAULT", "apply", "count_from", "parse", "real", "visible", "watch"]
