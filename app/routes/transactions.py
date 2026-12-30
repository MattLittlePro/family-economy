from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.config import VALID_ACCOUNTS, VALID_PAYMENT_METHODS, VALID_SPLIT_TYPES, get_settings
from app.database import ensure_unspecified_category, get_db
from app.models import Category, Transaction
from app.services.autocomplete import (
    list_description_suggestions,
    remember_description_category,
    resolve_suggested_category_id,
)
from app.services.insights import SWEDISH_MONTHS
from app.services.periods import (
    get_active_budget_period,
    is_settleable_outlay_fields,
    list_selectable_budget_periods,
    parse_budget_period,
    resolve_budget_period_for_date,
)
from app.services.reconciliation import (
    calculate_monthly_reconciliation,
    parse_decimal,
    settle_shared_outlays_for_account,
)
from app.services.swish import build_pocket_debt_context
from app.web import build_context, format_sek, templates

logger = logging.getLogger("hushallsekonomi")

router = APIRouter()


def _active_categories(db: Session) -> list[Category]:
    return list(
        db.scalars(
            select(Category)
            .where(Category.is_active.is_(True))
            .order_by(Category.type.asc(), Category.group_name.asc(), Category.name.asc())
        ).all()
    )


def _recent_transactions(db: Session, limit: int = 20) -> list[Transaction]:
    return list(
        db.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .order_by(Transaction.date.desc(), Transaction.id.desc())
            .limit(limit)
        ).all()
    )


def _current_month_summary(db: Session):
    active_year, active_month = get_active_budget_period(db)
    return calculate_monthly_reconciliation(db, active_year, active_month)


def _pocket_debt_for_summary(summary, *, redirect_to: str = "/", source: str = "home") -> dict:
    return build_pocket_debt_context(
        summary,
        get_settings(),
        month_name=SWEDISH_MONTHS[summary.month],
        default_settlement_date=date.today().isoformat(),
        redirect_to=redirect_to,
        source=source,
    )


