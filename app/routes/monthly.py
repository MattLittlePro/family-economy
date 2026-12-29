from __future__ import annotations

from datetime import date
from typing import Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import VALID_ACCOUNTS, VALID_PAYMENT_METHODS, get_settings
from app.database import get_db
from app.models import Settlement, Transaction
from app.services.insights import SWEDISH_MONTHS
from app.services.periods import (
    close_budget_period,
    get_active_budget_period,
    get_budget_period,
    parse_budget_period,
    reopen_budget_period,
    settlement_in_period_clause,
    tx_in_period_clause,
)
from app.services.reconciliation import (
    calculate_monthly_reconciliation,
    generate_fixed_monthly_transactions,
    month_date_range,
    parse_decimal,
    undo_generated_monthly_transactions,
)
from app.services.swish import build_pocket_debt_context
from app.web import build_context, templates

router = APIRouter(prefix="/month")


def _prev_next_month(year: int, month: int) -> tuple[tuple[int, int], tuple[int, int]]:
    prev_ym = (year - 1, 12) if month == 1 else (year, month - 1)
    next_ym = (year + 1, 1) if month == 12 else (year, month + 1)
    return prev_ym, next_ym


@router.get("", response_class=RedirectResponse)
def redirect_current_month(db: Session = Depends(get_db)):
    active_year, active_month = get_active_budget_period(db)
    return RedirectResponse(url=f"/month/{active_year}/{active_month}", status_code=302)


