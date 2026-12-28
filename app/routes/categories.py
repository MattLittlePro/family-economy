from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import VALID_ACCOUNTS, VALID_CADENCES, VALID_CATEGORY_TYPES, VALID_SPLIT_TYPES
from app.database import (
    DEFAULT_GROUP_NAME,
    ensure_default_group,
    ensure_group_exists,
    find_group_ci,
    get_db,
    sync_category_groups,
)
from app.models import BudgetEnvelope, Category, CategoryGroup, Transaction
from app.services.reconciliation import parse_decimal
from app.web import build_context, templates

router = APIRouter(prefix="/categories")


@router.get("", response_class=HTMLResponse)
def list_categories(
    request: Request,
    show_archived: bool = Query(False),
    edit_id: Optional[int] = Query(None),
    edit_envelope_id: Optional[int] = Query(None),
    edit_group_id: Optional[int] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    sync_category_groups(db)
    db.commit()

    stmt = select(Category).order_by(
        Category.is_active.desc(),
        Category.type.asc(),
        Category.group_name.asc(),
        Category.name.asc(),
    )
    if not show_archived:
        stmt = stmt.where(Category.is_active.is_(True))
    categories = list(db.scalars(stmt).all())

    envelopes = list(
        db.scalars(
            select(BudgetEnvelope).order_by(BudgetEnvelope.is_active.desc(), BudgetEnvelope.name)
        ).all()
    )

    groups = list(db.scalars(select(CategoryGroup).order_by(CategoryGroup.name.asc())).all())
    all_categories = list(db.scalars(select(Category)).all())
    cat_counts: dict[str, int] = {}
    for cat in all_categories:
        cat_counts[cat.group_name] = cat_counts.get(cat.group_name, 0) + 1
    env_counts: dict[str, int] = {}
    for env in envelopes:
        env_counts[env.group_name] = env_counts.get(env.group_name, 0) + 1

    group_rows = [
        {
            "group": grp,
            "category_count": cat_counts.get(grp.name, 0),
            "envelope_count": env_counts.get(grp.name, 0),
            "is_default": grp.name.lower() == DEFAULT_GROUP_NAME.lower(),
        }
        for grp in groups
    ]
    existing_groups = [grp.name for grp in groups]

    editing = db.get(Category, edit_id) if edit_id else None
    editing_envelope = db.get(BudgetEnvelope, edit_envelope_id) if edit_envelope_id else None
    editing_group = db.get(CategoryGroup, edit_group_id) if edit_group_id else None

    ctx = build_context(
        request,
        active_nav="categories",
        categories=categories,
        envelopes=envelopes,
        groups=groups,
        group_rows=group_rows,
        default_group_name=DEFAULT_GROUP_NAME,
        show_archived=show_archived,
        existing_groups=existing_groups,
        editing=editing,
        editing_envelope=editing_envelope,
        editing_group=editing_group,
        default_opening_date=f"{date.today().year:04d}-01-01",
        error=error,
    )
    return templates.TemplateResponse(request, "categories.html", ctx)


@router.post("/groups", response_class=RedirectResponse)
def create_group(
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    cleaned = name.strip()
    if not cleaned:
        return RedirectResponse(
            url="/categories?error=Gruppnamn+f%C3%A5r+inte+vara+tomt", status_code=303
        )
    if find_group_ci(db, cleaned) is not None:
        return RedirectResponse(
            url="/categories?error=Det+finns+redan+en+grupp+med+det+namnet", status_code=303
        )
    db.add(CategoryGroup(name=cleaned))
    db.commit()
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/groups/{group_id}", response_class=RedirectResponse)
def update_group(
    group_id: int,
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    grp = db.get(CategoryGroup, group_id)
    if grp is None:
        raise HTTPException(status_code=404, detail="Gruppen hittades inte.")
    if grp.name.lower() == DEFAULT_GROUP_NAME.lower():
        return RedirectResponse(
            url=f"/categories?error={quote_plus(f'Standardgruppen {DEFAULT_GROUP_NAME} kan inte byta namn')}",
            status_code=303,
        )

    cleaned = name.strip()
    if not cleaned:
        return RedirectResponse(
            url=f"/categories?edit_group_id={group_id}&error=Gruppnamn+f%C3%A5r+inte+vara+tomt",
            status_code=303,
        )

    conflict = find_group_ci(db, cleaned)
    if conflict is not None and conflict.id != group_id:
        return RedirectResponse(
            url=f"/categories?edit_group_id={group_id}&error=Det+finns+redan+en+grupp+med+det+namnet",
            status_code=303,
        )

    old_name = grp.name
    grp.name = cleaned
    db.execute(
        update(Category).where(Category.group_name == old_name).values(group_name=cleaned)
    )
    db.execute(
        update(BudgetEnvelope)
        .where(BudgetEnvelope.group_name == old_name)
        .values(group_name=cleaned)
    )
    db.commit()
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/groups/{group_id}/delete", response_class=RedirectResponse)
def delete_group(
    group_id: int,
    db: Session = Depends(get_db),
):
    grp = db.get(CategoryGroup, group_id)
    if grp is None:
        return RedirectResponse(url="/categories", status_code=303)
    if grp.name.lower() == DEFAULT_GROUP_NAME.lower():
        return RedirectResponse(
            url=f"/categories?error={quote_plus(f'Standardgruppen {DEFAULT_GROUP_NAME} kan inte tas bort')}",
            status_code=303,
        )

    default_grp = ensure_default_group(db)

    linked_envelopes = list(
        db.scalars(select(BudgetEnvelope).where(BudgetEnvelope.group_name == grp.name)).all()
    )
    if linked_envelopes:
        existing_default_env = db.scalar(
            select(BudgetEnvelope).where(BudgetEnvelope.group_name == default_grp.name)
        )
        if existing_default_env is not None:
            return RedirectResponse(
                url=(
                    "/categories?error="
                    + quote_plus(
                        f"Gruppen har ett utjämningskuvert och {default_grp.name} har redan ett kuvert – byt grupp på kuvertet först"
                    )
                ),
                status_code=303,
            )
        for env in linked_envelopes:
            env.group_name = default_grp.name

    db.execute(
        update(Category)
        .where(Category.group_name == grp.name)
        .values(group_name=default_grp.name)
    )
    db.delete(grp)
    db.commit()
    return RedirectResponse(url="/categories", status_code=303)


@router.post("", response_class=HTMLResponse)
def create_category(
    name: str = Form(...),
    cat_type: str = Form(..., alias="type"),
    cadence: str = Form(...),
    group_name: str = Form(DEFAULT_GROUP_NAME),
    default_account: str = Form("shared"),
    default_split: str = Form("50/50"),
    default_amount: str = Form(""),
    db: Session = Depends(get_db),
):
    cleaned_name = name.strip()
    if not cleaned_name:
        return RedirectResponse(url="/categories?error=Namn+f%C3%A5r+inte+vara+tomt", status_code=303)
    if cat_type not in VALID_CATEGORY_TYPES or cadence not in VALID_CADENCES:
        return RedirectResponse(url="/categories?error=Ogiltig+typ+eller+kadens", status_code=303)
    if default_account not in VALID_ACCOUNTS or default_split not in VALID_SPLIT_TYPES:
        return RedirectResponse(url="/categories?error=Ogiltigt+konto+eller+f%C3%B6rdelning", status_code=303)

    parsed_default = None
    if default_amount.strip():
        try:
            parsed_default = parse_decimal(default_amount)
        except ValueError as exc:
            return RedirectResponse(url=f"/categories?error={quote_plus(str(exc))}", status_code=303)

    canonical_group = ensure_group_exists(db, group_name.strip() or DEFAULT_GROUP_NAME)
    cat = Category(
        name=cleaned_name,
        type=cat_type,
        cadence=cadence,
        group_name=canonical_group.name,
        default_account=default_account,
        default_split=default_split,
        default_amount=parsed_default,
        is_active=True,
    )
    db.add(cat)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url="/categories?error=Det+finns+redan+en+kategori+med+det+namnet",
            status_code=303,
        )

    return RedirectResponse(url="/categories", status_code=303)


@router.post("/envelopes", response_class=RedirectResponse)
def create_envelope(
    name: str = Form(...),
    group_name: str = Form(...),
    monthly_budget: str = Form(...),
    opening_balance: str = Form("0"),
    opening_date: str = Form(...),
    direct_debit: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    cleaned_name = name.strip()
    cleaned_group = group_name.strip()
    if not cleaned_name or not cleaned_group:
        return RedirectResponse(
            url="/categories?error=Namn+och+grupp+kr%C3%A4vs+f%C3%B6r+kuvert", status_code=303
        )
    try:
        parsed_budget = parse_decimal(monthly_budget)
        parsed_opening = parse_decimal(opening_balance, default=Decimal("0.00"), allow_negative=True)
    except ValueError as exc:
        return RedirectResponse(url=f"/categories?error={quote_plus(str(exc))}", status_code=303)

    canonical_group = ensure_group_exists(db, cleaned_group)
    env = BudgetEnvelope(
        name=cleaned_name,
        group_name=canonical_group.name,
        monthly_budget=parsed_budget,
        opening_balance=parsed_opening,
        opening_date=opening_date.strip(),
        direct_debit=direct_debit is not None,
        is_active=True,
    )
    db.add(env)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url="/categories?error=Det+finns+redan+ett+kuvert+med+det+namnet+eller+gruppen",
            status_code=303,
        )
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/envelopes/{env_id}", response_class=RedirectResponse)
def update_envelope(
    env_id: int,
    name: str = Form(...),
    group_name: str = Form(...),
    monthly_budget: str = Form(...),
    opening_balance: str = Form("0"),
    opening_date: str = Form(...),
    direct_debit: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    env = db.get(BudgetEnvelope, env_id)
    if env is None:
        raise HTTPException(status_code=404, detail="Kuvertet hittades inte.")
    try:
        parsed_budget = parse_decimal(monthly_budget)
        parsed_opening = parse_decimal(opening_balance, default=Decimal("0.00"), allow_negative=True)
    except ValueError as exc:
        return RedirectResponse(
            url=f"/categories?edit_envelope_id={env_id}&error={quote_plus(str(exc))}",
            status_code=303,
        )

    canonical_group = ensure_group_exists(db, group_name.strip() or DEFAULT_GROUP_NAME)
    env.name = name.strip()
    env.group_name = canonical_group.name
    env.monthly_budget = parsed_budget
    env.opening_balance = parsed_opening
    env.opening_date = opening_date.strip()
    env.direct_debit = direct_debit is not None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url=f"/categories?edit_envelope_id={env_id}&error=Namn+eller+grupp+anv%C3%A4nds+redan",
            status_code=303,
        )
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/envelopes/{env_id}/toggle-active", response_class=RedirectResponse)
def toggle_envelope_active(env_id: int, db: Session = Depends(get_db)):
    env = db.get(BudgetEnvelope, env_id)
    if env is None:
        raise HTTPException(status_code=404, detail="Kuvertet hittades inte.")
    env.is_active = not env.is_active
    db.commit()
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/envelopes/{env_id}/delete", response_class=RedirectResponse)
def delete_envelope(env_id: int, db: Session = Depends(get_db)):
    env = db.get(BudgetEnvelope, env_id)
    if env is not None:
        db.delete(env)
        db.commit()
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/{cat_id}", response_class=HTMLResponse)
def update_category(
    cat_id: int,
    name: str = Form(...),
    cat_type: str = Form(..., alias="type"),
    cadence: str = Form(...),
    group_name: str = Form(DEFAULT_GROUP_NAME),
    default_account: str = Form("shared"),
    default_split: str = Form("50/50"),
    default_amount: str = Form(""),
    db: Session = Depends(get_db),
):
    cat = db.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="Kategorin hittades inte.")
    if cat_type not in VALID_CATEGORY_TYPES or cadence not in VALID_CADENCES:
        return RedirectResponse(
            url=f"/categories?edit_id={cat_id}&error=Ogiltig+typ+eller+kadens", status_code=303
        )
    if default_account not in VALID_ACCOUNTS or default_split not in VALID_SPLIT_TYPES:
        return RedirectResponse(
            url=f"/categories?edit_id={cat_id}&error=Ogiltigt+konto+eller+f%C3%B6rdelning",
            status_code=303,
        )

    parsed_default = None
    if default_amount.strip():
        try:
            parsed_default = parse_decimal(default_amount)
        except ValueError as exc:
            return RedirectResponse(
                url=f"/categories?edit_id={cat_id}&error={quote_plus(str(exc))}", status_code=303
            )

    canonical_group = ensure_group_exists(db, group_name.strip() or DEFAULT_GROUP_NAME)
    cat.name = name.strip()
    cat.type = cat_type
    cat.cadence = cadence
    cat.group_name = canonical_group.name
    cat.default_account = default_account
    cat.default_split = default_split
    cat.default_amount = parsed_default

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(
            url=f"/categories?edit_id={cat_id}&error=Det+finns+redan+en+kategori+med+det+namnet",
            status_code=303,
        )

    return RedirectResponse(url="/categories", status_code=303)


@router.post("/{cat_id}/toggle-active", response_class=HTMLResponse)
def toggle_category_active(
    cat_id: int,
    show_archived: bool = Form(False),
    db: Session = Depends(get_db),
):
    cat = db.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="Kategorin hittades inte.")
    cat.is_active = not cat.is_active
    db.commit()
    suffix = "?show_archived=true" if show_archived else ""
    return RedirectResponse(url=f"/categories{suffix}", status_code=303)


@router.post("/{cat_id}/delete", response_class=RedirectResponse)
def delete_category(cat_id: int, db: Session = Depends(get_db)):
    cat = db.get(Category, cat_id)
    if cat is None:
        return RedirectResponse(url="/categories", status_code=303)
    tx_count = db.scalar(
        select(func.count(Transaction.id)).where(Transaction.category_id == cat_id)
    )
    if tx_count and tx_count > 0:
        return RedirectResponse(
            url="/categories?error=Kategorin+har+transaktioner+och+kan+inte+raderas+%E2%80%93+arkivera+den+i+st%C3%A4llet",
            status_code=303,
        )
    db.delete(cat)
    db.commit()
    return RedirectResponse(url="/categories", status_code=303)
