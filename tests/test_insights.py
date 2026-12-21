from __future__ import annotations

from decimal import Decimal

from app.models import Category, SavingsAccount, Transaction
from app.services.insights import calculate_insights


def test_insights_holistic_expenses_vs_wealth_building(client, db_session):
    salary = Category(
        name="Lön",
        type="income",
        cadence="fixed",
        group_name="Inkomst",
        default_account="shared",
        default_split="50/50",
    )
    el = Category(
        name="El",
        type="expense",
        cadence="fixed",
        group_name="Drift",
        default_account="shared",
        default_split="50/50",
    )
    interest = Category(
        name="Ränta",
        type="expense",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
    )
    food = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Hushåll",
        default_account="shared",
        default_split="50/50",
    )
    buffert = Category(
        name="Buffert",
        type="allocation",
        cadence="fixed",
        group_name="Sparande",
        default_account="shared",
        default_split="50/50",
    )
    amort = Category(
        name="Amortering",
        type="amortization",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
    )
    work = Category(
        name="Jobbutlägg",
        type="expense",
        cadence="variable",
        group_name="Utlägg",
        default_account="user_a",
        default_split="reimbursable",
    )
    db_session.add_all([salary, el, interest, food, buffert, amort, work])
    db_session.flush()

    db_session.add(
        SavingsAccount(
            name="Buffertkonto",
            category_id=buffert.id,
            starting_balance=Decimal("20000.00"),
            starting_date="2026-04-01",
            is_active=True,
        )
    )

    db_session.add_all(
        [
            # Q1 (Mars): Utgifter 8 000, Sparande 3 000, Amortering 2 000
            Transaction(date="2026-03-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-03-10", amount=Decimal("2000.00"), category_id=el.id, account="shared", split_type="50/50"),
            Transaction(date="2026-03-15", amount=Decimal("6000.00"), category_id=food.id, account="shared", split_type="50/50"),
            Transaction(date="2026-03-28", amount=Decimal("3000.00"), category_id=buffert.id, account="shared", split_type="50/50"),
            Transaction(date="2026-03-28", amount=Decimal("2000.00"), category_id=amort.id, account="shared", split_type="50/50"),
            # Q2 (April): Rena utgifter ("pengar i sjön") = El 1 500 + Ränta 4 000 + Mat 4 500 = 10 000
            # Förmögenhetsbygge = Buffert 4 000 + Amortering 6 000 = 10 000 -> 50 % förbrukning / 50 % förmögenhetsbygge!
            Transaction(date="2026-04-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-10", amount=Decimal("1500.00"), category_id=el.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-10", amount=Decimal("4000.00"), category_id=interest.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-15", amount=Decimal("4500.00"), category_id=food.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-28", amount=Decimal("4000.00"), category_id=buffert.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-28", amount=Decimal("6000.00"), category_id=amort.id, account="shared", split_type="50/50"),
            # Exkluderas ur hushållsinsikter:
            Transaction(date="2026-04-18", amount=Decimal("500.00"), category_id=food.id, account="user_a", split_type="pocket_50/50"),
            Transaction(date="2026-04-19", amount=Decimal("1200.00"), category_id=work.id, account="user_a", split_type="reimbursable"),
        ]
    )
    db_session.commit()

    m_report = calculate_insights(db_session, period_type="month", year=2026, month=4)
    assert m_report.total_income == Decimal("50000.00")
    assert m_report.total_expenses == Decimal("10000.00")  # inkl. ränta 4 000, exkl. amortering!
    assert m_report.total_allocations == Decimal("4000.00")
    assert m_report.total_amortizations == Decimal("6000.00")
    assert m_report.wealth_building_total == Decimal("10000.00")
    assert m_report.consumption_share_pct == Decimal("50.0")
    assert m_report.wealth_share_pct == Decimal("50.0")
    assert m_report.wealth_of_income_pct == Decimal("20.0")
    assert m_report.net_result == Decimal("30000.00")

    q_report = calculate_insights(db_session, period_type="quarter", year=2026, quarter=2)
    assert q_report.period_label == "Q2 2026"
    assert q_report.previous_label == "Q1 2026"
    assert q_report.total_amortizations == Decimal("6000.00")
    assert q_report.prev_amortizations == Decimal("2000.00")

    y_report = calculate_insights(db_session, period_type="year", year=2026)
    assert y_report.total_expenses == Decimal("18000.00")
    assert y_report.total_allocations == Decimal("7000.00")
    assert y_report.total_amortizations == Decimal("8000.00")
    assert y_report.wealth_building_total == Decimal("15000.00")
    assert len(y_report.trend) == 12

    resp = client.get("/insights?period=month&year=2026&month=4")
    assert resp.status_code == 200
    assert "Förmögenhetsbygge" in resp.text
    assert "Buffertkonto" in resp.text
    # 20 000 start + 4 000 april = 24 000 kr
    assert "24 000 kr" in resp.text