@router.get("/{year}/{month}", response_class=HTMLResponse)
def monthly_view(
    request: Request,
    year: int,
    month: int,
    allowance: Optional[str] = Query(None),
    generated: Optional[int] = Query(None),
    undone: Optional[int] = Query(None),
    closed_from: Optional[str] = Query(None),
    reopened: Optional[int] = Query(None),
    payment_method: Optional[str] = Query(None),
    account: Optional[str] = Query(None),
    edit_settlement_id: Optional[int] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise HTTPException(status_code=400, detail="Ogiltig månad eller år.")

    allowance_override = None
    if allowance and allowance.strip():
        try:
            allowance_override = parse_decimal(allowance, allow_negative=True)
        except ValueError:
            allowance_override = None

    rec = calculate_monthly_reconciliation(db, year, month, allowance_override=allowance_override)
    start_date, end_date = month_date_range(year, month)

    budget_period = get_budget_period(db, year, month)
    active_year, active_month = get_active_budget_period(db)
    is_active_period = (year, month) == (active_year, active_month)

    closed_from_label = None
    if closed_from:
        try:
            parsed_cf = parse_budget_period(closed_from)
            if parsed_cf is not None:
                cf_y, cf_m = parsed_cf
                closed_from_label = f"{SWEDISH_MONTHS[cf_m]} {cf_y}"
        except ValueError:
            closed_from_label = None

    generated_tx_count = int(
        db.scalar(
            select(func.count(Transaction.id)).where(
                tx_in_period_clause(year, month),
                Transaction.is_generated.is_(True),
            )
        )
        or 0
    )

    tx_stmt = (
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(tx_in_period_clause(year, month))
    )

    pm_filter = (payment_method or "").strip().lower()
    if pm_filter and pm_filter in VALID_PAYMENT_METHODS:
        tx_stmt = tx_stmt.where(Transaction.payment_method == pm_filter)
    else:
        pm_filter = ""

    acc_filter = (account or "").strip()
    if acc_filter and acc_filter in VALID_ACCOUNTS:
        tx_stmt = tx_stmt.where(Transaction.account == acc_filter)
    else:
        acc_filter = ""

    txs = list(
        db.scalars(tx_stmt.order_by(Transaction.date.desc(), Transaction.id.desc())).all()
    )

    settlements = list(
        db.scalars(
            select(Settlement)
            .where(settlement_in_period_clause(year, month))
            .order_by(Settlement.date.desc(), Settlement.id.desc())
        ).all()
    )
    editing_settlement = db.get(Settlement, edit_settlement_id) if edit_settlement_id else None

    (prev_y, prev_m), (next_y, next_m) = _prev_next_month(year, month)
    today_iso = date.today().isoformat()
    if is_active_period:
        default_settlement_date = today_iso
    else:
        default_settlement_date = (
            min(today_iso, end_date) if start_date <= today_iso <= end_date else end_date
        )

    settings = get_settings()
    pocket_debt = build_pocket_debt_context(
        rec,
        settings,
        month_name=SWEDISH_MONTHS[month],
        default_settlement_date=default_settlement_date,
        redirect_to=f"/month/{year}/{month}",
        source="month",
    )

    ctx = build_context(
        request,
        active_nav="month",
        year=year,
        month=month,
        month_name=SWEDISH_MONTHS[month],
        prev_year=prev_y,
        prev_month=prev_m,
        next_year=next_y,
        next_month=next_m,
        next_month_name=SWEDISH_MONTHS[next_m],
        budget_period=budget_period,
        is_active_period=is_active_period,
        active_period_year=active_year,
        active_period_month=active_month,
        closed_from_label=closed_from_label,
        reopened=bool(reopened),
        rec=rec,
        pocket_debt=pocket_debt,
        allowance_input=allowance or "",
        generated_count=generated,
        undone_count=undone,
        generated_tx_count=generated_tx_count,
        transactions=txs,
        payment_method_filter=pm_filter,
        account_filter=acc_filter,
        settlements=settlements,
        editing_settlement=editing_settlement,
        default_settlement_date=default_settlement_date,
        error=error,
    )
    return templates.TemplateResponse(request, "monthly.html", ctx)


@router.post("/{year}/{month}/close-period", response_class=RedirectResponse)
def close_period_route(
    year: int,
    month: int,
    closed_date: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise HTTPException(status_code=400, detail="Ogiltig månad.")
    _closed, next_period = close_budget_period(
        db, year, month, closed_date=closed_date if (closed_date and closed_date.strip()) else None
    )
    return RedirectResponse(
        url=f"/month/{next_period.year}/{next_period.month}?closed_from={year:04d}-{month:02d}",
        status_code=303,
    )


@router.post("/{year}/{month}/reopen-period", response_class=RedirectResponse)
def reopen_period_route(
    year: int,
    month: int,
    db: Session = Depends(get_db),
):
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise HTTPException(status_code=400, detail="Ogiltig månad.")
    reopen_budget_period(db, year, month)
    return RedirectResponse(
        url=f"/month/{year}/{month}?reopened=1",
        status_code=303,
    )


@router.post("/{year}/{month}/generate-fixed", response_class=RedirectResponse)
def generate_fixed_posts(
    year: int,
    month: int,
    db: Session = Depends(get_db),
):
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise HTTPException(status_code=400, detail="Ogiltig månad.")
    created = generate_fixed_monthly_transactions(db, year, month)
    return RedirectResponse(
        url=f"/month/{year}/{month}?generated={len(created)}",
        status_code=303,
    )


@router.post("/{year}/{month}/undo-generated", response_class=RedirectResponse)
def undo_generated_posts(
    year: int,
    month: int,
    db: Session = Depends(get_db),
):
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise HTTPException(status_code=400, detail="Ogiltig månad.")
    deleted_count = undo_generated_monthly_transactions(db, year, month)
    return RedirectResponse(
        url=f"/month/{year}/{month}?undone={deleted_count}",
        status_code=303,
    )


@router.post("/{year}/{month}/settlements", response_class=RedirectResponse)
def create_settlement(
    year: int,
    month: int,
    s_date: str = Form(..., alias="date"),
    from_user: str = Form(...),
    to_user: str = Form(...),
    amount: str = Form(...),
    note: str = Form(""),
    redirect_to: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    safe_redirect = (
        redirect_to
        if (redirect_to and redirect_to.startswith("/") and not redirect_to.startswith("//"))
        else f"/month/{year}/{month}"
    )
    if from_user == to_user:
        return RedirectResponse(
            url=f"/month/{year}/{month}?error=Avs%C3%A4ndare+och+mottagare+kan+inte+vara+samma",
            status_code=303,
        )
    try:
        parsed_amount = parse_decimal(amount)
    except ValueError as exc:
        return RedirectResponse(
            url=f"/month/{year}/{month}?error={quote_plus(str(exc))}", status_code=303
        )
    if parsed_amount <= 0:
        return RedirectResponse(
            url=f"/month/{year}/{month}?error=Beloppet+m%C3%A5ste+vara+st%C3%B6rre+%C3%A4n+0",
            status_code=303,
        )

    settlement = Settlement(
        date=s_date.strip(),
        from_user=from_user,
        to_user=to_user,
        amount=parsed_amount,
        note=note.strip() or None,
        budget_year=year,
        budget_month=month,
    )
    db.add(settlement)
    db.commit()
    return RedirectResponse(url=safe_redirect, status_code=303)


@router.post("/{year}/{month}/settlements/{settlement_id}", response_class=RedirectResponse)
def update_settlement(
    year: int,
    month: int,
    settlement_id: int,
    s_date: str = Form(..., alias="date"),
    from_user: str = Form(...),
    to_user: str = Form(...),
    amount: str = Form(...),
    note: str = Form(""),
    db: Session = Depends(get_db),
):
    settlement = db.get(Settlement, settlement_id)
    if settlement is None:
        raise HTTPException(status_code=404, detail="Regleringen hittades inte.")
    if from_user == to_user:
        return RedirectResponse(
            url=f"/month/{year}/{month}?edit_settlement_id={settlement_id}&error=Avs%C3%A4ndare+och+mottagare+kan+inte+vara+samma",
            status_code=303,
        )
    try:
        parsed_amount = parse_decimal(amount)
    except ValueError as exc:
        return RedirectResponse(
            url=f"/month/{year}/{month}?edit_settlement_id={settlement_id}&error={quote_plus(str(exc))}",
            status_code=303,
        )
    if parsed_amount <= 0:
        return RedirectResponse(
            url=f"/month/{year}/{month}?edit_settlement_id={settlement_id}&error=Beloppet+m%C3%A5ste+vara+st%C3%B6rre+%C3%A4n+0",
            status_code=303,
        )

    settlement.date = s_date.strip()
    settlement.from_user = from_user
    settlement.to_user = to_user
    settlement.amount = parsed_amount
    settlement.note = note.strip() or None
    db.commit()
    return RedirectResponse(url=f"/month/{year}/{month}", status_code=303)


@router.post("/{year}/{month}/settlements/{settlement_id}/delete", response_class=RedirectResponse)
def delete_settlement(
    year: int,
    month: int,
    settlement_id: int,
    db: Session = Depends(get_db),
):
    settlement = db.get(Settlement, settlement_id)
    if settlement is not None:
        db.delete(settlement)
        db.commit()
    return RedirectResponse(url=f"/month/{year}/{month}", status_code=303)
