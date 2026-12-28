from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class DecimalNumeric(TypeDecorator):
    """Stores Decimal values in SQLite NUMERIC columns without float drift or warnings."""

    impl = Numeric
    cache_ok = True

    def __init__(self, precision: int = 12, scale: int = 2) -> None:
        super().__init__(precision=precision, scale=scale, asdecimal=False)
        self._scale = scale
        self._quant = Decimal(10) ** -scale

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
        return float(dec.quantize(self._quant, rounding=ROUND_HALF_UP))

    def process_result_value(self, value, dialect):
        if value is None or value == "":
            return None
        return Decimal(str(value)).quantize(self._quant, rounding=ROUND_HALF_UP)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Base(DeclarativeBase):
    pass


class BudgetPeriod(Base):
    """Manuellt styrd budgetperiod (t.ex. lön-till-lön) kopplad till ett budgetår och en budgetmånad."""

    __tablename__ = "budget_periods"
    __table_args__ = (
        UniqueConstraint("year", "month", name="uq_budget_periods_year_month"),
        CheckConstraint("month >= 1 AND month <= 12", name="ck_budget_periods_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD
    end_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD
    is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    closed_at: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)


class CategoryGroup(Base):
    """Hanterad utgifts-/inkomstgrupp (t.ex. Bil, Mat, Husdjur, Övrigt)."""

    __tablename__ = "category_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint(
            "type IN ('income', 'expense', 'allocation', 'amortization')",
            name="ck_categories_type",
        ),
        CheckConstraint("cadence IN ('fixed', 'variable')", name="ck_categories_cadence"),
        CheckConstraint(
            "default_account IN ('shared', 'user_a', 'user_b')",
            name="ck_categories_default_account",
        ),
        CheckConstraint(
            "default_split IN ('50/50', 'pocket_50/50', '100_a', '100_b', 'reimbursable')",
            name="ck_categories_default_split",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    cadence: Mapped[str] = mapped_column(String(16), nullable=False)
    group_name: Mapped[str] = mapped_column(String(80), nullable=False, default="Övrigt")
    default_account: Mapped[str] = mapped_column(String(16), nullable=False, default="shared")
    default_split: Mapped[str] = mapped_column(String(16), nullable=False, default="50/50")
    default_amount: Mapped[Optional[Decimal]] = mapped_column(
        DecimalNumeric(12, 2), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)

    transactions: Mapped[list["Transaction"]] = relationship(
        back_populates="category",
    )


class DescriptionCategoryRule(Base):
    """Kopplar en beskrivning (t.ex. 'Bensin') till senast valda kategori för snabbutlägg."""

    __tablename__ = "description_category_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    description: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    category_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="CASCADE"), nullable=False
    )
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)

    category: Mapped["Category"] = relationship()


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_transactions_amount"),
        CheckConstraint(
            "account IN ('shared', 'user_a', 'user_b')",
            name="ck_transactions_account",
        ),
        CheckConstraint(
            "split_type IN ('50/50', 'pocket_50/50', '100_a', '100_b', 'reimbursable')",
            name="ck_transactions_split_type",
        ),
        Index("idx_transactions_date", "date"),
        Index("idx_transactions_category", "category_id"),
        Index("idx_transactions_budget_period", "budget_year", "budget_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    amount: Mapped[Decimal] = mapped_column(DecimalNumeric(12, 2), nullable=False)
    category_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("categories.id"), nullable=False
    )
    account: Mapped[str] = mapped_column(String(16), nullable=False)
    split_type: Mapped[str] = mapped_column(String(16), nullable=False)
    payment_method: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    is_reimbursed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    budget_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    budget_month: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)

    category: Mapped["Category"] = relationship(back_populates="transactions")


class BudgetEnvelope(Base):
    """Utjämnings-/buffertkuvert (t.ex. Driftskostnadskonto) kopplat till en utgiftsgrupp."""

    __tablename__ = "budget_envelopes"
    __table_args__ = (
        CheckConstraint("monthly_budget >= 0", name="ck_budget_envelopes_monthly_budget"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    group_name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    monthly_budget: Mapped[Decimal] = mapped_column(
        DecimalNumeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    opening_balance: Mapped[Decimal] = mapped_column(
        DecimalNumeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    opening_date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    direct_debit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)


class SavingsAccount(Base):
    """Sparkonto / sparmål (t.ex. Buffert, Barnsparande) som fylls på via avsättningar."""

    __tablename__ = "savings_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    starting_balance: Mapped[Decimal] = mapped_column(
        DecimalNumeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    starting_date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    target_amount: Mapped[Optional[Decimal]] = mapped_column(
        DecimalNumeric(12, 2), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)

    category: Mapped[Optional["Category"]] = relationship()


class Settlement(Base):
    __tablename__ = "settlements"
    __table_args__ = (
        CheckConstraint(
            "from_user IN ('user_a', 'user_b', 'shared')",
            name="ck_settlements_from_user",
        ),
        CheckConstraint(
            "to_user IN ('user_a', 'user_b', 'shared')",
            name="ck_settlements_to_user",
        ),
        CheckConstraint("amount > 0", name="ck_settlements_amount"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    from_user: Mapped[str] = mapped_column(String(16), nullable=False)
    to_user: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(DecimalNumeric(12, 2), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    budget_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    budget_month: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)


class Loan(Base):
    __tablename__ = "loans"
    __table_args__ = (
        CheckConstraint("initial_amount > 0", name="ck_loans_initial_amount"),
        CheckConstraint("interest_rate >= 0", name="ck_loans_interest_rate"),
        CheckConstraint("opening_amortized >= 0", name="ck_loans_opening_amortized"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    lender: Mapped[str] = mapped_column(String(120), nullable=False)
    initial_amount: Mapped[Decimal] = mapped_column(DecimalNumeric(12, 2), nullable=False)
    interest_rate: Mapped[Decimal] = mapped_column(
        DecimalNumeric(5, 3), nullable=False, default=Decimal("0.000")
    )
    monthly_amortization: Mapped[Optional[Decimal]] = mapped_column(
        DecimalNumeric(12, 2), nullable=True
    )
    opening_amortized: Mapped[Decimal] = mapped_column(
        DecimalNumeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    linked_category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    linked_category: Mapped[Optional["Category"]] = relationship()
    payments: Mapped[list["LoanPayment"]] = relationship(
        back_populates="loan",
        cascade="all, delete-orphan",
        order_by="LoanPayment.date.desc(), LoanPayment.id.desc()",
    )


class LoanPayment(Base):
    __tablename__ = "loan_payments"
    __table_args__ = (
        CheckConstraint("amortization >= 0", name="ck_loan_payments_amortization"),
        CheckConstraint("interest >= 0", name="ck_loan_payments_interest"),
        CheckConstraint(
            "account IN ('shared', 'user_a', 'user_b')",
            name="ck_loan_payments_account",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    loan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("loans.id", ondelete="CASCADE"), nullable=False
    )
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    amortization: Mapped[Decimal] = mapped_column(
        DecimalNumeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    interest: Mapped[Decimal] = mapped_column(
        DecimalNumeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    account: Mapped[str] = mapped_column(String(16), nullable=False, default="shared")
    transaction_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    loan: Mapped["Loan"] = relationship(back_populates="payments")
    transaction: Mapped[Optional["Transaction"]] = relationship()
