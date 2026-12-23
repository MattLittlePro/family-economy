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
    opening_amortized: Decimal
    payments_amortized: Decimal
    linked_tx_amortized: Decimal
    total_amortized: Decimal
    total_interest: Decimal
    remaining_debt: Decimal
    paid_percentage: Decimal
    payment_count: int


def get_loan_summary(loan: Loan, session: Optional[Session] = None) -> LoanSummary:
    opening_amortized = quantize_money(Decimal(loan.opening_amortized or ZERO))
    payments_amortized = ZERO
    total_interest = ZERO
    linked_payment_tx_ids: set[int] = set()

    for p in loan.payments:
        payments_amortized += Decimal(p.amortization)
        total_interest += Decimal(p.interest)
        if p.transaction_id is not None:
            linked_payment_tx_ids.add(p.transaction_id)

    linked_tx_amortized = ZERO
    if session is not None and loan.linked_category_id is not None:
        txs = session.scalars(
            select(Transaction).where(Transaction.category_id == loan.linked_category_id)
        ).all()
        for tx in txs:
            if tx.id not in linked_payment_tx_ids:
                linked_tx_amortized += Decimal(tx.amount)

    payments_amortized = quantize_money(payments_amortized)
    linked_tx_amortized = quantize_money(linked_tx_amortized)
    total_amortized = quantize_money(opening_amortized + payments_amortized + linked_tx_amortized)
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
        opening_amortized=opening_amortized,
        payments_amortized=payments_amortized,
        linked_tx_amortized=linked_tx_amortized,
        total_amortized=total_amortized,
        total_interest=total_interest,
        remaining_debt=remaining,
        paid_percentage=pct,
        payment_count=len(loan.payments),
    )


def list_loan_summaries(session: Session, *, include_inactive: bool = False) -> list[LoanSummary]:
    stmt = (
        select(Loan)
        .options(joinedload(Loan.payments), joinedload(Loan.linked_category))
        .order_by(Loan.is_active.desc(), Loan.name)
    )
    if not include_inactive:
        stmt = stmt.where(Loan.is_active.is_(True))
    loans = session.scalars(stmt).unique().all()
    return [get_loan_summary(loan, session=session) for loan in loans]


def _get_or_create_loan_category(
    session: Session,
    name: str,
    *,
    cat_type: str = "expense",
    default_amount: Optional[Decimal] = None,
) -> Category:
    existing = session.scalar(select(Category).where(Category.name == name))
    if existing is not None:
        return existing
    cat = Category(
        name=name,
        type=cat_type,
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
        default_amount=quantize_money(default_amount) if default_amount is not None else None,
        is_active=True,
    )
    session.add(cat)
    session.flush()
    return cat


def create_loan(
    session: Session,
    *,
    name: str,
    lender: str,
    initial_amount: Decimal,
    interest_rate: Decimal,
    start_date: str,
    monthly_amortization: Optional[Decimal] = None,
    opening_amortized: Decimal = ZERO,
    linked_category_id: Optional[int] = None,
    auto_create_category: bool = False,
) -> Loan:
    if initial_amount <= ZERO:
        raise ValueError("Ursprungsbelopp måste vara större än 0.")
    if interest_rate < ZERO:
        raise ValueError("Ränta får inte vara negativ.")
    if opening_amortized < ZERO:
        raise ValueError("Redan amorterat belopp får inte vara negativt.")
    if monthly_amortization is not None and monthly_amortization < ZERO:
        raise ValueError("Månadsamortering får inte vara negativ.")

    cleaned_name = name.strip()
    cat_id = linked_category_id
    if cat_id is None and auto_create_category:
        cat = _get_or_create_loan_category(
            session,
            f"Amortering – {cleaned_name}",
            cat_type="amortization",
            default_amount=monthly_amortization,
        )
        cat_id = cat.id
    elif cat_id is not None and monthly_amortization is not None:
        existing_cat = session.get(Category, cat_id)
        if existing_cat is not None and existing_cat.default_amount is None:
            existing_cat.default_amount = quantize_money(monthly_amortization)

    loan = Loan(
        name=cleaned_name,
        lender=lender.strip(),
        initial_amount=quantize_money(initial_amount),
        interest_rate=interest_rate,
        monthly_amortization=(
            quantize_money(monthly_amortization) if monthly_amortization is not None else None
        ),
        opening_amortized=quantize_money(opening_amortized),
        linked_category_id=cat_id,
        start_date=start_date.strip(),
        is_active=True,
    )
    session.add(loan)
    session.commit()
    session.refresh(loan)
    return loan


