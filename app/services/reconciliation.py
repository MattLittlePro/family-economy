from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import BudgetEnvelope, Category, Loan, SavingsAccount, Settlement, Transaction
from app.services.periods import (
    month_date_range,
    settlement_in_period_clause,
    settlement_up_to_period_clause,
    shift_month as _shift_month,
    tx_between_periods_clause,
    tx_in_period_clause,
    tx_up_to_period_clause,
)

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
    settled_outlay_a: Decimal
    settled_outlay_b: Decimal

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

    # Ej kvittade 50/50-utlägg i vald budgetperiod som ska betalas tillbaka från gemensamma kontot
    unsettled_shared_outlay_a: Decimal
    unsettled_shared_outlay_a_count: int
    unsettled_shared_outlays_a: list[Transaction]
    unsettled_shared_outlay_b: Decimal
    unsettled_shared_outlay_b_count: int
    unsettled_shared_outlays_b: list[Transaction]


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
        hist_txs = session.scalars(
            select(Transaction)
            .join(Transaction.category)
            .where(
                Category.type == "expense",
                Category.group_name == envelope.group_name,
                Transaction.split_type == "50/50",
                tx_between_periods_clause(open_y, open_m, year, month),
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
    roll_txs = session.scalars(
        select(Transaction)
        .join(Transaction.category)
        .where(
            Category.type == "expense",
            Category.group_name == envelope.group_name,
            Transaction.split_type == "50/50",
            tx_between_periods_clause(r_start_y, r_start_m, year, month),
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
        .where(tx_in_period_clause(year, month))
    ).all()

    settlements = session.scalars(
        select(Settlement).where(settlement_in_period_clause(year, month))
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
    settled_outlay_a = ZERO
    settled_outlay_b = ZERO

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
            if not tx.is_reimbursed:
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
                    if tx.is_reimbursed:
                        settled_outlay_a += amt
                        allocations_from_shared += amt
                    else:
                        outlay_a += amt
                elif tx.account == "user_b":
                    if tx.is_reimbursed:
                        settled_outlay_b += amt
                        allocations_from_shared += amt
                    else:
                        outlay_b += amt
        elif cat.type == "amortization":
            if tx.split_type == "50/50":
                amortizations_total += amt
                if tx.account == "shared":
                    amortizations_from_shared += amt
                elif tx.account == "user_a":
                    if tx.is_reimbursed:
                        settled_outlay_a += amt
                        amortizations_from_shared += amt
                    else:
                        outlay_a += amt
                elif tx.account == "user_b":
                    if tx.is_reimbursed:
                        settled_outlay_b += amt
                        amortizations_from_shared += amt
                    else:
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
                    if tx.account == "shared" or tx.is_reimbursed:
                        shared_expenses_from_shared += amt
                        if not env.direct_debit:
                            shared_expenses_from_shared_non_dd += amt
                        if tx.account == "user_a":
                            settled_outlay_a += amt
                        elif tx.account == "user_b":
                            settled_outlay_b += amt
                    elif tx.account == "user_a":
                        outlay_a += amt
                    elif tx.account == "user_b":
                        outlay_b += amt
                else:
                    non_envelope_shared_expenses += amt
                    if tx.account == "shared" or tx.is_reimbursed:
                        shared_expenses_from_shared += amt
                        shared_expenses_from_shared_non_dd += amt
                        if tx.account == "user_a":
                            settled_outlay_a += amt
                        elif tx.account == "user_b":
                            settled_outlay_b += amt
                    elif tx.account == "user_a":
                        outlay_a += amt
                    elif tx.account == "user_b":
                        outlay_b += amt
            elif tx.split_type == "100_a":
                personal_a_total += amt
                if tx.account == "shared" and not tx.is_reimbursed:
                    personal_a_from_shared += amt
            elif tx.split_type == "100_b":
                personal_b_total += amt
                if tx.account == "shared" and not tx.is_reimbursed:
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
            tx_up_to_period_clause(year, month),
            Transaction.split_type.in_(("pocket_50/50", "100_a", "100_b")),
            Transaction.account.in_(("user_a", "user_b")),
            Transaction.is_reimbursed.is_(False),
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
            settlement_up_to_period_clause(year, month),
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

    unsettled_shared_outlays = list(
        session.scalars(_unsettled_shared_outlays_stmt(year, month)).all()
    )
    unsettled_shared_outlay_a = ZERO
    unsettled_shared_outlays_a: list[Transaction] = []
    unsettled_shared_outlay_b = ZERO
    unsettled_shared_outlays_b: list[Transaction] = []
    for otx in unsettled_shared_outlays:
        oamt = quantize_money(Decimal(otx.amount))
        if otx.account == "user_a":
            unsettled_shared_outlay_a += oamt
            unsettled_shared_outlays_a.append(otx)
        elif otx.account == "user_b":
            unsettled_shared_outlay_b += oamt
            unsettled_shared_outlays_b.append(otx)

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
        settled_outlay_a=quantize_money(settled_outlay_a),
        settled_outlay_b=quantize_money(settled_outlay_b),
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
        unsettled_shared_outlay_a=quantize_money(unsettled_shared_outlay_a),
        unsettled_shared_outlay_a_count=len(unsettled_shared_outlays_a),
        unsettled_shared_outlays_a=unsettled_shared_outlays_a,
        unsettled_shared_outlay_b=quantize_money(unsettled_shared_outlay_b),
        unsettled_shared_outlay_b_count=len(unsettled_shared_outlays_b),
        unsettled_shared_outlays_b=unsettled_shared_outlays_b,
    )


def _unsettled_shared_outlays_stmt(
    year: int,
    month: int,
    account: Optional[str] = None,
):
    """Query för ännu ej kvittade 50/50-utlägg i en budgetperiod som ska ersättas av gemensamma kontot."""
    stmt = (
        select(Transaction)
        .options(joinedload(Transaction.category))
        .join(Transaction.category)
        .where(
            tx_in_period_clause(year, month),
            Transaction.split_type == "50/50",
            Transaction.is_reimbursed.is_(False),
            Transaction.amount > ZERO,
            Category.type != "income",
        )
        .order_by(Transaction.date.desc(), Transaction.id.desc())
    )
    if account is not None:
        stmt = stmt.where(Transaction.account == account)
    else:
        stmt = stmt.where(Transaction.account.in_(("user_a", "user_b")))
    return stmt


def settle_shared_outlays_for_account(
    session: Session,
    account: str,
    *,
    year: int,
    month: int,
) -> tuple[int, Decimal]:
    """Markerar alla ej kvittade hushållsutlägg (50/50) för en person i vald budgetperiod som kvittade."""
    if account not in ("user_a", "user_b"):
        raise ValueError("Ogiltigt konto för kvittning av utlägg.")
    txs = list(session.scalars(_unsettled_shared_outlays_stmt(year, month, account)).all())
    if not txs:
        return 0, ZERO
    total = ZERO
    for tx in txs:
        tx.is_reimbursed = True
        total += quantize_money(Decimal(tx.amount))
    session.commit()
    return len(txs), quantize_money(total)


def _unique_category_name(session: Session, base_name: str, suffix: str) -> str:
    candidate = base_name
    counter = 1
    while session.scalar(select(Category.id).where(Category.name == candidate)) is not None:
        candidate = f"{base_name} ({suffix})" if counter == 1 else f"{base_name} ({suffix} {counter})"
        counter += 1
    return candidate


def _ensure_savings_category(
    session: Session,
    account: SavingsAccount,
    used_savings_cat_ids: set[int],
) -> tuple[Optional[Category], bool]:
    if account.category_id is not None:
        return session.get(Category, account.category_id), False

    existing = session.scalar(
        select(Category).where(
            Category.name == account.name,
            Category.type == "allocation",
        )
    )
    if existing is not None and existing.id not in used_savings_cat_ids:
        account.category_id = existing.id
        used_savings_cat_ids.add(existing.id)
        return existing, True

    cat_name = _unique_category_name(session, account.name, "Sparande")
    new_cat = Category(
        name=cat_name,
        type="allocation",
        cadence="fixed",
        group_name="Sparande",
        default_account="shared",
        default_split="50/50",
        default_amount=None,
        is_active=True,
    )
    session.add(new_cat)
    session.flush()
    account.category_id = new_cat.id
    used_savings_cat_ids.add(new_cat.id)
    return new_cat, True


def _ensure_loan_category(session: Session, loan: Loan) -> tuple[Optional[Category], bool]:
    if loan.linked_category_id is not None:
        return session.get(Category, loan.linked_category_id), False

    base_name = f"Amortering – {loan.name}"
    existing = session.scalar(
        select(Category).where(
            Category.name == base_name,
            Category.type == "amortization",
        )
    )
    if existing is not None:
        loan.linked_category_id = existing.id
        if existing.default_amount is None and loan.monthly_amortization is not None:
            existing.default_amount = quantize_money(Decimal(loan.monthly_amortization))
        return existing, True

    cat_name = _unique_category_name(session, base_name, "Lån")
    new_cat = Category(
        name=cat_name,
        type="amortization",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
        default_amount=(
            quantize_money(Decimal(loan.monthly_amortization))
            if loan.monthly_amortization is not None
            else None
        ),
        is_active=True,
    )
    session.add(new_cat)
    session.flush()
    loan.linked_category_id = new_cat.id
    return new_cat, True


def generate_fixed_monthly_transactions(
    session: Session,
    year: int,
    month: int,
) -> list[Transaction]:
    """Genererar stående månadsposter för aktiva fixed-kategorier, sparkonton och lån (idempotent)."""
    start_date, end_date = month_date_range(year, month)
    links_updated = False

    # 1. Säkerställ att aktiva sparkonton och lån har kopplade kategorier och inkluderas automatiskt
    all_savings = list(session.scalars(select(SavingsAccount).order_by(SavingsAccount.name)).all())
    used_savings_cat_ids = {s.category_id for s in all_savings if s.category_id is not None}
    active_savings_cat_ids: set[int] = set()
    for acc in all_savings:
        if acc.is_active:
            cat, updated = _ensure_savings_category(session, acc, used_savings_cat_ids)
            if updated:
                links_updated = True
            if cat is not None and cat.is_active:
                active_savings_cat_ids.add(cat.id)
    inactive_savings_cat_ids = {
        s.category_id for s in all_savings if not s.is_active and s.category_id is not None
    } - active_savings_cat_ids

    all_loans = list(session.scalars(select(Loan).order_by(Loan.name)).all())
    active_loan_cat_ids: set[int] = set()
    loan_amount_by_cat_id: dict[int, Decimal] = {}
    for loan in all_loans:
        if loan.is_active:
            cat, updated = _ensure_loan_category(session, loan)
            if updated:
                links_updated = True
            if cat is not None and cat.is_active:
                active_loan_cat_ids.add(cat.id)
                if loan.monthly_amortization is not None:
                    loan_amount_by_cat_id[cat.id] = quantize_money(
                        loan_amount_by_cat_id.get(cat.id, ZERO) + Decimal(loan.monthly_amortization)
                    )
    inactive_loan_cat_ids = {
        l.linked_category_id for l in all_loans if not l.is_active and l.linked_category_id is not None
    } - active_loan_cat_ids

    force_include_cat_ids = active_savings_cat_ids | active_loan_cat_ids
    skip_inactive_linked_cat_ids = inactive_savings_cat_ids | inactive_loan_cat_ids

    if force_include_cat_ids:
        category_filter = (Category.cadence == "fixed") | (Category.id.in_(force_include_cat_ids))
    else:
        category_filter = Category.cadence == "fixed"

    fixed_categories = session.scalars(
        select(Category)
        .where(Category.is_active.is_(True), category_filter)
        .order_by(Category.type.desc(), Category.group_name, Category.name)
    ).all()

    already_generated_category_ids = set(
        session.scalars(
            select(Transaction.category_id).where(
                tx_in_period_clause(year, month),
                Transaction.is_generated.is_(True),
            )
        ).all()
    )

    created: list[Transaction] = []
    for cat in fixed_categories:
        if cat.id in skip_inactive_linked_cat_ids:
            continue
        if cat.id in already_generated_category_ids:
            continue
        if cat.id in loan_amount_by_cat_id:
            tx_amount = loan_amount_by_cat_id[cat.id]
        elif cat.default_amount is not None:
            tx_amount = quantize_money(cat.default_amount)
        else:
            tx_amount = ZERO
        tx = Transaction(
            date=start_date,
            amount=tx_amount,
            category_id=cat.id,
            account=cat.default_account,
            split_type=cat.default_split,
            note="Stående månadspost",
            is_generated=True,
            budget_year=year,
            budget_month=month,
        )
        session.add(tx)
        created.append(tx)

    if created or links_updated:
        session.commit()
        for tx in created:
            session.refresh(tx)
    return created


def undo_generated_monthly_transactions(
    session: Session,
    year: int,
    month: int,
) -> int:
    """Ångrar generering genom att ta bort alla is_generated-transaktioner för vald budgetperiod."""
    generated_txs = list(
        session.scalars(
            select(Transaction).where(
                tx_in_period_clause(year, month),
                Transaction.is_generated.is_(True),
            )
        ).all()
    )

    if not generated_txs:
        return 0

    for tx in generated_txs:
        session.delete(tx)
    session.commit()
    return len(generated_txs)

