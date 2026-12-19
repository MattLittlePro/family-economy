from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Category
from app.services.reconciliation import parse_decimal
from app.web import build_context, templates

router = APIRouter(prefix="/categories")

SUGGESTED_GROUPS = ["Inkomst", "Boende", "Drift", "Bil", "Hushåll", "Sparande", "Fickpengar", "Övrigt"]


@router.get("", response_class=HTMLResponse)
def list_categories(
    request: Request,
    show_archived: bool = Query(False),
    edit_id: Optional[int] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    stmt = select(Category).order_by(
        Category.is_active.desc(),
        Category.type.asc(),
        Category.group_name.asc(),
        Category.name.asc(),
    )
    if not show_archived:
        stmt = stmt.where(Category.is_active.is_(True))
    categories = list(db.scalars(stmt).all())

    existing_groups = sorted(
        set(SUGGESTED_GROUPS)
        | {c.group_name for c in db.scalars(select(Category)).all() if c.group_name}
    )
    editing = db.get(Category, edit_id) if edit_id else None

    ctx = build_context(
        request,
        active_nav="categories",
        categories=categories,
        show_archived=show_archived,
        existing_groups=existing_groups,
        editing=editing,
        error=error,
    )
    return templates.TemplateResponse(request, "categories.html", ctx)


@router.post("", response_class=HTMLResponse)
def create_category(
    name: str = Form(...),
    cat_type: str = Form(..., alias="type"),
    cadence: str = Form(...),
    group_name: str = Form("Övrigt"),
    default_account: str = Form("shared"),
    default_split: str = Form("50/50"),
    default_amount: str = Form(""),
    db: Session = Depends(get_db),
):
    cleaned_name = name.strip()
    if not cleaned_name:
        return RedirectResponse(url="/categories?error=Namn+f%C3%A5r+inte+vara+tomt", status_code=303)

    parsed_default = None
    if default_amount.strip():
        try:
            parsed_default = parse_decimal(default_amount)
        except ValueError as exc:
            return RedirectResponse(url=f"/categories?error={exc}", status_code=303)

    cat = Category(
        name=cleaned_name,
        type=cat_type,
        cadence=cadence,
        group_name=group_name.strip() or "Övrigt",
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


@router.post("/{cat_id}", response_class=HTMLResponse)
def update_category(
    cat_id: int,
    name: str = Form(...),
    cat_type: str = Form(..., alias="type"),
    cadence: str = Form(...),
    group_name: str = Form("Övrigt"),
    default_account: str = Form("shared"),
    default_split: str = Form("50/50"),
    default_amount: str = Form(""),
    db: Session = Depends(get_db),
):
    cat = db.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="Kategorin hittades inte.")

    parsed_default = None
    if default_amount.strip():
        parsed_default = parse_decimal(default_amount)

    cat.name = name.strip()
    cat.type = cat_type
    cat.cadence = cadence
    cat.group_name = group_name.strip() or "Övrigt"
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
