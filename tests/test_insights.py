from __future__ import annotations

from decimal import Decimal

from app.models import Category, Transaction
from app.services.insights import calculate_insights


def test_insights_month_quarter_and_year_comparison(client, db_session):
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
    food = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Hushåll",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add_all([salary, el, food])
    db_session.flush()

    db_session.add_all(
        [
            # Q1 (Mars)
            Transaction(date="2026-03-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-03-10", amount=Decimal("2000.00"), category_id=el.id, account="shared", split_type="50/50"),
            Transaction(date="2026-03-15", amount=Decimal("6000.00"), category_id=food.id, account="shared", split_type="50/50"),
            # Q2 (April)
            Transaction(date="2026-04-25", amount=Decimal("52000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-10", amount=Decimal("1500.00"), category_id=el.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-15", amount=Decimal("4500.00"), category_id=food.id, account="shared", split_type="50/50"),
        ]
    )
    db_session.commit()

    # Månadsinsikt för April jämfört med Mars
    m_report = calculate_insights(db_session, period_type="month", year=2026, month=4)
    assert m_report.total_income == Decimal("52000.00")
    assert m_report.prev_income == Decimal("50000.00")
    assert m_report.total_expenses == Decimal("6000.00")
    assert m_report.prev_expenses == Decimal("8000.00")
    assert m_report.fixed_expenses == Decimal("1500.00")
    assert m_report.variable_expenses == Decimal("4500.00")
    assert m_report.fixed_share_pct == Decimal("25.0")
    assert m_report.variable_share_pct == Decimal("75.0")

    # Kvartalsinsikt Q2 vs Q1
    q_report = calculate_insights(db_session, period_type="quarter", year=2026, quarter=2)
    assert q_report.period_label == "Q2 2026"
    assert q_report.previous_label == "Q1 2026"
    assert q_report.total_expenses == Decimal("6000.00")
    assert q_report.prev_expenses == Decimal("8000.00")

    # Årsinsikt 2026
    y_report = calculate_insights(db_session, period_type="year", year=2026)
    assert y_report.total_expenses == Decimal("14000.00")
    assert len(y_report.trend) == 12

    # HTTP-vy renderar fint
    resp = client.get("/insights?period=quarter&year=2026&quarter=2")
    assert resp.status_code == 200
    assert "Q2 2026" in resp.text
    assert "Drift" in resp.text
