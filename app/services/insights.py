from __future__ import annotations

import calendar
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Transaction
from app.services.periods import tx_between_periods_clause

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
HUNDRED = Decimal("100")

SWEDISH_MONTHS = [
    "",
    "Januari",
    "Februari",
    "Mars",
    "April",
    "Maj",
    "Juni",
    "Juli",
    "Augusti",
    "September",
    "Oktober",
    "November",
    "December",
]


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _pct_change(current: Decimal, previous: Decimal) -> Optional[Decimal]:
    if previous == ZERO:
        return None
    diff = ((current - previous) / previous) * HUNDRED
    return diff.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def period_date_range(
    period_type: str,
    year: int,
    month: int = 1,
    quarter: int = 1,
) -> tuple[str, str, str]:
    if period_type == "month":
        last_day = calendar.monthrange(year, month)[1]
        return (
            f"{year:04d}-{month:02d}-01",
            f"{year:04d}-{month:02d}-{last_day:02d}",
            f"{SWEDISH_MONTHS[month]} {year}",
        )
    if period_type == "quarter":
        start_month = (quarter - 1) * 3 + 1
        end_month = start_month + 2
        last_day = calendar.monthrange(year, end_month)[1]
        return (
            f"{year:04d}-{start_month:02d}-01",
            f"{year:04d}-{end_month:02d}-{last_day:02d}",
            f"Q{quarter} {year}",
        )
    if period_type == "year":
        return f"{year:04d}-01-01", f"{year:04d}-12-31", f"Helår {year}"
    raise ValueError(f"Okänd periodtyp: {period_type}")


def previous_period_range(
    period_type: str,
    year: int,
    month: int = 1,
    quarter: int = 1,
) -> tuple[str, str, str]:
    if period_type == "month":
        if month == 1:
            return period_date_range("month", year - 1, month=12)
        return period_date_range("month", year, month=month - 1)
    if period_type == "quarter":
        if quarter == 1:
            return period_date_range("quarter", year - 1, quarter=4)
        return period_date_range("quarter", year, quarter=quarter - 1)
    if period_type == "year":
        return period_date_range("year", year - 1)
    raise ValueError(f"Okänd periodtyp: {period_type}")


@dataclass(frozen=True)
class GroupBreakdown:
    group_name: str
    current_amount: Decimal
    previous_amount: Decimal
    delta_amount: Decimal
    delta_pct: Optional[Decimal]
    share_pct: Decimal


@dataclass(frozen=True)
class TrendPoint:
    label: str
    income: Decimal
    expenses: Decimal
    allocations: Decimal
    amortizations: Decimal
    wealth_building: Decimal
    fixed_expenses: Decimal
    variable_expenses: Decimal


@dataclass(frozen=True)
class InsightsReport:
    period_type: str
    year: int
    month: int
    quarter: int
    period_label: str
    previous_label: str
    start_date: str
    end_date: str
    prev_start_date: str
    prev_end_date: str

    total_income: Decimal
    prev_income: Decimal
    income_delta: Decimal
    income_delta_pct: Optional[Decimal]

    # Rena konsumtionsutgifter ("pengar i sjön", inkl. ränta)
    total_expenses: Decimal
    prev_expenses: Decimal
    expenses_delta: Decimal
    expenses_delta_pct: Optional[Decimal]

    # Avsättningar / Sparande
    total_allocations: Decimal
    prev_allocations: Decimal
    allocations_delta: Decimal
    allocations_delta_pct: Optional[Decimal]

    # Avbetalningar / Amortering
    total_amortizations: Decimal
    prev_amortizations: Decimal
    amortizations_delta: Decimal
    amortizations_delta_pct: Optional[Decimal]

    # Förmögenhetsbygge = Sparande + Amortering
    wealth_building_total: Decimal
    prev_wealth_building_total: Decimal
    wealth_building_delta: Decimal
    wealth_building_delta_pct: Optional[Decimal]

    # Andel av totalt utflöde (förbrukning vs. förmögenhetsbygge)
    consumption_share_pct: Decimal
    wealth_share_pct: Decimal
    # Andel förmögenhetsbygge av total inkomst (sparkvot inkl. amortering)
    wealth_of_income_pct: Optional[Decimal]

    net_result: Decimal
    prev_net_result: Decimal

    fixed_expenses: Decimal
    variable_expenses: Decimal
    fixed_share_pct: Decimal
    variable_share_pct: Decimal

    groups: list[GroupBreakdown]
    trend: list[TrendPoint]


def _load_txs(session: Session, start_date: str, end_date: str) -> list[Transaction]:
    sy, sm = int(start_date[:4]), int(start_date[5:7])
    ey, em = int(end_date[:4]), int(end_date[5:7])
    return list(
        session.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(tx_between_periods_clause(sy, sm, ey, em))
        ).all()
    )


def _summarize_txs(
    txs: list[Transaction],
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, dict[str, Decimal]]:
    income = ZERO
    expenses = ZERO
    allocations = ZERO
    amortizations = ZERO
    fixed_exp = ZERO
    var_exp = ZERO
    by_group: dict[str, Decimal] = {}

    for tx in txs:
        if tx.split_type in ("pocket_50/50", "reimbursable"):
            continue
        amt = Decimal(tx.amount)
        if tx.category.type == "income":
            income += amt
        elif tx.category.type == "allocation":
            allocations += amt
        elif tx.category.type == "amortization":
            amortizations += amt
        else:
            expenses += amt
            if tx.category.cadence == "fixed":
                fixed_exp += amt
            else:
                var_exp += amt
            grp = tx.category.group_name or "Övrigt"
            by_group[grp] = by_group.get(grp, ZERO) + amt

    return (
        quantize_money(income),
        quantize_money(expenses),
        quantize_money(allocations),
        quantize_money(amortizations),
        quantize_money(fixed_exp),
        quantize_money(var_exp),
        {k: quantize_money(v) for k, v in by_group.items()},
    )


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta
    return divmod(idx, 12)[0], divmod(idx, 12)[1] + 1


