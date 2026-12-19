from __future__ import annotations

from decimal import Decimal
from typing import Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Loan, LoanPayment
from app.services.loans import list_loan_summaries, record_loan_payment
from app.services.reconciliation import parse_decimal
from app.web import build_context, templates

router = APIRouter(prefix="/loans")


@router.get("", response_class=HTMLResponse)
def list_loans(
    request: Request,
    show_inactive: bool = Query(False),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    summaries = list_loan_summaries(db, include_inactive=show_inactive)
    total_remaining = sum((s.remaining_debt for s in summaries), Decimal("0.00"))
    total_initial = sum((s.loan.initial_amount for s in summaries), Decimal("0.00"))
    total_amortized = sum((s.total_amortized for s in summaries), Decimal("0.00"))

    ctx = build_context(
        request,
        active_nav="loans",
        loan_summaries=summaries,
        total_remaining=total_remaining,
        total_initial=total_initial,
        total_amortized=total_amortized,
        show_inactive=show_inactive,
        error=error,
    )
    return templates.TemplateResponse(request, "loans.html", ctx)


@router.post("", response_class=RedirectResponse)
def create_loan(
    name: str = Form(...),
    lender: str = Form(...),
    initial_amount: str = Form(...),
    interest_rate: str = Form("0"),
    start_date: str = Form(...),
    db: Session = Depends(get_db),
):
    try:
        parsed_initial = parse_decimal(initial_amount)
        parsed_rate = parse_decimal(interest_rate, default=Decimal("0.000"))
    except ValueError as exc:
        return RedirectResponse(url=f"/loans?error={quote_plus(str(exc))}", status_code=303)

    if parsed_initial <= 0:
        return RedirectResponse(
            url="/loans?error=Ursprungsbelopp+m%C3%A5ste+vara+st%C3%B6rre+%C3%A4n+0",
            status_code=303,
        )

    loan = Loan(
        name=name.strip(),
        lender=lender.strip(),
        initial_amount=parsed_initial,
        interest_rate=parsed_rate,
        start_date=start_date.strip(),
        is_active=True,
    )
    db.add(loan)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url="/loans?error=Det+finns+redan+ett+l%C3%A5n+med+det+namnet",
            status_code=303,
        )

    return RedirectResponse(url="/loans", status_code=303)


@router.post("/{loan_id}/payments", response_class=RedirectResponse)
def add_loan_payment(
    loan_id: int,
    p_date: str = Form(..., alias="date"),
    amortization: str = Form("0"),
    interest: str = Form("0"),
    account: str = Form("shared"),
    split_type: str = Form("50/50"),
    note: str = Form(""),
    create_transactions: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    try:
        amort = parse_decimal(amortization, default=Decimal("0.00"))
        intr = parse_decimal(interest, default=Decimal("0.00"))
        record_loan_payment(
            db,
            loan_id=loan_id,
            date=p_date.strip(),
            amortization=amort,
            interest=intr,
            account=account,
            note=note.strip() or None,
            create_transactions=create_transactions is not None,
            split_type=split_type,
        )
    except ValueError as exc:
        return RedirectResponse(url=f"/loans?error={quote_plus(str(exc))}", status_code=303)

    return RedirectResponse(url="/loans", status_code=303)


@router.post("/{loan_id}/toggle-active", response_class=RedirectResponse)
def toggle_loan_active(loan_id: int, db: Session = Depends(get_db)):
    loan = db.get(Loan, loan_id)
    if loan is None:
        raise HTTPException(status_code=404, detail="Lånet hittades inte.")
    loan.is_active = not loan.is_active
    db.commit()
    return RedirectResponse(url="/loans", status_code=303)


@router.post("/payments/{payment_id}/delete", response_class=RedirectResponse)
def delete_loan_payment(payment_id: int, db: Session = Depends(get_db)):
    payment = db.get(LoanPayment, payment_id)
    if payment is not None:
        db.delete(payment)
        db.commit()
    return RedirectResponse(url="/loans", status_code=303)
