from __future__ import annotations

from decimal import Decimal
from typing import Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Category, Loan, LoanPayment, SavingsAccount
from app.services.loans import (
    create_loan as create_loan_service,
    list_loan_summaries,
    record_loan_payment,
    update_loan,
    update_loan_payment,
)
from app.services.reconciliation import parse_decimal
from app.services.savings import (
    create_savings_account,
    get_savings_summary,
    list_savings_summaries,
    update_savings_account,
)
from app.web import build_context, templates

router = APIRouter(prefix="/loans")


def _parse_optional_int(raw: str) -> Optional[int]:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    return int(cleaned)


@router.get("", response_class=HTMLResponse)
def list_loans(
    request: Request,
    show_inactive: bool = Query(False),
    edit_id: Optional[int] = Query(None),
    edit_payment_id: Optional[int] = Query(None),
    edit_savings_id: Optional[int] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    loan_summaries = list_loan_summaries(db, include_inactive=show_inactive)
    savings_summaries = list_savings_summaries(db, include_inactive=show_inactive)

    total_saved = sum((s.current_balance for s in savings_summaries), Decimal("0.00"))
    total_remaining = sum((s.remaining_debt for s in loan_summaries), Decimal("0.00"))
    total_initial = sum((s.loan.initial_amount for s in loan_summaries), Decimal("0.00"))
    total_amortized = sum((s.total_amortized for s in loan_summaries), Decimal("0.00"))

    allocation_categories = list(
        db.scalars(
            select(Category)
            .where(Category.is_active.is_(True), Category.type == "allocation")
            .order_by(Category.group_name, Category.name)
        ).all()
    )
    amortization_categories = list(
        db.scalars(
            select(Category)
            .where(Category.is_active.is_(True), Category.type == "amortization")
            .order_by(Category.group_name, Category.name)
        ).all()
    )

    editing_loan = db.get(Loan, edit_id) if edit_id else None
    editing_payment = db.get(LoanPayment, edit_payment_id) if edit_payment_id else None
    editing_savings = db.get(SavingsAccount, edit_savings_id) if edit_savings_id else None
    editing_savings_summary = (
        get_savings_summary(db, editing_savings) if editing_savings is not None else None
    )

    ctx = build_context(
        request,
        active_nav="loans",
        loan_summaries=loan_summaries,
        savings_summaries=savings_summaries,
        allocation_categories=allocation_categories,
        amortization_categories=amortization_categories,
        total_saved=total_saved,
        total_remaining=total_remaining,
        total_initial=total_initial,
        total_amortized=total_amortized,
        show_inactive=show_inactive,
        editing_loan=editing_loan,
        editing_payment=editing_payment,
        editing_savings=editing_savings,
        editing_savings_summary=editing_savings_summary,
        error=error,
    )
    return templates.TemplateResponse(request, "loans.html", ctx)


# --- Sparkonton & Sparmål (Full CRUD) ---


@router.post("/savings", response_class=RedirectResponse)
def create_savings(
    name: str = Form(...),
    category_id: str = Form(""),
    starting_balance: str = Form("0"),
    starting_date: str = Form(...),
    target_amount: str = Form(""),
    note: str = Form(""),
    auto_create_category: Optional[str] = Form(None),
    monthly_amount: str = Form(""),
    db: Session = Depends(get_db),
):
    try:
        parsed_start = parse_decimal(
            starting_balance, default=Decimal("0.00"), allow_negative=True
        )
        parsed_target = (
            parse_decimal(target_amount) if target_amount.strip() else None
        )
        parsed_monthly = (
            parse_decimal(monthly_amount) if monthly_amount.strip() else None
        )
        linked_cat_id = _parse_optional_int(category_id)
        create_savings_account(
            db,
            name=name,
            starting_balance=parsed_start,
            starting_date=starting_date,
            category_id=linked_cat_id,
            target_amount=parsed_target,
            note=note,
            auto_create_category=auto_create_category is not None,
            monthly_amount=parsed_monthly,
        )
    except ValueError as exc:
        return RedirectResponse(url=f"/loans?error={quote_plus(str(exc))}", status_code=303)
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url="/loans?error=Namnet+eller+kategorin+anv%C3%A4nds+redan+av+ett+annat+sparkonto",
            status_code=303,
        )
    return RedirectResponse(url="/loans", status_code=303)


@router.post("/savings/{account_id}", response_class=RedirectResponse)
def edit_savings(
    account_id: int,
    name: str = Form(...),
    category_id: str = Form(""),
    current_balance: str = Form(...),
    starting_date: str = Form(...),
    target_amount: str = Form(""),
    monthly_amount: Optional[str] = Form(None),
    note: str = Form(""),
    db: Session = Depends(get_db),
):
    try:
        parsed_current = parse_decimal(current_balance, allow_negative=True)
        parsed_target = (
            parse_decimal(target_amount) if target_amount.strip() else None
        )
        update_monthly = monthly_amount is not None
        parsed_monthly = (
            parse_decimal(monthly_amount)
            if (monthly_amount is not None and monthly_amount.strip())
            else None
        )
        linked_cat_id = _parse_optional_int(category_id)
        update_savings_account(
            db,
            account_id=account_id,
            name=name,
            category_id=linked_cat_id,
            desired_current_balance=parsed_current,
            starting_date=starting_date,
            target_amount=parsed_target,
            note=note,
            monthly_amount=parsed_monthly,
            update_monthly_amount=update_monthly,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/loans?edit_savings_id={account_id}&error={quote_plus(str(exc))}",
            status_code=303,
        )
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url=f"/loans?edit_savings_id={account_id}&error=Namnet+eller+kategorin+anv%C3%A4nds+redan",
            status_code=303,
        )
    return RedirectResponse(url="/loans", status_code=303)


