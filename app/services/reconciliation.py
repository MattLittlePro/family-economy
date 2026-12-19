from __future__ import annotations

import calendar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Category, Settlement, Transaction

ZERO = Decimal("0.00")
TWO = Decimal("2")
CENT = Decimal("0.01")


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_decimal(
    raw: str | Decimal | int | float | None,
    *,
    default: Optional[Decimal] = None,
    allow_negative: bool = False,
) -> Decimal:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is not None:
            return default
        raise ValueError("Belopp saknas.")
    if isinstance(raw, Decimal):
        val = raw
    else:
        cleaned = str(raw).strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            val = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Ogiltigt tal: {raw}") from exc
    if not allow_negative and val < ZERO:
        raise ValueError("Beloppet får inte vara negativt.")
    return val


def month_date_range(year: int, month: int) -> tuple[str, str]:
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last_day:02d}"


@dataclass(frozen=True)
class MonthlyReconciliation:
    year: int
    month: int
    start_date: str
    end_date: str

    total_income: Decimal
    fixed_income: Decimal
    variable_income: Decimal

    total_expenses: Decimal
    fixed_expenses: Decimal
    variable_expenses: Decimal

    net_cashflow: Decimal

    shared_income_total: Decimal
    shared_expenses_total: Decimal
    shared_expenses_from_shared: Decimal
    outlay_a: Decimal
    outlay_b: Decimal

    personal_a_total: Decimal
    personal_b_total: Decimal
    personal_a_from_shared: Decimal
    personal_b_from_shared: Decimal
    a_paid_for_b: Decimal
    b_paid_for_a: Decimal

    disposable_shared: Decimal
    allowance_per_person: Decimal

    transfer_to_a: Decimal
    transfer_to_b: Decimal

    settled_shared_to_a: Decimal
    settled_shared_to_b: Decimal
    settled_a_to_b: Decimal
    settled_b_to_a: Decimal

    remaining_transfer_to_a: Decimal
    remaining_transfer_to_b: Decimal

    # Positivt värde = Användare B har nettoskuld till Användare A (B -> A)
    # Negativt värde = Användare A har nettoskuld till Användare B (A -> B)
    net_ab_balance: Decimal


