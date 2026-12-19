from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Settlement, Transaction
from app.services.formula_engine import evaluate_all_formulas
from app.services.insights import SWEDISH_MONTHS
from app.services.reconciliation import (
    calculate_monthly_reconciliation,
    generate_fixed_monthly_transactions,
    month_date_range,
    parse_decimal,
)
from app.web import build_context, templates

router = APIRouter(prefix="/month")


def _prev_next_month(year: int, month: int) -> tuple[tuple[int, int], tuple[int, int]]:
    prev_ym = (year - 1, 12) if month == 1 else (year, month - 1)
    next_ym = (year + 1, 1) if month == 12 else (year, month + 1)
    return prev_ym, next_ym


@router.get("", response_class=RedirectResponse)
def redirect_current_month():
    today = date.today()
    return RedirectResponse(url=f"/month/{today.year}/{today.month}", status_code=302)


@router.get("/{year}/{month}", response_class=HTMLResponse)
def monthly_view(
    request: Request,
    year: int,
    month: int,
    allowance: Optional[str] = Query(None),
    generated: Optional[int] = Query(None),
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

    txs = list(
        db.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(Transaction.date >= start_date, Transaction.date <= end_date)
            .order_by(Transaction.date.desc(), Transaction.id.desc())
        ).all()
    )

    settlements = list(
        db.scalars(
            select(Settlement)
            .where(Settlement.date >= start_date, Settlement.date <= end_date)
            .order_by(Settlement.date.desc(), Settlement.id.desc())
        ).all()
    )

    formula_results = evaluate_all_formulas(db, start_date, end_date, only_month_visible=True)
    (prev_y, prev_m), (next_y, next_m) = _prev_next_month(year, month)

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
        rec=rec,
        allowance_input=allowance or "",
        generated_count=generated,
        transactions=txs,
        settlements=settlements,
        formula_results=formula_results,
        default_settlement_date=min(date.today().isoformat(), end_date)
        if start_date <= date.today().isoformat() <= end_date
        else end_date,
    )
    return templates.TemplateResponse(request, "monthly.html", ctx)


@router.post("/{year}/{month}/generate-fixed", response_class=RedirectResponse)
def generate_fixed_posts(
    year: int,
    month: int,
    db: Session = Depends(get_db),
):
    if not (1 <= month <= 12):
        raise HTTPException(status_code=400, detail="Ogiltig månad.")
    created = generate_fixed_monthly_transactions(db, year, month)
    return RedirectResponse(
        url=f"/month/{year}/{month}?generated={len(created)}",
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
    db: Session = Depends(get_db),
):
    if from_user == to_user:
        raise HTTPException(status_code=400, detail="Avsändare och mottagare kan inte vara samma.")
    parsed_amount = parse_decimal(amount)
    if parsed_amount <= 0:
        raise HTTPException(status_code=400, detail="Beloppet måste vara större än 0.")

    settlement = Settlement(
        date=s_date.strip(),
        from_user=from_user,
        to_user=to_user,
        amount=parsed_amount,
        note=note.strip() or None,
    )
    db.add(settlement)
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
