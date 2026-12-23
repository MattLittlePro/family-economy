from __future__ import annotations

import calendar
from datetime import date
from typing import Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models import BudgetPeriod, Settlement, Transaction, utc_now_iso


def month_date_range(year: int, month: int) -> tuple[str, str]:
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last_day:02d}"


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta
    return divmod(idx, 12)[0], divmod(idx, 12)[1] + 1


def next_year_month(year: int, month: int) -> tuple[int, int]:
    return shift_month(year, month, 1)


def parse_budget_period(raw: Optional[str]) -> Optional[tuple[int, int]]:
    if not raw or not raw.strip():
        return None
    parts = raw.strip().split("-")
    if len(parts) != 2:
        raise ValueError("Ogiltig budgetperiod.")
    try:
        y = int(parts[0])
        m = int(parts[1])
    except ValueError as exc:
        raise ValueError("Ogiltig budgetperiod.") from exc
    if not (2000 <= y <= 2100) or not (1 <= m <= 12):
        raise ValueError("Ogiltig budgetperiod.")
    return y, m


def tx_in_period_clause(year: int, month: int):
    cal_start, cal_end = month_date_range(year, month)
    return or_(
        and_(Transaction.budget_year == year, Transaction.budget_month == month),
        and_(
            Transaction.budget_year.is_(None),
            Transaction.date >= cal_start,
            Transaction.date <= cal_end,
        ),
    )


def tx_up_to_period_clause(year: int, month: int):
    _, cal_end = month_date_range(year, month)
    return or_(
        and_(
            Transaction.budget_year.is_not(None),
            Transaction.budget_month.is_not(None),
            or_(
                Transaction.budget_year < year,
                and_(Transaction.budget_year == year, Transaction.budget_month <= month),
            ),
        ),
        and_(
            Transaction.budget_year.is_(None),
            Transaction.date <= cal_end,
        ),
    )


def tx_between_periods_clause(
    start_year: int,
    start_month: int,
    end_year: int,
    end_month: int,
):
    cal_start, _ = month_date_range(start_year, start_month)
    _, cal_end = month_date_range(end_year, end_month)
    start_idx = start_year * 12 + start_month
    end_idx = end_year * 12 + end_month
    return or_(
        and_(
            Transaction.budget_year.is_not(None),
            Transaction.budget_month.is_not(None),
            (Transaction.budget_year * 12 + Transaction.budget_month) >= start_idx,
            (Transaction.budget_year * 12 + Transaction.budget_month) <= end_idx,
        ),
        and_(
            Transaction.budget_year.is_(None),
            Transaction.date >= cal_start,
            Transaction.date <= cal_end,
        ),
    )


def settlement_in_period_clause(year: int, month: int):
    cal_start, cal_end = month_date_range(year, month)
    return or_(
        and_(Settlement.budget_year == year, Settlement.budget_month == month),
        and_(
            Settlement.budget_year.is_(None),
            Settlement.date >= cal_start,
            Settlement.date <= cal_end,
        ),
    )


def settlement_up_to_period_clause(year: int, month: int):
    _, cal_end = month_date_range(year, month)
    return or_(
        and_(
            Settlement.budget_year.is_not(None),
            Settlement.budget_month.is_not(None),
            or_(
                Settlement.budget_year < year,
                and_(Settlement.budget_year == year, Settlement.budget_month <= month),
            ),
        ),
        and_(
            Settlement.budget_year.is_(None),
            Settlement.date <= cal_end,
        ),
    )


def get_budget_period(session: Session, year: int, month: int) -> Optional[BudgetPeriod]:
    return session.scalar(
        select(BudgetPeriod).where(BudgetPeriod.year == year, BudgetPeriod.month == month)
    )


def get_active_budget_period(
    session: Session,
    *,
    today: Optional[date] = None,
) -> tuple[int, int]:
    """Returnerar (år, månad) för den aktiva budgetperioden."""
    open_period = session.scalar(
        select(BudgetPeriod)
        .where(BudgetPeriod.is_closed.is_(False))
        .order_by(BudgetPeriod.year.desc(), BudgetPeriod.month.desc())
        .limit(1)
    )
    if open_period is not None:
        return open_period.year, open_period.month

    last_closed = session.scalar(
        select(BudgetPeriod)
        .where(BudgetPeriod.is_closed.is_(True))
        .order_by(BudgetPeriod.year.desc(), BudgetPeriod.month.desc())
        .limit(1)
    )
    if last_closed is not None:
        return next_year_month(last_closed.year, last_closed.month)

    ref_today = today or date.today()
    return ref_today.year, ref_today.month


