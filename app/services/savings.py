from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Category, SavingsAccount, Transaction

ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
CENT = Decimal("0.01")


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SavingsSummary:
    account: SavingsAccount
    starting_balance: Decimal
    contributed_total: Decimal
    contributed_this_year: Decimal
    current_balance: Decimal
    progress_pct: Optional[Decimal]


def _contributed_for_category(
    session: Session,
    category_id: Optional[int],
    starting_date: str,
    *,
    reference_year: int,
) -> tuple[Decimal, Decimal]:
    if category_id is None:
        return ZERO, ZERO
    txs = session.scalars(
        select(Transaction).where(
            Transaction.category_id == category_id,
            Transaction.date >= starting_date,
        )
    ).all()
    year_start = f"{reference_year:04d}-01-01"
    year_end = f"{reference_year:04d}-12-31"
    total = ZERO
    this_year = ZERO
    for tx in txs:
        amt = Decimal(tx.amount)
        total += amt
        if year_start <= tx.date <= year_end:
            this_year += amt
    return quantize_money(total), quantize_money(this_year)


def get_savings_summary(
    session: Session,
    account: SavingsAccount,
    *,
    reference_year: Optional[int] = None,
) -> SavingsSummary:
    ref_year = reference_year or date.today().year
    starting = quantize_money(Decimal(account.starting_balance))
    contributed_total, contributed_year = _contributed_for_category(
        session,
        account.category_id,
        account.starting_date,
        reference_year=ref_year,
    )
    current = quantize_money(starting + contributed_total)

    progress_pct: Optional[Decimal] = None
    if account.target_amount is not None and Decimal(account.target_amount) > ZERO:
        raw_pct = (current / Decimal(account.target_amount) * HUNDRED).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        progress_pct = min(Decimal("100.0"), max(Decimal("0.0"), raw_pct))

    return SavingsSummary(
        account=account,
        starting_balance=starting,
        contributed_total=contributed_total,
        contributed_this_year=contributed_year,
        current_balance=current,
        progress_pct=progress_pct,
    )


def list_savings_summaries(
    session: Session,
    *,
    include_inactive: bool = False,
    reference_year: Optional[int] = None,
) -> list[SavingsSummary]:
    stmt = (
        select(SavingsAccount)
        .options(joinedload(SavingsAccount.category))
        .order_by(SavingsAccount.is_active.desc(), SavingsAccount.name)
    )
    if not include_inactive:
        stmt = stmt.where(SavingsAccount.is_active.is_(True))
    accounts = session.scalars(stmt).all()
    return [get_savings_summary(session, acc, reference_year=reference_year) for acc in accounts]


def create_savings_account(
    session: Session,
    *,
    name: str,
    starting_balance: Decimal,
    starting_date: str,
    category_id: Optional[int] = None,
    target_amount: Optional[Decimal] = None,
    note: Optional[str] = None,
    auto_create_category: bool = False,
    monthly_amount: Optional[Decimal] = None,
) -> SavingsAccount:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise ValueError("Namn på sparkonto får inte vara tomt.")

    linked_cat_id = category_id
    if linked_cat_id is None and auto_create_category:
        existing_cat = session.scalar(select(Category).where(Category.name == cleaned_name))
        if existing_cat is not None:
            linked_cat_id = existing_cat.id
            if monthly_amount is not None:
                existing_cat.default_amount = quantize_money(monthly_amount)
        else:
            new_cat = Category(
                name=cleaned_name,
                type="allocation",
                cadence="fixed",
                group_name="Sparande",
                default_account="shared",
                default_split="50/50",
                default_amount=quantize_money(monthly_amount) if monthly_amount is not None else None,
                is_active=True,
            )
            session.add(new_cat)
            session.flush()
            linked_cat_id = new_cat.id
    elif linked_cat_id is not None and monthly_amount is not None:
        existing_cat = session.get(Category, linked_cat_id)
        if existing_cat is not None:
            existing_cat.default_amount = quantize_money(monthly_amount)

    acc = SavingsAccount(
        name=cleaned_name,
        category_id=linked_cat_id,
        starting_balance=quantize_money(starting_balance),
        starting_date=starting_date.strip(),
        target_amount=quantize_money(target_amount) if target_amount is not None else None,
        note=note.strip() if note else None,
        is_active=True,
    )
    session.add(acc)
    session.commit()
    session.refresh(acc)
    return acc


def update_savings_account(
    session: Session,
    *,
    account_id: int,
    name: str,
    starting_date: str,
    category_id: Optional[int] = None,
    starting_balance: Optional[Decimal] = None,
    desired_current_balance: Optional[Decimal] = None,
    target_amount: Optional[Decimal] = None,
    note: Optional[str] = None,
    monthly_amount: Optional[Decimal] = None,
    update_monthly_amount: bool = False,
) -> SavingsAccount:
    acc = session.get(SavingsAccount, account_id)
    if acc is None:
        raise ValueError(f"Sparkonto #{account_id} hittades inte.")

    cleaned_name = name.strip()
    if not cleaned_name:
        raise ValueError("Namn på sparkonto får inte vara tomt.")

    old_name = acc.name
    cleaned_date = starting_date.strip()
    acc.name = cleaned_name
    acc.category_id = category_id
    acc.starting_date = cleaned_date
    acc.target_amount = quantize_money(target_amount) if target_amount is not None else None
    acc.note = note.strip() if note else None

    if acc.category_id is not None:
        linked_cat = session.get(Category, acc.category_id)
        if linked_cat is not None:
            if update_monthly_amount:
                linked_cat.default_amount = (
                    quantize_money(monthly_amount) if monthly_amount is not None else None
                )
            if old_name != cleaned_name and linked_cat.name == old_name:
                conflict = session.scalar(
                    select(Category.id).where(
                        Category.name == cleaned_name,
                        Category.id != linked_cat.id,
                    )
                )
                if conflict is None:
                    linked_cat.name = cleaned_name

    if desired_current_balance is not None:
        contributed_total, _ = _contributed_for_category(
            session,
            category_id,
            cleaned_date,
            reference_year=date.today().year,
        )
        acc.starting_balance = quantize_money(Decimal(desired_current_balance) - contributed_total)
    elif starting_balance is not None:
        acc.starting_balance = quantize_money(starting_balance)

    session.commit()
    session.refresh(acc)
    return acc
