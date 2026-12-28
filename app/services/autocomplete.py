from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import STARTER_DESCRIPTION_MAPPINGS, UNSPECIFIED_CATEGORY_NAME
from app.models import Category, DescriptionCategoryRule, Transaction, utc_now_iso


def clean_description(text: str | None) -> str:
    """Trimmar och normaliserar blanksteg i en beskrivning."""
    if not text:
        return ""
    return " ".join(text.strip().split())[:120]


def normalize_description_key(text: str | None) -> str:
    """Skapar skiftlägesokänslig nyckel för beskrivningsmatchning."""
    return clean_description(text).lower()


def remember_description_category(
    session: Session,
    description: str | None,
    category: Optional[Category],
) -> None:
    """Sparar eller uppdaterar senast använda kategori för en beskrivning.

    Skriver inte över en specifik regel med standardkategorin 'Ej specificerat'.
    """
    display = clean_description(description)
    if not display or category is None:
        return
    if category.name.strip().lower() == UNSPECIFIED_CATEGORY_NAME.lower():
        return

    norm_key = display.lower()
    existing = session.scalar(
        select(DescriptionCategoryRule).where(
            DescriptionCategoryRule.normalized_key == norm_key
        )
    )
    if existing is not None:
        existing.description = display
        existing.category_id = category.id
        existing.updated_at = utc_now_iso()
    else:
        session.add(
            DescriptionCategoryRule(
                description=display,
                normalized_key=norm_key,
                category_id=category.id,
            )
        )
    session.flush()


def list_description_suggestions(
    session: Session,
    *,
    max_history: int = 300,
) -> list[dict]:
    """Returnerar beskrivningsförslag med tillhörande kategori för Snabbutlägg.

    Prioritetsordning per normaliserad beskrivning:
      1. Sparade/inlärda regler (DescriptionCategoryRule, senast uppdaterad först)
      2. Startkopplingar (STARTER_DESCRIPTION_MAPPINGS) vars målkategori är aktiv
      3. Historiska transaktioner (senaste specifika kategori först, därefter övriga)
    """
    active_cats = list(
        session.scalars(select(Category).where(Category.is_active.is_(True))).all()
    )
    cats_by_id = {cat.id: cat for cat in active_cats}
    cats_by_lower = {cat.name.strip().lower(): cat for cat in active_cats}
    unspecified_lower = UNSPECIFIED_CATEGORY_NAME.lower()

    by_key: dict[str, dict] = {}

    # 1. Sparade / inlärda regler (inkl. seedade startkopplingar)
    rules = list(
        session.scalars(
            select(DescriptionCategoryRule).order_by(
                DescriptionCategoryRule.updated_at.desc(),
                DescriptionCategoryRule.id.desc(),
            )
        ).all()
    )
    for rule in rules:
        cat = cats_by_id.get(rule.category_id)
        if cat is None:
            continue
        by_key[rule.normalized_key] = {
            "description": rule.description,
            "normalized_key": rule.normalized_key,
            "category_id": cat.id,
            "category_name": cat.name,
            "group_name": cat.group_name,
            "is_specific": cat.name.strip().lower() != unspecified_lower,
        }

    # 2. Dynamisk fallback för startkopplingar (t.ex. om målkategorin skapats utan omstart)
    for display_desc, candidate_names in STARTER_DESCRIPTION_MAPPINGS:
        norm_key = normalize_description_key(display_desc)
        if norm_key in by_key:
            continue
        matched_cat = None
        for cand in candidate_names:
            matched_cat = cats_by_lower.get(cand.strip().lower())
            if matched_cat is not None:
                break
        if matched_cat is not None:
            by_key[norm_key] = {
                "description": display_desc,
                "normalized_key": norm_key,
                "category_id": matched_cat.id,
                "category_name": matched_cat.name,
                "group_name": matched_cat.group_name,
                "is_specific": True,
            }

    # 3. Historiska transaktioner (senaste först)
    recent_txs = list(
        session.scalars(
            select(Transaction)
            .where(
                Transaction.is_generated.is_(False),
                Transaction.note.is_not(None),
                Transaction.note != "",
            )
            .order_by(Transaction.date.desc(), Transaction.id.desc())
            .limit(max_history)
        ).all()
    )
    for tx in recent_txs:
        display = clean_description(tx.note)
        if not display:
            continue
        norm_key = display.lower()
        cat = cats_by_id.get(tx.category_id)
        if cat is None:
            continue
        is_specific = cat.name.strip().lower() != unspecified_lower
        existing_entry = by_key.get(norm_key)
        if existing_entry is None or (not existing_entry["is_specific"] and is_specific):
            by_key[norm_key] = {
                "description": display,
                "normalized_key": norm_key,
                "category_id": cat.id,
                "category_name": cat.name,
                "group_name": cat.group_name,
                "is_specific": is_specific,
            }

    sorted_items = sorted(
        by_key.values(),
        key=lambda item: (not item["is_specific"], item["description"].lower()),
    )
    return [
        {
            "description": item["description"],
            "normalized_key": item["normalized_key"],
            "category_id": item["category_id"],
            "category_name": item["category_name"],
            "group_name": item["group_name"],
            "is_specific": item["is_specific"],
        }
        for item in sorted_items
    ]


def resolve_suggested_category_id(
    session: Session,
    description: str | None,
) -> Optional[int]:
    """Hittar rekommenderad kategori-ID (exakt eller första-ord-match) för en beskrivning."""
    norm = normalize_description_key(description)
    if not norm:
        return None

    suggestions = list_description_suggestions(session)
    by_key = {s["normalized_key"]: s for s in suggestions if s["is_specific"]}

    if norm in by_key:
        return int(by_key[norm]["category_id"])

    first_word = norm.split(" ", 1)[0]
    if first_word in by_key:
        return int(by_key[first_word]["category_id"])

    return None
