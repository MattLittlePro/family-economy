from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Category, Loan, LoanPayment, Transaction

ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
CENT = Decimal("0.01")


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LoanSummary:
    loan: Loan
    total_amortized: Decimal
    total_interest: Decimal
    remaining_debt: Decimal
    paid_percentage: Decimal
    payment_count: int


def get_loan_summary(loan: Loan) -> LoanSummary:
    total_amortized = ZERO
    total_interest = ZERO
    for p in loan.payments:
        total_amortized += Decimal(p.amortization)
        total_interest += Decimal(p.interest)

    total_amortized = quantize_money(total_amortized)
    total_interest = quantize_money(total_interest)
    initial = quantize_money(Decimal(loan.initial_amount))
    remaining = quantize_money(initial - total_amortized)
    if remaining < ZERO:
        remaining = ZERO

    if initial > ZERO:
        pct = (total_amortized / initial * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if pct > HUNDRED:
            pct = Decimal("100.0")
    else:
        pct = Decimal("0.0")

    return LoanSummary(
        loan=loan,
        total_amortized=total_amortized,
        total_interest=total_interest,
        remaining_debt=remaining,
        paid_percentage=pct,
        payment_count=len(loan.payments),
    )


def list_loan_summaries(session: Session, *, include_inactive: bool = False) -> list[LoanSummary]:
    stmt = select(Loan).options(joinedload(Loan.payments)).order_by(Loan.is_active.desc(), Loan.name)
    if not include_inactive:
        stmt = stmt.where(Loan.is_active.is_(True))
    loans = session.scalars(stmt).unique().all()
    return [get_loan_summary(loan) for loan in loans]


def _get_or_create_loan_category(session: Session, name: str) -> Category:
    existing = session.scalar(select(Category).where(Category.name == name))
    if existing is not None:
        return existing
    cat = Category(
        name=name,
        type="expense",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
        is_active=True,
    )
    session.add(cat)
    session.flush()
    return cat


def record_loan_payment(
    session: Session,
    *,
    loan_id: int,
    date: str,
    amortization: Decimal,
    interest: Decimal,
    account: str,
    note: Optional[str] = None,
    create_transactions: bool = False,
    split_type: str = "50/50",
) -> LoanPayment:
    loan = session.get(Loan, loan_id)
    if loan is None:
        raise ValueError(f"Lån #{loan_id} hittades inte.")

    amort = quantize_money(Decimal(amortization))
    intr = quantize_money(Decimal(interest))
    if amort < ZERO or intr < ZERO:
        raise ValueError("Amortering och ränta får inte vara negativa.")
    if amort == ZERO and intr == ZERO:
        raise ValueError("Ange minst ett belopp för amortering eller ränta.")

    linked_tx_id: Optional[int] = None
    label_note = f"{loan.name}" + (f" – {note}" if note else "")

    if create_transactions:
        if amort > ZERO:
            amort_cat = _get_or_create_loan_category(session, "Amortering")
            amort_tx = Transaction(
                date=date,
                amount=amort,
                category_id=amort_cat.id,
                account=account,
                split_type=split_type,
                note=f"Amortering: {label_note}",
                is_generated=False,
            )
            session.add(amort_tx)
            session.flush()
            linked_tx_id = amort_tx.id

        if intr > ZERO:
            intr_cat = _get_or_create_loan_category(session, "Ränta")
            intr_tx = Transaction(
                date=date,
                amount=intr,
                category_id=intr_cat.id,
                account=account,
                split_type=split_type,
                note=f"Ränta: {label_note}",
                is_generated=False,
            )
            session.add(intr_tx)
            session.flush()
            if linked_tx_id is None:
                linked_tx_id = intr_tx.id

    payment = LoanPayment(
        loan_id=loan.id,
        date=date,
        amortization=amort,
        interest=intr,
        account=account,
        transaction_id=linked_tx_id,
        note=note or None,
    )
    session.add(payment)
    session.commit()
    session.refresh(payment)
    return payment
