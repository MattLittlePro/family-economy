from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Category, FormulaField, FormulaTerm
from app.services.formula_engine import (
    CircularReferenceError,
    FormulaValidationError,
    add_formula_term,
    evaluate_all_formulas,
)
from app.services.reconciliation import month_date_range, parse_decimal
from app.web import build_context, templates

router = APIRouter(prefix="/formulas")


@router.get("", response_class=HTMLResponse)
def list_formulas(
    request: Request,
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    today = date.today()
    y = year or today.year
    m = month or today.month
    start_date, end_date = month_date_range(y, m)

    results = evaluate_all_formulas(db, start_date, end_date, only_month_visible=False)
    categories = list(
        db.scalars(select(Category).order_by(Category.group_name, Category.name)).all()
    )
    groups = sorted({c.group_name for c in categories if c.group_name})
    all_formulas = [r.formula for r in results]

    ctx = build_context(
        request,
        active_nav="formulas",
        formula_results=results,
        all_formulas=all_formulas,
        categories=categories,
        groups=groups,
        preview_year=y,
        preview_month=m,
        error=error,
    )
    return templates.TemplateResponse(request, "formulas.html", ctx)


@router.post("", response_class=RedirectResponse)
def create_formula(
    name: str = Form(...),
    description: str = Form(""),
    divisor: str = Form("1"),
    show_on_month: Optional[str] = Form(None),
    sort_order: int = Form(0),
    db: Session = Depends(get_db),
):
    cleaned = name.strip()
    if not cleaned:
        return RedirectResponse(url="/formulas?error=Namn+saknas", status_code=303)

    try:
        parsed_divisor = parse_decimal(divisor, allow_negative=True)
    except ValueError as exc:
        return RedirectResponse(url=f"/formulas?error={quote_plus(str(exc))}", status_code=303)

    if parsed_divisor == Decimal("0"):
        return RedirectResponse(
            url="/formulas?error=Divisor+f%C3%A5r+inte+vara+0", status_code=303
        )

    field = FormulaField(
        name=cleaned,
        description=description.strip() or None,
        divisor=parsed_divisor,
        show_on_month=show_on_month is not None,
        sort_order=sort_order,
    )
    db.add(field)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url="/formulas?error=Det+finns+redan+ett+ber%C3%A4kningsf%C3%A4lt+med+det+namnet",
            status_code=303,
        )

    return RedirectResponse(url="/formulas", status_code=303)


@router.post("/{formula_id}/delete", response_class=RedirectResponse)
def delete_formula(formula_id: int, db: Session = Depends(get_db)):
    field = db.get(FormulaField, formula_id)
    if field is None:
        raise HTTPException(status_code=404, detail="Beräkningsfältet hittades inte.")
    # Ta bort eventuella inkommande referenser först så SQLite FK inte stoppar raderingen
    referencing = db.scalars(
        select(FormulaTerm).where(FormulaTerm.target_formula_id == formula_id)
    ).all()
    for term in referencing:
        db.delete(term)
    db.delete(field)
    db.commit()
    return RedirectResponse(url="/formulas", status_code=303)


@router.post("/{formula_id}/terms")
def create_formula_term(
    request: Request,
    formula_id: int,
    operator: str = Form("+"),
    source_type: str = Form(...),
    target_category_id: Optional[str] = Form(None),
    target_group_name: Optional[str] = Form(None),
    target_formula_id: Optional[str] = Form(None),
    constant_value: Optional[str] = Form(None),
    filter_type: Optional[str] = Form(None),
    filter_cadence: Optional[str] = Form(None),
    filter_account: Optional[str] = Form(None),
    filter_split: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    field = db.get(FormulaField, formula_id)
    if field is None:
        raise HTTPException(status_code=404, detail="Beräkningsfältet hittades inte.")

    cat_id = int(target_category_id) if target_category_id and target_category_id.strip() else None
    ref_id = int(target_formula_id) if target_formula_id and target_formula_id.strip() else None
    const_val = None
    if source_type == "constant":
        try:
            const_val = parse_decimal(constant_value, allow_negative=True)
        except ValueError as exc:
            return RedirectResponse(
                url=f"/formulas?error={quote_plus(str(exc))}", status_code=303
            )

    try:
        add_formula_term(
            db,
            formula_field_id=formula_id,
            operator=operator,
            source_type=source_type,
            target_category_id=cat_id,
            target_group_name=target_group_name,
            target_formula_id=ref_id,
            constant_value=const_val,
            filter_type=filter_type,
            filter_cadence=filter_cadence,
            filter_account=filter_account,
            filter_split=filter_split,
            sort_order=len(field.terms) + 1,
        )
    except (CircularReferenceError, FormulaValidationError) as exc:
        if request.headers.get("Accept") == "application/json":
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse(
            url=f"/formulas?error={quote_plus(str(exc))}", status_code=303
        )

    return RedirectResponse(url="/formulas", status_code=303)


@router.post("/{formula_id}/terms/{term_id}/delete", response_class=RedirectResponse)
def delete_formula_term(formula_id: int, term_id: int, db: Session = Depends(get_db)):
    term = db.get(FormulaTerm, term_id)
    if term is not None and term.formula_field_id == formula_id:
        db.delete(term)
        db.commit()
    return RedirectResponse(url="/formulas", status_code=303)