def calculate_insights(
    session: Session,
    *,
    period_type: str = "month",
    year: int,
    month: int = 1,
    quarter: int = 1,
) -> InsightsReport:
    start_date, end_date, period_label = period_date_range(period_type, year, month, quarter)
    prev_start, prev_end, prev_label = previous_period_range(period_type, year, month, quarter)

    cur_txs = _load_txs(session, start_date, end_date)
    prev_txs = _load_txs(session, prev_start, prev_end)

    cur_inc, cur_exp, cur_alloc, cur_amort, cur_fixed, cur_var, cur_groups = _summarize_txs(cur_txs)
    prev_inc, prev_exp, prev_alloc, prev_amort, _, _, prev_groups = _summarize_txs(prev_txs)

    cur_wealth = quantize_money(cur_alloc + cur_amort)
    prev_wealth = quantize_money(prev_alloc + prev_amort)

    total_outflow = cur_exp + cur_wealth
    if total_outflow > ZERO:
        consumption_share = (cur_exp / total_outflow * HUNDRED).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        wealth_share = (Decimal("100.0") - consumption_share).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
    else:
        consumption_share = Decimal("0.0")
        wealth_share = Decimal("0.0")

    wealth_of_income_pct = (
        (cur_wealth / cur_inc * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if cur_inc > ZERO
        else None
    )

    if cur_exp > ZERO:
        fixed_share = (cur_fixed / cur_exp * HUNDRED).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        var_share = (Decimal("100.0") - fixed_share).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
    else:
        fixed_share = Decimal("0.0")
        var_share = Decimal("0.0")

    all_group_names = sorted(
        set(cur_groups.keys()) | set(prev_groups.keys()),
        key=lambda g: (-cur_groups.get(g, ZERO), g),
    )

    groups: list[GroupBreakdown] = []
    for g in all_group_names:
        cur_amt = cur_groups.get(g, ZERO)
        prev_amt = prev_groups.get(g, ZERO)
        delta = quantize_money(cur_amt - prev_amt)
        share = (
            (cur_amt / cur_exp * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            if cur_exp > ZERO
            else Decimal("0.0")
        )
        groups.append(
            GroupBreakdown(
                group_name=g,
                current_amount=cur_amt,
                previous_amount=prev_amt,
                delta_amount=delta,
                delta_pct=_pct_change(cur_amt, prev_amt),
                share_pct=share,
            )
        )

    if period_type == "year":
        bucket_months = [(year, m) for m in range(1, 13)]
    elif period_type == "quarter":
        sm = (quarter - 1) * 3 + 1
        bucket_months = [(year, m) for m in range(sm, sm + 3)]
    else:
        bucket_months = [_shift_month(year, month, offset) for offset in range(-5, 1)]

    trend: list[TrendPoint] = []
    for by, bm in bucket_months:
        ms, me, _ = period_date_range("month", by, bm)
        mtxs = _load_txs(session, ms, me)
        minc, mexp, malloc, mamort, mfix, mvar, _ = _summarize_txs(mtxs)
        trend.append(
            TrendPoint(
                label=f"{SWEDISH_MONTHS[bm][:3]} {by}",
                income=minc,
                expenses=mexp,
                allocations=malloc,
                amortizations=mamort,
                wealth_building=quantize_money(malloc + mamort),
                fixed_expenses=mfix,
                variable_expenses=mvar,
            )
        )

    return InsightsReport(
        period_type=period_type,
        year=year,
        month=month,
        quarter=quarter,
        period_label=period_label,
        previous_label=prev_label,
        start_date=start_date,
        end_date=end_date,
        prev_start_date=prev_start,
        prev_end_date=prev_end,
        total_income=cur_inc,
        prev_income=prev_inc,
        income_delta=quantize_money(cur_inc - prev_inc),
        income_delta_pct=_pct_change(cur_inc, prev_inc),
        total_expenses=cur_exp,
        prev_expenses=prev_exp,
        expenses_delta=quantize_money(cur_exp - prev_exp),
        expenses_delta_pct=_pct_change(cur_exp, prev_exp),
        total_allocations=cur_alloc,
        prev_allocations=prev_alloc,
        allocations_delta=quantize_money(cur_alloc - prev_alloc),
        allocations_delta_pct=_pct_change(cur_alloc, prev_alloc),
        total_amortizations=cur_amort,
        prev_amortizations=prev_amort,
        amortizations_delta=quantize_money(cur_amort - prev_amort),
        amortizations_delta_pct=_pct_change(cur_amort, prev_amort),
        wealth_building_total=cur_wealth,
        prev_wealth_building_total=prev_wealth,
        wealth_building_delta=quantize_money(cur_wealth - prev_wealth),
        wealth_building_delta_pct=_pct_change(cur_wealth, prev_wealth),
        consumption_share_pct=consumption_share,
        wealth_share_pct=wealth_share,
        wealth_of_income_pct=wealth_of_income_pct,
        net_result=quantize_money(cur_inc - cur_exp - cur_alloc - cur_amort),
        prev_net_result=quantize_money(prev_inc - prev_exp - prev_alloc - prev_amort),
        fixed_expenses=cur_fixed,
        variable_expenses=cur_var,
        fixed_share_pct=fixed_share,
        variable_share_pct=var_share,
        groups=groups,
        trend=trend,
    )