def update_loan(
    session: Session,
    *,
    loan_id: int,
    name: str,
    lender: str,
    initial_amount: Decimal,
    interest_rate: Decimal,
    start_date: str,
    monthly_amortization: Optional[Decimal] = None,
    opening_amortized: Optional[Decimal] = None,
    linked_category_id: Optional[int] = None,
) -> Loan:
    loan = session.get(Loan, loan_id)
    if loan is None:
        raise ValueError(f"Lån #{loan_id} hittades inte.")
    if initial_amount <= ZERO:
        raise ValueError("Ursprungsbelopp måste vara större än 0.")
    if interest_rate < ZERO:
        raise ValueError("Ränta får inte vara negativ.")
    if opening_amortized is not None and opening_amortized < ZERO:
        raise ValueError("Redan amorterat belopp får inte vara negativt.")
    if monthly_amortization is not None and monthly_amortization < ZERO:
        raise ValueError("Månadsamortering får inte vara negativ.")

    old_name = loan.name
    loan.name = name.strip()
    loan.lender = lender.strip()
    loan.initial_amount = quantize_money(initial_amount)
    loan.interest_rate = interest_rate
    loan.monthly_amortization = (
        quantize_money(monthly_amortization) if monthly_amortization is not None else None
    )
    if opening_amortized is not None:
        loan.opening_amortized = quantize_money(opening_amortized)
    loan.linked_category_id = linked_category_id
    loan.start_date = start_date.strip()

    if loan.linked_category_id is not None:
        linked_cat = session.get(Category, loan.linked_category_id)
        if linked_cat is not None:
            other_active_loan = session.scalar(
                select(Loan.id).where(
                    Loan.id != loan.id,
                    Loan.is_active.is_(True),
                    Loan.linked_category_id == loan.linked_category_id,
                )
            )
            if other_active_loan is None:
                linked_cat.default_amount = loan.monthly_amortization
                if old_name != loan.name and linked_cat.name in (
                    f"Amortering – {old_name}",
                    old_name,
                ):
                    new_cat_name = (
                        f"Amortering – {loan.name}"
                        if linked_cat.name == f"Amortering – {old_name}"
                        else loan.name
                    )
                    conflict = session.scalar(
                        select(Category.id).where(
                            Category.name == new_cat_name,
                            Category.id != linked_cat.id,
                        )
                    )
                    if conflict is None:
                        linked_cat.name = new_cat_name

    session.commit()
    session.refresh(loan)
    return loan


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
            if loan.linked_category_id is not None:
                amort_cat_id = loan.linked_category_id
            else:
                amort_cat = _get_or_create_loan_category(
                    session, "Amortering", cat_type="amortization"
                )
                amort_cat_id = amort_cat.id
            amort_tx = Transaction(
                date=date,
                amount=amort,
                category_id=amort_cat_id,
                account=account,
                split_type=split_type,
                note=f"Amortering: {label_note}",
                is_generated=False,
            )
            session.add(amort_tx)
            session.flush()
            linked_tx_id = amort_tx.id

        if intr > ZERO:
            intr_cat = _get_or_create_loan_category(session, "Ränta", cat_type="expense")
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


def update_loan_payment(
    session: Session,
    *,
    payment_id: int,
    date: str,
    amortization: Decimal,
    interest: Decimal,
    account: str,
    note: Optional[str] = None,
) -> LoanPayment:
    payment = session.get(LoanPayment, payment_id)
    if payment is None:
        raise ValueError(f"Betalning #{payment_id} hittades inte.")
    amort = quantize_money(Decimal(amortization))
    intr = quantize_money(Decimal(interest))
    if amort < ZERO or intr < ZERO:
        raise ValueError("Amortering och ränta får inte vara negativa.")
    if amort == ZERO and intr == ZERO:
        raise ValueError("Ange minst ett belopp för amortering eller ränta.")

    payment.date = date.strip()
    payment.amortization = amort
    payment.interest = intr
    payment.account = account
    payment.note = note.strip() if note else None
    session.commit()
    session.refresh(payment)
    return payment
