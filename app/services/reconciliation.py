from __future__ import annotations

import calendar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import BudgetEnvelope, Category, Settlement, Transaction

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


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta
    return divmod(idx, 12)[0], divmod(idx, 12)[1] + 1


@dataclass(frozen=True)
class EnvelopeMonthSummary:
    envelope: BudgetEnvelope
    budgeted_amount: Decimal
    actual_expenses: Decimal
    # Positivt = för över från Gemensamt -> Kuvertkonto
    # Negativt = för tillbaka från Kuvertkonto -> Gemensamt
    transfer_amount: Decimal
    current_balance: Decimal
    rolling_avg_monthly: Decimal
    rolling_months_count: int


@dataclass(frozen=True)
class AllocationItem:
    category_name: str
    group_name: str
    amount: Decimal


@dataclass(frozen=True)
class MonthlyReconciliation:
    year: int
    month: int
    start_date: str
    end_date: str

    total_income: Decimal
    fixed_income: Decimal
    variable_income: Decimal

    # Verkliga konsumtionsutgifter ("pengar i sjön", inkl. ränta – exkl. amortering, avsättningar, fickpengs-splittar och jobbutlägg)
    total_expenses: Decimal
    fixed_expenses: Decimal
    variable_expenses: Decimal

    # Avbetalningar / amortering (type == 'amortization')
    amortizations_total: Decimal
    amortizations_from_shared: Decimal

    # Avsättningar / sparande (type == 'allocation')
    allocations_total: Decimal
    allocations_from_shared: Decimal
    allocation_items: list[AllocationItem]

    # Utjämningskuvert (t.ex. Driftskostnadskonto)
    envelopes: list[EnvelopeMonthSummary]
    envelopes_budget_total: Decimal
    envelopes_actual_total: Decimal
    envelopes_transfer_total: Decimal

    # Budgeterade hushållsutgifter som belastar månadens fickpengar
    # (= övriga 50/50-utgifter + kuvertens månadsbudget, aldrig dubbelräknat)
    budgeted_shared_expenses: Decimal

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

    disposable_shared: Decimal
    allowance_per_person: Decimal

    transfer_to_a: Decimal
    transfer_to_b: Decimal

    # Belopp som stannar på gemensamma kontot för månadens faktiska räkningar (inkl. amortering från shared)
    shared_account_bills: Decimal
    # Kontrollsumma: ska vara exakt 0.00 kr (utan manuell allowance_override)
    reconciliation_check: Decimal

    settled_shared_to_a: Decimal
    settled_shared_to_b: Decimal
    settled_a_to_b: Decimal
    settled_b_to_a: Decimal

    remaining_transfer_to_a: Decimal
    remaining_transfer_to_b: Decimal

    # Löpande privat skuld mellan A och B (enbart fickpengs-splittar + direkta utlägg åt varandra,
    # ackumulerat t.o.m. denna månad minus A<->B-regleringar).
    # Positivt = B skyldig A (B -> A). Negativt = A skyldig B (A -> B).
    pocket_ab_balance: Decimal
    pocket_month_a: Decimal
    pocket_month_b: Decimal

    # Öppna utlägg som ersätts av tredje part (t.ex. arbetsgivare)
    open_reimbursables: list[Transaction]
    open_reimbursables_total: Decimal