@router.post("/savings/{account_id}/toggle-active", response_class=RedirectResponse)
def toggle_savings_active(account_id: int, db: Session = Depends(get_db)):
    acc = db.get(SavingsAccount, account_id)
    if acc is None:
        raise HTTPException(status_code=404, detail="Sparkontot hittades inte.")
    acc.is_active = not acc.is_active
    db.commit()
    return RedirectResponse(url="/loans", status_code=303)


@router.post("/savings/{account_id}/delete", response_class=RedirectResponse)
def delete_savings(account_id: int, db: Session = Depends(get_db)):
    acc = db.get(SavingsAccount, account_id)
    if acc is not None:
        db.delete(acc)
        db.commit()
    return RedirectResponse(url="/loans", status_code=303)


# --- Lån & Avbetalning (Full CRUD) ---


@router.post("", response_class=RedirectResponse)
def create_loan(
    name: str = Form(...),
    lender: str = Form(...),
    initial_amount: str = Form(...),
    interest_rate: str = Form("0"),
    monthly_amortization: str = Form(""),
    opening_amortized: str = Form("0"),
    linked_category_id: str = Form(""),
    auto_create_category: Optional[str] = Form(None),
    start_date: str = Form(...),
    db: Session = Depends(get_db),
):
    try:
        parsed_initial = parse_decimal(initial_amount)
        parsed_rate = parse_decimal(interest_rate, default=Decimal("0.000"))
        parsed_monthly = (
            parse_decimal(monthly_amortization) if monthly_amortization.strip() else None
        )
        parsed_opening = parse_decimal(opening_amortized, default=Decimal("0.00"))
        cat_id = _parse_optional_int(linked_category_id)
        create_loan_service(
            db,
            name=name,
            lender=lender,
            initial_amount=parsed_initial,
            interest_rate=parsed_rate,
            start_date=start_date,
            monthly_amortization=parsed_monthly,
            opening_amortized=parsed_opening,
            linked_category_id=cat_id,
            auto_create_category=auto_create_category is not None,
        )
    except ValueError as exc:
        return RedirectResponse(url=f"/loans?error={quote_plus(str(exc))}", status_code=303)
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url="/loans?error=Det+finns+redan+ett+l%C3%A5n+med+det+namnet",
            status_code=303,
        )

    return RedirectResponse(url="/loans", status_code=303)


@router.post("/{loan_id}", response_class=RedirectResponse)
def edit_loan(
    loan_id: int,
    name: str = Form(...),
    lender: str = Form(...),
    initial_amount: str = Form(...),
    interest_rate: str = Form("0"),
    monthly_amortization: str = Form(""),
    opening_amortized: str = Form("0"),
    linked_category_id: str = Form(""),
    start_date: str = Form(...),
    db: Session = Depends(get_db),
):
    try:
        parsed_initial = parse_decimal(initial_amount)
        parsed_rate = parse_decimal(interest_rate, default=Decimal("0.000"))
        parsed_monthly = (
            parse_decimal(monthly_amortization) if monthly_amortization.strip() else None
        )
        parsed_opening = parse_decimal(opening_amortized, default=Decimal("0.00"))
        cat_id = _parse_optional_int(linked_category_id)
        update_loan(
            db,
            loan_id=loan_id,
            name=name,
            lender=lender,
            initial_amount=parsed_initial,
            interest_rate=parsed_rate,
            start_date=start_date,
            monthly_amortization=parsed_monthly,
            opening_amortized=parsed_opening,
            linked_category_id=cat_id,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/loans?edit_id={loan_id}&error={quote_plus(str(exc))}", status_code=303
        )
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url=f"/loans?edit_id={loan_id}&error=Det+finns+redan+ett+l%C3%A5n+med+det+namnet",
            status_code=303,
        )
    return RedirectResponse(url="/loans", status_code=303)


@router.post("/{loan_id}/delete", response_class=RedirectResponse)
def delete_loan(loan_id: int, db: Session = Depends(get_db)):
    loan = db.get(Loan, loan_id)
    if loan is not None:
        db.delete(loan)
        db.commit()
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


@router.post("/payments/{payment_id}", response_class=RedirectResponse)
def edit_loan_payment(
    payment_id: int,
    p_date: str = Form(..., alias="date"),
    amortization: str = Form("0"),
    interest: str = Form("0"),
    account: str = Form("shared"),
    note: str = Form(""),
    db: Session = Depends(get_db),
):
    try:
        amort = parse_decimal(amortization, default=Decimal("0.00"))
        intr = parse_decimal(interest, default=Decimal("0.00"))
        update_loan_payment(
            db,
            payment_id=payment_id,
            date=p_date,
            amortization=amort,
            interest=intr,
            account=account,
            note=note,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/loans?edit_payment_id={payment_id}&error={quote_plus(str(exc))}",
            status_code=303,
        )
    return RedirectResponse(url="/loans", status_code=303)


@router.post("/payments/{payment_id}/delete", response_class=RedirectResponse)
def delete_loan_payment(payment_id: int, db: Session = Depends(get_db)):
    payment = db.get(LoanPayment, payment_id)
    if payment is not None:
        db.delete(payment)
        db.commit()
    return RedirectResponse(url="/loans", status_code=303)