def calculate_monthly_reconciliation(
    session: Session,
    year: int,
    month: int,
    *,
    allowance_override: Optional[Decimal] = None,
) -> MonthlyReconciliation:
    start_date, end_date = month_date_range(year, month)

    txs = session.scalars(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.date >= start_date, Transaction.date <= end_date)
    ).all()

    settlements = session.scalars(
        select(Settlement)
        .where(Settlement.date >= start_date, Settlement.date <= end_date)
    ).all()

    fixed_income = ZERO
    variable_income = ZERO
    fixed_expenses = ZERO
    variable_expenses = ZERO

    shared_income_total = ZERO
    shared_expenses_total = ZERO
    shared_expenses_from_shared = ZERO
    outlay_a = ZERO
    outlay_b = ZERO

    personal_a_total = ZERO
    personal_b_total = ZERO
    personal_a_from_shared = ZERO
    personal_b_from_shared = ZERO
    a_paid_for_b = ZERO
    b_paid_for_a = ZERO

    for tx in txs:
        amt = quantize_money(Decimal(tx.amount))
        cat = tx.category
        if cat.type == "income":
            if cat.cadence == "fixed":
                fixed_income += amt
            else:
                variable_income += amt
            if tx.split_type == "50/50":
                shared_income_total += amt
        else:
            if cat.cadence == "fixed":
                fixed_expenses += amt
            else:
                variable_expenses += amt

            if tx.split_type == "50/50":
                shared_expenses_total += amt
                if tx.account == "shared":
                    shared_expenses_from_shared += amt
                elif tx.account == "user_a":
                    outlay_a += amt
                elif tx.account == "user_b":
                    outlay_b += amt
            elif tx.split_type == "100_a":
                personal_a_total += amt
                if tx.account == "shared":
                    personal_a_from_shared += amt
                elif tx.account == "user_b":
                    b_paid_for_a += amt
            elif tx.split_type == "100_b":
                personal_b_total += amt
                if tx.account == "shared":
                    personal_b_from_shared += amt
                elif tx.account == "user_a":
                    a_paid_for_b += amt

    total_income = quantize_money(fixed_income + variable_income)
    total_expenses = quantize_money(fixed_expenses + variable_expenses)
    net_cashflow = quantize_money(total_income - total_expenses)

    disposable_shared = quantize_money(shared_income_total - shared_expenses_total)
    if allowance_override is not None:
        allowance_per_person = quantize_money(Decimal(allowance_override))
    else:
        allowance_per_person = quantize_money(disposable_shared / TWO)

    # Överföring från gemensamt konto till A respektive B:
    # Fickpengar + utlägg för gemensamma utgifter - privata utgifter dragna från shared
    # +/- direkta utlägg gjorda åt den andra parten.
    transfer_to_a = quantize_money(
        allowance_per_person + outlay_a - personal_a_from_shared + a_paid_for_b - b_paid_for_a
    )
    transfer_to_b = quantize_money(
        allowance_per_person + outlay_b - personal_b_from_shared + b_paid_for_a - a_paid_for_b
    )

    settled_shared_to_a = ZERO
    settled_shared_to_b = ZERO
    settled_a_to_shared = ZERO
    settled_b_to_shared = ZERO
    settled_a_to_b = ZERO
    settled_b_to_a = ZERO

    for s in settlements:
        amt = quantize_money(Decimal(s.amount))
        if s.from_user == "shared" and s.to_user == "user_a":
            settled_shared_to_a += amt
        elif s.from_user == "shared" and s.to_user == "user_b":
            settled_shared_to_b += amt
        elif s.from_user == "user_a" and s.to_user == "shared":
            settled_a_to_shared += amt
        elif s.from_user == "user_b" and s.to_user == "shared":
            settled_b_to_shared += amt
        elif s.from_user == "user_a" and s.to_user == "user_b":
            settled_a_to_b += amt
        elif s.from_user == "user_b" and s.to_user == "user_a":
            settled_b_to_a += amt

    remaining_transfer_to_a = quantize_money(
        transfer_to_a - settled_shared_to_a + settled_a_to_shared
    )
    remaining_transfer_to_b = quantize_money(
        transfer_to_b - settled_shared_to_b + settled_b_to_shared
    )

    # Direkt nettoskuld mellan A och B utifrån privata utlägg och regleringar dem emellan
    net_ab_balance = quantize_money(
        (outlay_a - outlay_b) / TWO
        + a_paid_for_b
        - b_paid_for_a
        - settled_b_to_a
        + settled_a_to_b
    )

    return MonthlyReconciliation(
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        total_income=total_income,
        fixed_income=quantize_money(fixed_income),
        variable_income=quantize_money(variable_income),
        total_expenses=total_expenses,
        fixed_expenses=quantize_money(fixed_expenses),
        variable_expenses=quantize_money(variable_expenses),
        net_cashflow=net_cashflow,
        shared_income_total=quantize_money(shared_income_total),
        shared_expenses_total=quantize_money(shared_expenses_total),
        shared_expenses_from_shared=quantize_money(shared_expenses_from_shared),
        outlay_a=quantize_money(outlay_a),
        outlay_b=quantize_money(outlay_b),
        personal_a_total=quantize_money(personal_a_total),
        personal_b_total=quantize_money(personal_b_total),
        personal_a_from_shared=quantize_money(personal_a_from_shared),
        personal_b_from_shared=quantize_money(personal_b_from_shared),
        a_paid_for_b=quantize_money(a_paid_for_b),
        b_paid_for_a=quantize_money(b_paid_for_a),
        disposable_shared=disposable_shared,
        allowance_per_person=allowance_per_person,
        transfer_to_a=transfer_to_a,
        transfer_to_b=transfer_to_b,
        settled_shared_to_a=quantize_money(settled_shared_to_a),
        settled_shared_to_b=quantize_money(settled_shared_to_b),
        settled_a_to_b=quantize_money(settled_a_to_b),
        settled_b_to_a=quantize_money(settled_b_to_a),
        remaining_transfer_to_a=remaining_transfer_to_a,
        remaining_transfer_to_b=remaining_transfer_to_b,
        net_ab_balance=net_ab_balance,
    )


def generate_fixed_monthly_transactions(
    session: Session,
    year: int,
    month: int,
) -> list[Transaction]:
    """Genererar stående månadsposter för alla aktiva fixed-kategorier (idempotent)."""
    start_date, end_date = month_date_range(year, month)

    fixed_categories = session.scalars(
        select(Category)
        .where(Category.is_active.is_(True), Category.cadence == "fixed")
        .order_by(Category.type.desc(), Category.group_name, Category.name)
    ).all()

    already_generated_category_ids = set(
        session.scalars(
            select(Transaction.category_id).where(
                Transaction.date >= start_date,
                Transaction.date <= end_date,
                Transaction.is_generated.is_(True),
            )
        ).all()
    )

    created: list[Transaction] = []
    for cat in fixed_categories:
        if cat.id in already_generated_category_ids:
            continue
        tx = Transaction(
            date=start_date,
            amount=quantize_money(cat.default_amount) if cat.default_amount is not None else ZERO,
            category_id=cat.id,
            account=cat.default_account,
            split_type=cat.default_split,
            note="Stående månadspost",
            is_generated=True,
        )
        session.add(tx)
        created.append(tx)

    if created:
        session.commit()
        for tx in created:
            session.refresh(tx)
    return created