def _clean_payment_method(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned not in VALID_PAYMENT_METHODS:
        raise ValueError("Ogiltigt betalsätt.")
    return cleaned


def _htmx_recent_error(
    request: Request,
    db: Session,
    message: str,
    *,
    status_code: int = 400,
) -> HTMLResponse:
    summary = _current_month_summary(db)
    ctx = build_context(
        request,
        recent_transactions=_recent_transactions(db),
        summary=summary,
        pocket_debt=_pocket_debt_for_summary(summary),
        error_message=message,
        oob_summary=True,
        oob_pocket_debt=True,
    )
    resp = templates.TemplateResponse(
        request, "partials/recent_transactions.html", ctx, status_code=status_code
    )
    resp.headers["X-HTMX-Error-Swap"] = "true"
    return resp


def _get_or_create_unspecified_category(db: Session) -> Category:
    cat = ensure_unspecified_category(db)
    db.commit()
    return cat


@router.get("/quick-expense/suggestions", response_class=JSONResponse)
def quick_expense_suggestions(db: Session = Depends(get_db)):
    return JSONResponse(list_description_suggestions(db))


@router.get("/", response_class=HTMLResponse)
def transactions_page(request: Request, db: Session = Depends(get_db)):
    default_category = _get_or_create_unspecified_category(db)
    categories = _active_categories(db)
    if all(c.id != default_category.id for c in categories):
        categories.append(default_category)

    active_ym = get_active_budget_period(db)
    selectable_periods = list_selectable_budget_periods(db, active_ym)
    summary = _current_month_summary(db)

    ctx = build_context(
        request,
        active_nav="transactions",
        categories=categories,
        default_category=default_category,
        default_account=default_category.default_account or "shared",
        default_split="50/50",
        active_period_year=active_ym[0],
        active_period_month=active_ym[1],
        active_period_value=f"{active_ym[0]:04d}-{active_ym[1]:02d}",
        selectable_periods=selectable_periods,
        recent_transactions=_recent_transactions(db),
        summary=summary,
        pocket_debt=_pocket_debt_for_summary(summary),
        description_suggestions=list_description_suggestions(db),
    )
    return templates.TemplateResponse(request, "transactions.html", ctx)


@router.post("/quick-expense", response_class=HTMLResponse)
def create_quick_expense(
    request: Request,
    description: str = Form(...),
    amount: str = Form(...),
    account: str = Form(""),
    split_type: str = Form("50/50"),
    category_id: Optional[int] = Form(None),
    tx_date: str = Form("", alias="date"),
    budget_period: str = Form(""),
    payment_method: str = Form(""),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("HX-Request") == "true"

    cleaned_description = description.strip()
    if not cleaned_description:
        if is_htmx:
            return _htmx_recent_error(request, db, "Beskrivning krävs.")
        raise HTTPException(status_code=400, detail="Beskrivning krävs.")

    cleaned_account = (account or "").strip()
    if cleaned_account not in VALID_ACCOUNTS:
        err_msg = "Välj vem som gjort utlägget."
        if is_htmx:
            return _htmx_recent_error(request, db, err_msg)
        raise HTTPException(status_code=400, detail=err_msg)

    if split_type not in VALID_SPLIT_TYPES:
        if is_htmx:
            return _htmx_recent_error(request, db, "Ogiltig fördelning.")
        raise HTTPException(status_code=400, detail="Ogiltig fördelning.")

    try:
        cleaned_pm = _clean_payment_method(payment_method)
        parsed_amount = parse_decimal(amount)
        parsed_period = parse_budget_period(budget_period)
    except ValueError as exc:
        if is_htmx:
            return _htmx_recent_error(request, db, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if parsed_amount <= 0:
        err_msg = "Beloppet måste vara större än 0."
        if is_htmx:
            return _htmx_recent_error(request, db, err_msg)
        raise HTTPException(status_code=400, detail=err_msg)

    if category_id is not None:
        cat = db.get(Category, category_id)
        if cat is None:
            if is_htmx:
                return _htmx_recent_error(request, db, "Ogiltig kategori.")
            raise HTTPException(status_code=400, detail="Ogiltig kategori.")
    else:
        suggested_id = resolve_suggested_category_id(db, cleaned_description)
        cat = db.get(Category, suggested_id) if suggested_id is not None else None
        if cat is None or not cat.is_active:
            cat = ensure_unspecified_category(db)

    explicit_date = tx_date.strip()
    cleaned_date = explicit_date or date.today().isoformat()
    if parsed_period is not None:
        b_year, b_month = parsed_period
    elif explicit_date:
        b_year, b_month = resolve_budget_period_for_date(db, cleaned_date)
    else:
        b_year, b_month = get_active_budget_period(db)

    tx = Transaction(
        date=cleaned_date,
        amount=parsed_amount,
        category_id=cat.id,
        account=cleaned_account,
        split_type=split_type,
        payment_method=cleaned_pm,
        is_reimbursed=False,
        note=cleaned_description,
        is_generated=False,
        budget_year=b_year,
        budget_month=b_month,
    )
    db.add(tx)
    remember_description_category(db, cleaned_description, cat)
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Databasfel vid sparande av snabbutlägg (category_id=%s)", cat.id)
        err_msg = f"Kunde inte spara utlägget: {getattr(exc, 'orig', exc)}"
        if is_htmx:
            return _htmx_recent_error(request, db, err_msg, status_code=500)
        raise HTTPException(status_code=500, detail=err_msg) from exc

    if is_htmx:
        summary = _current_month_summary(db)
        ctx = build_context(
            request,
            recent_transactions=_recent_transactions(db),
            summary=summary,
            pocket_debt=_pocket_debt_for_summary(summary),
            oob_summary=True,
            oob_pocket_debt=True,
        )
        account_label = ctx["account_labels"][cleaned_account]
        ctx["flash_message"] = (
            f"Sparade transaktion: {cleaned_description} ({format_sek(parsed_amount)} · {account_label} · {cat.name})."
        )
        return templates.TemplateResponse(request, "partials/recent_transactions.html", ctx)

    return RedirectResponse(url="/", status_code=303)


@router.post("/transactions/settle-outlays", response_class=HTMLResponse)
def settle_person_outlays(
    request: Request,
    account: str = Form(...),
    year: Optional[int] = Form(None),
    month: Optional[int] = Form(None),
    source: str = Form("home"),
    redirect_to: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("HX-Request") == "true"
    cleaned_account = (account or "").strip()
    if cleaned_account not in ("user_a", "user_b"):
        err_msg = "Ogiltig person för kvittning av utlägg."
        if is_htmx:
            return _htmx_recent_error(request, db, err_msg)
        raise HTTPException(status_code=400, detail=err_msg)

    if year is not None and month is not None:
        if not (2000 <= year <= 2100) or not (1 <= month <= 12):
            err_msg = "Ogiltig budgetperiod."
            if is_htmx:
                return _htmx_recent_error(request, db, err_msg)
            raise HTTPException(status_code=400, detail=err_msg)
        target_year, target_month = year, month
    else:
        target_year, target_month = get_active_budget_period(db)

    count, total = settle_shared_outlays_for_account(
        db,
        cleaned_account,
        year=target_year,
        month=target_month,
    )

    if is_htmx:
        if source == "month":
            response = HTMLResponse("")
            response.headers["HX-Refresh"] = "true"
            return response
        summary = _current_month_summary(db)
        ctx = build_context(
            request,
            recent_transactions=_recent_transactions(db),
            summary=summary,
            pocket_debt=_pocket_debt_for_summary(summary),
            oob_summary=True,
            oob_pocket_debt=True,
        )
        person_name = ctx["account_labels"][cleaned_account]
        if count > 0:
            ctx["flash_message"] = (
                f"Kvittade {count} utlägg ({format_sek(total)}) för {person_name}."
            )
        else:
            ctx["flash_message"] = f"Det fanns inga ej kvittade utlägg för {person_name}."
        return templates.TemplateResponse(request, "partials/recent_transactions.html", ctx)

    safe_redirect = (
        redirect_to
        if (redirect_to and redirect_to.startswith("/") and not redirect_to.startswith("//"))
        else "/"
    )
    return RedirectResponse(url=safe_redirect, status_code=303)


@router.post("/transactions", response_class=HTMLResponse)
def create_transaction(
    request: Request,
    tx_date: str = Form(..., alias="date"),
    amount: str = Form(...),
    category_id: int = Form(...),
    account: str = Form(...),
    split_type: str = Form(...),
    payment_method: str = Form(""),
    budget_period: str = Form(""),
    note: str = Form(""),
    redirect_to: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("HX-Request") == "true"

    cat = db.get(Category, category_id)
    if cat is None:
        if is_htmx:
            return _htmx_recent_error(request, db, "Ogiltig kategori.")
        raise HTTPException(status_code=400, detail="Ogiltig kategori.")
    if account not in VALID_ACCOUNTS:
        if is_htmx:
            return _htmx_recent_error(request, db, "Ogiltigt konto.")
        raise HTTPException(status_code=400, detail="Ogiltigt konto.")
    if split_type not in VALID_SPLIT_TYPES:
        if is_htmx:
            return _htmx_recent_error(request, db, "Ogiltig fördelning.")
        raise HTTPException(status_code=400, detail="Ogiltig fördelning.")

    try:
        cleaned_pm = _clean_payment_method(payment_method)
        parsed_amount = parse_decimal(amount)
        parsed_period = parse_budget_period(budget_period)
    except ValueError as exc:
        if is_htmx:
            return _htmx_recent_error(request, db, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cleaned_date = tx_date.strip()
    if parsed_period is not None:
        b_year, b_month = parsed_period
    else:
        b_year, b_month = resolve_budget_period_for_date(db, cleaned_date)

    tx = Transaction(
        date=cleaned_date,
        amount=parsed_amount,
        category_id=cat.id,
        account=account,
        split_type=split_type,
        payment_method=cleaned_pm,
        is_reimbursed=False,
        note=note.strip() or None,
        is_generated=False,
        budget_year=b_year,
        budget_month=b_month,
    )
    db.add(tx)
    remember_description_category(db, tx.note, cat)
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Databasfel vid sparande av transaktion (category_id=%s)", category_id)
        err_msg = f"Kunde inte spara transaktionen: {getattr(exc, 'orig', exc)}"
        if is_htmx:
            return _htmx_recent_error(request, db, err_msg, status_code=500)
        raise HTTPException(status_code=500, detail=err_msg) from exc

    if is_htmx:
        summary = _current_month_summary(db)
        ctx = build_context(
            request,
            recent_transactions=_recent_transactions(db),
            summary=summary,
            pocket_debt=_pocket_debt_for_summary(summary),
            flash_message=f"Sparade {cat.name} ({parsed_amount} kr).",
            oob_summary=True,
            oob_pocket_debt=True,
        )
        return templates.TemplateResponse(request, "partials/recent_transactions.html", ctx)

    safe_redirect = (
        redirect_to
        if (redirect_to and redirect_to.startswith("/") and not redirect_to.startswith("//"))
        else "/"
    )
    return RedirectResponse(url=safe_redirect, status_code=303)


@router.get("/transactions/{tx_id}/edit", response_class=HTMLResponse)
def edit_transaction_form(
    request: Request,
    tx_id: int,
    source: str = Query("home"),
    db: Session = Depends(get_db),
):
    tx = db.scalar(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.id == tx_id)
    )
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaktionen hittades inte.")

    categories = list(
        db.scalars(
            select(Category)
            .where((Category.is_active.is_(True)) | (Category.id == tx.category_id))
            .order_by(Category.type.asc(), Category.group_name.asc(), Category.name.asc())
        ).all()
    )
    active_ym = get_active_budget_period(db)
    if tx.budget_year is not None and tx.budget_month is not None:
        tx_ym = (tx.budget_year, tx.budget_month)
    else:
        try:
            tx_ym = (int(tx.date[:4]), int(tx.date[5:7]))
        except (ValueError, IndexError):
            tx_ym = active_ym
    selectable_periods = list_selectable_budget_periods(db, active_ym, include_ym=tx_ym)

    ctx = build_context(
        request,
        tx=tx,
        categories=categories,
        source=source,
        tx_period_value=f"{tx_ym[0]:04d}-{tx_ym[1]:02d}",
        selectable_periods=selectable_periods,
    )
    return templates.TemplateResponse(request, "partials/transaction_edit_row.html", ctx)


@router.get("/transactions/{tx_id}/row", response_class=HTMLResponse)
def get_transaction_row(
    request: Request,
    tx_id: int,
    source: str = Query("home"),
    db: Session = Depends(get_db),
):
    tx = db.scalar(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.id == tx_id)
    )
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaktionen hittades inte.")
    ctx = build_context(request, tx=tx, source=source)
    return templates.TemplateResponse(request, "partials/transaction_row.html", ctx)


@router.post("/transactions/{tx_id}", response_class=HTMLResponse)
def update_transaction(
    request: Request,
    tx_id: int,
    tx_date: str = Form(..., alias="date"),
    amount: str = Form(...),
    category_id: int = Form(...),
    account: str = Form(...),
    split_type: str = Form(...),
    payment_method: str = Form(""),
    budget_period: Optional[str] = Form(None),
    is_reimbursed: Optional[str] = Form(None),
    note: str = Form(""),
    source: str = Form("home"),
    redirect_to: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("HX-Request") == "true"
    tx = db.get(Transaction, tx_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaktionen hittades inte.")
    target_cat = db.get(Category, category_id)
    if target_cat is None:
        raise HTTPException(status_code=400, detail="Ogiltig kategori.")
    if account not in VALID_ACCOUNTS:
        raise HTTPException(status_code=400, detail="Ogiltigt konto.")
    if split_type not in VALID_SPLIT_TYPES:
        raise HTTPException(status_code=400, detail="Ogiltig fördelning.")

    try:
        parsed_amount = parse_decimal(amount)
        cleaned_pm = _clean_payment_method(payment_method)
        parsed_period = parse_budget_period(budget_period) if budget_period is not None else None
    except ValueError as exc:
        if is_htmx:
            return PlainTextResponse(str(exc), status_code=400)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    tx.date = tx_date.strip()
    tx.amount = parsed_amount
    tx.category_id = category_id
    tx.account = account
    tx.split_type = split_type
    tx.payment_method = cleaned_pm
    if parsed_period is not None:
        tx.budget_year, tx.budget_month = parsed_period
    can_settle = is_settleable_outlay_fields(split_type, account, target_cat.type)
    tx.is_reimbursed = (is_reimbursed is not None) if can_settle else False
    tx.note = note.strip() or None
    remember_description_category(db, tx.note, target_cat)
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Databasfel vid uppdatering av transaktion #%s", tx_id)
        err_msg = f"Kunde inte uppdatera transaktionen: {getattr(exc, 'orig', exc)}"
        if is_htmx:
            return PlainTextResponse(err_msg, status_code=500)
        raise HTTPException(status_code=500, detail=err_msg) from exc

    tx_loaded = db.scalar(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.id == tx_id)
    )

    if is_htmx:
        if source == "month":
            response = HTMLResponse("")
            response.headers["HX-Refresh"] = "true"
            return response
        summary = _current_month_summary(db)
        ctx = build_context(
            request,
            tx=tx_loaded,
            source=source,
            summary=summary,
            pocket_debt=_pocket_debt_for_summary(summary),
            oob_summary=True,
            oob_pocket_debt=True,
        )
        return templates.TemplateResponse(request, "partials/transaction_row.html", ctx)

    return RedirectResponse(url=redirect_to or "/", status_code=303)


@router.post("/transactions/{tx_id}/toggle-reimbursed", response_class=HTMLResponse)
def toggle_reimbursed(
    request: Request,
    tx_id: int,
    source: str = Query("home"),
    redirect_to: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    tx = db.scalar(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.id == tx_id)
    )
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaktionen hittades inte.")
    tx.is_reimbursed = not tx.is_reimbursed
    db.commit()
    db.refresh(tx)

    if request.headers.get("HX-Request") == "true":
        if source == "month":
            response = HTMLResponse("")
            response.headers["HX-Refresh"] = "true"
            return response
        tx_loaded = db.scalar(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(Transaction.id == tx_id)
        )
        summary = _current_month_summary(db)
        ctx = build_context(
            request,
            tx=tx_loaded,
            source=source,
            summary=summary,
            pocket_debt=_pocket_debt_for_summary(summary),
            oob_summary=True,
            oob_pocket_debt=True,
        )
        return templates.TemplateResponse(request, "partials/transaction_row.html", ctx)

    safe_redirect = redirect_to if (redirect_to and redirect_to.startswith("/")) else "/"
    return RedirectResponse(url=safe_redirect, status_code=303)


@router.delete("/transactions/{tx_id}", response_class=HTMLResponse)
@router.post("/transactions/{tx_id}/delete", response_class=HTMLResponse)
def delete_transaction(
    request: Request,
    tx_id: int,
    source: str = Query("home"),
    redirect_to: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    tx = db.get(Transaction, tx_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaktionen hittades inte.")
    db.delete(tx)
    db.commit()

    if request.headers.get("HX-Request") == "true":
        if source == "month":
            response = HTMLResponse("")
            response.headers["HX-Refresh"] = "true"
            return response
        summary = _current_month_summary(db)
        ctx = build_context(
            request,
            recent_transactions=_recent_transactions(db),
            summary=summary,
            pocket_debt=_pocket_debt_for_summary(summary),
            flash_message="Transaktionen raderades.",
            oob_summary=True,
            oob_pocket_debt=True,
        )
        return templates.TemplateResponse(request, "partials/recent_transactions.html", ctx)

    return RedirectResponse(url=redirect_to or "/", status_code=303)