def _calculate_envelope_summary(
    session: Session,
    envelope: BudgetEnvelope,
    year: int,
    month: int,
    end_date: str,
    month_actual_expenses: Decimal,
) -> EnvelopeMonthSummary:
    budgeted = quantize_money(Decimal(envelope.monthly_budget))
    actual = quantize_money(month_actual_expenses)

    if envelope.direct_debit:
        transfer = budgeted
    else:
        transfer = quantize_money(budgeted - actual)

    try:
        open_y = int(envelope.opening_date[:4])
        open_m = int(envelope.opening_date[5:7])
    except (ValueError, IndexError):
        open_y, open_m = year, month

    months_elapsed = (year - open_y) * 12 + (month - open_m) + 1
    opening_bal = quantize_money(Decimal(envelope.opening_balance))

    if months_elapsed > 0:
        open_start = f"{open_y:04d}-{open_m:02d}-01"
        hist_txs = session.scalars(
            select(Transaction)
            .join(Transaction.category)
            .where(
                Category.type == "expense",
                Category.group_name == envelope.group_name,
                Transaction.split_type == "50/50",
                Transaction.date >= open_start,
                Transaction.date <= end_date,
            )
        ).all()
        hist_actual = sum((Decimal(t.amount) for t in hist_txs), ZERO)
        current_balance = quantize_money(
            opening_bal + budgeted * Decimal(months_elapsed) - hist_actual
        )
    else:
        current_balance = opening_bal

    roll_months = min(12, max(1, months_elapsed)) if months_elapsed > 0 else 1
    r_start_y, r_start_m = _shift_month(year, month, -(roll_months - 1))
    roll_start = f"{r_start_y:04d}-{r_start_m:02d}-01"
    roll_txs = session.scalars(
        select(Transaction)
        .join(Transaction.category)
        .where(
            Category.type == "expense",
            Category.group_name == envelope.group_name,
            Transaction.split_type == "50/50",
            Transaction.date >= roll_start,
            Transaction.date <= end_date,
        )
    ).all()
    roll_total = sum((Decimal(t.amount) for t in roll_txs), ZERO)
    rolling_avg = quantize_money(roll_total / Decimal(roll_months))

    return EnvelopeMonthSummary(
        envelope=envelope,
        budgeted_amount=budgeted,
        actual_expenses=actual,
        transfer_amount=transfer,
        current_balance=current_balance,
        rolling_avg_monthly=rolling_avg,
        rolling_months_count=roll_months,
    )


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
        select(Settlement).where(Settlement.date >= start_date, Settlement.date <= end_date)
    ).all()

    active_envelopes = list(
        session.scalars(
            select(BudgetEnvelope)
            .where(BudgetEnvelope.is_active.is_(True))
            .order_by(BudgetEnvelope.name)
        ).all()
    )
    envelope_by_group = {env.group_name: env for env in active_envelopes}
    envelope_actual_by_group: dict[str, Decimal] = {env.group_name: ZERO for env in active_envelopes}

    fixed_income = ZERO
    variable_income = ZERO
    fixed_expenses = ZERO
    variable_expenses = ZERO

    shared_income_total = ZERO
    shared_expenses_total = ZERO
    shared_expenses_from_shared = ZERO
    shared_expenses_from_shared_non_dd = ZERO
    non_envelope_shared_expenses = ZERO

    amortizations_total = ZERO
    amortizations_from_shared = ZERO

    allocations_total = ZERO
    allocations_from_shared = ZERO
    allocation_by_cat: dict[tuple[str, str], Decimal] = {}

    outlay_a = ZERO
    outlay_b = ZERO

    personal_a_total = ZERO
    personal_b_total = ZERO
    personal_a_from_shared = ZERO
    personal_b_from_shared = ZERO

    pocket_month_a = ZERO
    pocket_month_b = ZERO

    for tx in txs:
        amt = quantize_money(Decimal(tx.amount))
        cat = tx.category

        if tx.split_type == "reimbursable":
            continue

        if tx.split_type == "pocket_50/50":
            if tx.account == "user_a":
                pocket_month_a += amt
            elif tx.account == "user_b":
                pocket_month_b += amt
            continue

        if cat.type == "income":
            if cat.cadence == "fixed":
                fixed_income += amt
            else:
                variable_income += amt
            if tx.split_type == "50/50":
                shared_income_total += amt
        elif cat.type == "allocation":
            if tx.split_type == "50/50":
                allocations_total += amt
                key = (cat.name, cat.group_name)
                allocation_by_cat[key] = allocation_by_cat.get(key, ZERO) + amt
                if tx.account == "shared":
                    allocations_from_shared += amt
                elif tx.account == "user_a":
                    outlay_a += amt
                elif tx.account == "user_b":
                    outlay_b += amt
        elif cat.type == "amortization":
            if tx.split_type == "50/50":
                amortizations_total += amt
                if tx.account == "shared":
                    amortizations_from_shared += amt
                elif tx.account == "user_a":
                    outlay_a += amt
                elif tx.account == "user_b":
                    outlay_b += amt
        else:
            if cat.cadence == "fixed":
                fixed_expenses += amt
            else:
                variable_expenses += amt

            if tx.split_type == "50/50":
                shared_expenses_total += amt
                env = envelope_by_group.get(cat.group_name)
                if env is not None:
                    envelope_actual_by_group[cat.group_name] += amt
                    if tx.account == "shared":
                        shared_expenses_from_shared += amt
                        if not env.direct_debit:
                            shared_expenses_from_shared_non_dd += amt
                    elif tx.account == "user_a":
                        outlay_a += amt
                    elif tx.account == "user_b":
                        outlay_b += amt
                else:
                    non_envelope_shared_expenses += amt
                    if tx.account == "shared":
                        shared_expenses_from_shared += amt
                        shared_expenses_from_shared_non_dd += amt
                    elif tx.account == "user_a":
                        outlay_a += amt
                    elif tx.account == "user_b":
                        outlay_b += amt
            elif tx.split_type == "100_a":
                personal_a_total += amt
                if tx.account == "shared":
                    personal_a_from_shared += amt
            elif tx.split_type == "100_b":
                personal_b_total += amt
                if tx.account == "shared":
                    personal_b_from_shared += amt

    envelope_summaries: list[EnvelopeMonthSummary] = [
        _calculate_envelope_summary(
            session,
            env,
            year,
            month,
            end_date,
            envelope_actual_by_group[env.group_name],
        )
        for env in active_envelopes
    ]
    envelopes_budget_total = quantize_money(
        sum((e.budgeted_amount for e in envelope_summaries), ZERO)
    )
    envelopes_actual_total = quantize_money(
        sum((e.actual_expenses for e in envelope_summaries), ZERO)
    )
    envelopes_transfer_total = quantize_money(
        sum((e.transfer_amount for e in envelope_summaries), ZERO)
    )

    total_income = quantize_money(fixed_income + variable_income)
    total_expenses = quantize_money(fixed_expenses + variable_expenses)
    amortizations_total = quantize_money(amortizations_total)
    amortizations_from_shared = quantize_money(amortizations_from_shared)
    allocations_total = quantize_money(allocations_total)
    allocations_from_shared = quantize_money(allocations_from_shared)
    allocation_items = [
        AllocationItem(category_name=name, group_name=grp, amount=quantize_money(amt))
        for (name, grp), amt in sorted(
            allocation_by_cat.items(), key=lambda item: (item[0][1], item[0][0])
        )
    ]

    budgeted_shared_expenses = quantize_money(
        non_envelope_shared_expenses + envelopes_budget_total
    )
    net_cashflow = quantize_money(
        total_income - total_expenses - allocations_total - amortizations_total
    )

    disposable_shared = quantize_money(
        shared_income_total - budgeted_shared_expenses - allocations_total - amortizations_total
    )
    if allowance_override is not None:
        allowance_per_person = quantize_money(Decimal(allowance_override))
    else:
        allowance_per_person = quantize_money(disposable_shared / TWO)

    transfer_to_a = quantize_money(allowance_per_person + outlay_a - personal_a_from_shared)
    transfer_to_b = quantize_money(allowance_per_person + outlay_b - personal_b_from_shared)

    shared_account_bills = quantize_money(
        shared_expenses_from_shared_non_dd
        + amortizations_from_shared
        + personal_a_from_shared
        + personal_b_from_shared
    )
    reconciliation_check = quantize_money(
        shared_income_total
        - shared_account_bills
        - allocations_from_shared
        - envelopes_transfer_total
        - transfer_to_a
        - transfer_to_b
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

    pocket_txs = session.scalars(
        select(Transaction).where(
            Transaction.date <= end_date,
            Transaction.split_type.in_(("pocket_50/50", "100_a", "100_b")),
            Transaction.account.in_(("user_a", "user_b")),
        )
    ).all()
    cum_pocket_a = ZERO
    cum_pocket_b = ZERO
    cum_a_for_b = ZERO
    cum_b_for_a = ZERO
    for ptx in pocket_txs:
        pamt = quantize_money(Decimal(ptx.amount))
        if ptx.split_type == "pocket_50/50":
            if ptx.account == "user_a":
                cum_pocket_a += pamt
            elif ptx.account == "user_b":
                cum_pocket_b += pamt
        elif ptx.split_type == "100_b" and ptx.account == "user_a":
            cum_a_for_b += pamt
        elif ptx.split_type == "100_a" and ptx.account == "user_b":
            cum_b_for_a += pamt

    ab_settlements = session.scalars(
        select(Settlement).where(
            Settlement.date <= end_date,
            Settlement.from_user.in_(("user_a", "user_b")),
            Settlement.to_user.in_(("user_a", "user_b")),
        )
    ).all()
    cum_settled_a_to_b = ZERO
    cum_settled_b_to_a = ZERO
    for s in ab_settlements:
        samt = quantize_money(Decimal(s.amount))
        if s.from_user == "user_a" and s.to_user == "user_b":
            cum_settled_a_to_b += samt
        elif s.from_user == "user_b" and s.to_user == "user_a":
            cum_settled_b_to_a += samt

    pocket_ab_balance = quantize_money(
        (cum_pocket_a - cum_pocket_b) / TWO
        + cum_a_for_b
        - cum_b_for_a
        - cum_settled_b_to_a
        + cum_settled_a_to_b
    )

    open_reimbursables = list(
        session.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(
                Transaction.split_type == "reimbursable",
                Transaction.is_reimbursed.is_(False),
            )
            .order_by(Transaction.date.desc(), Transaction.id.desc())
        ).all()
    )
    open_reimbursables_total = quantize_money(
        sum((Decimal(t.amount) for t in open_reimbursables), ZERO)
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
        amortizations_total=amortizations_total,
        amortizations_from_shared=amortizations_from_shared,
        allocations_total=allocations_total,
        allocations_from_shared=allocations_from_shared,
        allocation_items=allocation_items,
        envelopes=envelope_summaries,
        envelopes_budget_total=envelopes_budget_total,
        envelopes_actual_total=envelopes_actual_total,
        envelopes_transfer_total=envelopes_transfer_total,
        budgeted_shared_expenses=budgeted_shared_expenses,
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
        disposable_shared=disposable_shared,
        allowance_per_person=allowance_per_person,
        transfer_to_a=transfer_to_a,
        transfer_to_b=transfer_to_b,
        shared_account_bills=shared_account_bills,
        reconciliation_check=reconciliation_check,
        settled_shared_to_a=quantize_money(settled_shared_to_a),
        settled_shared_to_b=quantize_money(settled_shared_to_b),
        settled_a_to_b=quantize_money(settled_a_to_b),
        settled_b_to_a=quantize_money(settled_b_to_a),
        remaining_transfer_to_a=remaining_transfer_to_a,
        remaining_transfer_to_b=remaining_transfer_to_b,
        pocket_ab_balance=pocket_ab_balance,
        pocket_month_a=quantize_money(pocket_month_a),
        pocket_month_b=quantize_money(pocket_month_b),
        open_reimbursables=open_reimbursables,
        open_reimbursables_total=open_reimbursables_total,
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