def resolve_budget_period_for_date(session: Session, date_str: str) -> tuple[int, int]:
    """Härleder budgetperiod för ett datum (YYYY-MM-DD) utifrån stängda perioder."""
    cleaned = date_str.strip()
    try:
        y = int(cleaned[:4])
        m = int(cleaned[5:7])
        if not (2000 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except (ValueError, IndexError):
        return get_active_budget_period(session)

    # Om perioden för kalendermånaden redan är avslutad före detta datum, flytta fram till nästa period
    for _ in range(12):
        bp = get_budget_period(session, y, m)
        if bp is not None and bp.is_closed and bp.end_date and cleaned > bp.end_date:
            y, m = next_year_month(y, m)
        else:
            break
    return y, m


def close_budget_period(
    session: Session,
    year: int,
    month: int,
    *,
    closed_date: Optional[str] = None,
) -> tuple[BudgetPeriod, BudgetPeriod]:
    """Avslutar en budgetperiod, låser dess poster och startar automatiskt nästa period."""
    end_date = (closed_date or date.today().isoformat()).strip()

    # Lås befintliga ostämplade transaktioner & regleringar i denna period så de ligger kvar här
    unstamped_txs = session.scalars(
        select(Transaction).where(
            Transaction.budget_year.is_(None),
            tx_in_period_clause(year, month),
        )
    ).all()
    for tx in unstamped_txs:
        tx.budget_year = year
        tx.budget_month = month

    unstamped_settlements = session.scalars(
        select(Settlement).where(
            Settlement.budget_year.is_(None),
            settlement_in_period_clause(year, month),
        )
    ).all()
    for s in unstamped_settlements:
        s.budget_year = year
        s.budget_month = month

    period = get_budget_period(session, year, month)
    if period is None:
        prev_y, prev_m = shift_month(year, month, -1)
        prev_period = get_budget_period(session, prev_y, prev_m)
        inferred_start = (
            prev_period.end_date
            if (prev_period is not None and prev_period.end_date)
            else f"{year:04d}-{month:02d}-01"
        )
        period = BudgetPeriod(
            year=year,
            month=month,
            start_date=inferred_start,
            end_date=end_date,
            is_closed=True,
            closed_at=utc_now_iso(),
        )
        session.add(period)
    else:
        if not period.start_date:
            period.start_date = f"{year:04d}-{month:02d}-01"
        if not period.is_closed:
            period.end_date = end_date
            period.is_closed = True
            period.closed_at = utc_now_iso()

    next_y, next_m = next_year_month(year, month)
    next_period = get_budget_period(session, next_y, next_m)
    if next_period is None:
        next_period = BudgetPeriod(
            year=next_y,
            month=next_m,
            start_date=period.end_date or end_date,
            end_date=None,
            is_closed=False,
            closed_at=None,
        )
        session.add(next_period)
    elif not next_period.is_closed and not next_period.start_date:
        next_period.start_date = period.end_date or end_date

    session.commit()
    session.refresh(period)
    session.refresh(next_period)
    return period, next_period


def reopen_budget_period(
    session: Session,
    year: int,
    month: int,
) -> Optional[BudgetPeriod]:
    """Återöppnar en avslutad budgetperiod (och städar bort en tom auto-skapad nästa period)."""
    period = get_budget_period(session, year, month)
    if period is None:
        return None

    period.is_closed = False
    period.end_date = None
    period.closed_at = None

    next_y, next_m = next_year_month(year, month)
    next_period = get_budget_period(session, next_y, next_m)
    if next_period is not None and not next_period.is_closed:
        tx_count = int(
            session.scalar(
                select(func.count(Transaction.id)).where(
                    Transaction.budget_year == next_y,
                    Transaction.budget_month == next_m,
                )
            )
            or 0
        )
        settle_count = int(
            session.scalar(
                select(func.count(Settlement.id)).where(
                    Settlement.budget_year == next_y,
                    Settlement.budget_month == next_m,
                )
            )
            or 0
        )
        if tx_count == 0 and settle_count == 0:
            session.delete(next_period)

    session.commit()
    session.refresh(period)
    return period


def list_selectable_budget_periods(
    session: Session,
    active_ym: tuple[int, int],
    *,
    include_ym: Optional[tuple[int, int]] = None,
) -> list[dict]:
    """Returnerar valbara budgetperioder kring den aktiva perioden för dropdowns."""
    ay, am = active_ym
    candidates: list[tuple[int, int]] = [
        shift_month(ay, am, offset) for offset in (-2, -1, 0, 1)
    ]
    if include_ym is not None and include_ym not in candidates:
        candidates.append(include_ym)
        candidates.sort()

    period_rows = session.scalars(select(BudgetPeriod)).all()
    closed_map = {(p.year, p.month): p.is_closed for p in period_rows}

    options: list[dict] = []
    for y, m in candidates:
        options.append(
            {
                "value": f"{y:04d}-{m:02d}",
                "year": y,
                "month": m,
                "is_active": (y, m) == active_ym,
                "is_closed": closed_map.get((y, m), False),
            }
        )
    return options


def is_settleable_outlay(tx: Transaction) -> bool:
    """Returnerar True om transaktionen är ett utlägg som kan kvittas/markeras ersatt."""
    if tx.split_type == "reimbursable":
        return True
    if tx.category is not None and tx.category.type == "income":
        return False
    if tx.split_type == "50/50" and tx.account in ("user_a", "user_b"):
        return True
    if tx.split_type == "pocket_50/50" and tx.account in ("user_a", "user_b"):
        return True
    if tx.split_type == "100_b" and tx.account in ("user_a", "shared"):
        return True
    if tx.split_type == "100_a" and tx.account in ("user_b", "shared"):
        return True
    return False


def is_settleable_outlay_fields(
    split_type: str,
    account: str,
    category_type: str,
) -> bool:
    if split_type == "reimbursable":
        return True
    if category_type == "income":
        return False
    if split_type == "50/50" and account in ("user_a", "user_b"):
        return True
    if split_type == "pocket_50/50" and account in ("user_a", "user_b"):
        return True
    if split_type == "100_b" and account in ("user_a", "shared"):
        return True
    if split_type == "100_a" and account in ("user_b", "shared"):
        return True
    return False
