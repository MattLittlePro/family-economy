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
        if value is None:
            return None
        return Decimal(str(value)).quantize(self._quant, rounding=ROUND_HALF_UP)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Base(DeclarativeBase):
    pass


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("type IN ('income', 'expense')", name="ck_categories_type"),
        CheckConstraint("cadence IN ('fixed', 'variable')", name="ck_categories_cadence"),
        CheckConstraint(
            "default_account IN ('shared', 'user_a', 'user_b')",
            name="ck_categories_default_account",
        ),
        CheckConstraint(
            "default_split IN ('50/50', '100_a', '100_b')",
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


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_transactions_amount"),
        CheckConstraint(
            "account IN ('shared', 'user_a', 'user_b')",
            name="ck_transactions_account",
        ),
        CheckConstraint(
            "split_type IN ('50/50', '100_a', '100_b')",
            name="ck_transactions_split_type",
        ),
        Index("idx_transactions_date", "date"),
        Index("idx_transactions_category", "category_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    amount: Mapped[Decimal] = mapped_column(DecimalNumeric(12, 2), nullable=False)
    category_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("categories.id"), nullable=False
    )
    account: Mapped[str] = mapped_column(String(16), nullable=False)
    split_type: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)

    category: Mapped["Category"] = relationship(back_populates="transactions")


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
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, default=utc_now_iso)


class FormulaField(Base):
    __tablename__ = "formula_fields"
    __table_args__ = (
        CheckConstraint("divisor != 0", name="ck_formula_fields_divisor"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    divisor: Mapped[Decimal] = mapped_column(
        DecimalNumeric(10, 4), nullable=False, default=Decimal("1.0000")
    )
    show_on_month: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    terms: Mapped[list["FormulaTerm"]] = relationship(
        back_populates="formula_field",
        foreign_keys="FormulaTerm.formula_field_id",
        cascade="all, delete-orphan",
        order_by="FormulaTerm.sort_order, FormulaTerm.id",
    )


class FormulaTerm(Base):
    __tablename__ = "formula_terms"
    __table_args__ = (
        CheckConstraint("operator IN ('+', '-')", name="ck_formula_terms_operator"),
        CheckConstraint(
            "source_type IN ('category', 'group', 'filter', 'formula', 'constant')",
            name="ck_formula_terms_source_type",
        ),
        CheckConstraint(
            "filter_type IS NULL OR filter_type IN ('income', 'expense')",
            name="ck_formula_terms_filter_type",
        ),
        CheckConstraint(
            "filter_cadence IS NULL OR filter_cadence IN ('fixed', 'variable')",
            name="ck_formula_terms_filter_cadence",
        ),
        CheckConstraint(
            "filter_account IS NULL OR filter_account IN ('shared', 'user_a', 'user_b')",
            name="ck_formula_terms_filter_account",
        ),
        CheckConstraint(
            "filter_split IS NULL OR filter_split IN ('50/50', '100_a', '100_b')",
            name="ck_formula_terms_filter_split",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    formula_field_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("formula_fields.id", ondelete="CASCADE"), nullable=False
    )
    operator: Mapped[str] = mapped_column(String(1), nullable=False, default="+")
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)

    target_category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id"), nullable=True
    )
    target_group_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    target_formula_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("formula_fields.id"), nullable=True
    )
    constant_value: Mapped[Optional[Decimal]] = mapped_column(
        DecimalNumeric(12, 2), nullable=True
    )

    filter_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    filter_cadence: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    filter_account: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    filter_split: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    formula_field: Mapped["FormulaField"] = relationship(
        back_populates="terms",
        foreign_keys=[formula_field_id],
    )
    target_category: Mapped[Optional["Category"]] = relationship(
        foreign_keys=[target_category_id],
    )
    target_formula: Mapped[Optional["FormulaField"]] = relationship(
        foreign_keys=[target_formula_id],
    )


class Loan(Base):
    __tablename__ = "loans"
    __table_args__ = (
        CheckConstraint("initial_amount > 0", name="ck_loans_initial_amount"),
        CheckConstraint("interest_rate >= 0", name="ck_loans_interest_rate"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    lender: Mapped[str] = mapped_column(String(120), nullable=False)
    initial_amount: Mapped[Decimal] = mapped_column(DecimalNumeric(12, 2), nullable=False)
    interest_rate: Mapped[Decimal] = mapped_column(
        DecimalNumeric(5, 3), nullable=False, default=Decimal("0.000")
    )
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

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
