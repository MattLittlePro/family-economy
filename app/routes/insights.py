from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.insights import calculate_insights
from app.services.loans import list_loan_summaries
from app.services.periods import get_active_budget_period
from app.services.savings import list_savings_summaries
from app.web import build_context, templates

router = APIRouter(prefix="/insights")


@router.get("", response_class=HTMLResponse)
def insights_view(
    request: Request,
    period: str = Query("month"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    quarter: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    active_y, active_m = get_active_budget_period(db)
    p_type = period if period in ("month", "quarter", "year") else "month"
    y = year or active_y
    m = month if (month and 1 <= month <= 12) else active_m
    q = quarter if (quarter and 1 <= quarter <= 4) else ((active_m - 1) // 3 + 1)

    report = calculate_insights(db, period_type=p_type, year=y, month=m, quarter=q)
    savings_summaries = list_savings_summaries(db, include_inactive=False, reference_year=y)
    loan_summaries = list_loan_summaries(db, include_inactive=False)

    total_saved = sum((s.current_balance for s in savings_summaries), Decimal("0.00"))
    total_remaining_debt = sum((l.remaining_debt for l in loan_summaries), Decimal("0.00"))
    total_amortized_all_time = sum((l.total_amortized for l in loan_summaries), Decimal("0.00"))

    chart_data = {
        "wealth_split": {
            "labels": [
                "Förbrukning ('Pengar i sjön')",
                "Avsättningar / Sparande",
                "Amortering (avbetalning)",
            ],
            "values": [
                float(report.total_expenses),
                float(report.total_allocations),
                float(report.total_amortizations),
            ],
        },
        "groups": {
            "labels": [g.group_name for g in report.groups],
            "current": [float(g.current_amount) for g in report.groups],
            "previous": [float(g.previous_amount) for g in report.groups],
        },
        "cadence": {
            "labels": ["Stående kostnader", "Tillfälliga kostnader"],
            "values": [float(report.fixed_expenses), float(report.variable_expenses)],
        },
        "trend": {
            "labels": [t.label for t in report.trend],
            "income": [float(t.income) for t in report.trend],
            "expenses": [float(t.expenses) for t in report.trend],
            "allocations": [float(t.allocations) for t in report.trend],
            "amortizations": [float(t.amortizations) for t in report.trend],
            "wealth_building": [float(t.wealth_building) for t in report.trend],
            "fixed": [float(t.fixed_expenses) for t in report.trend],
            "variable": [float(t.variable_expenses) for t in report.trend],
        },
    }

    years = list(range(active_y - 3, active_y + 2))
    ctx = build_context(
        request,
        active_nav="insights",
        report=report,
        savings_summaries=savings_summaries,
        loan_summaries=loan_summaries,
        total_saved=total_saved,
        total_remaining_debt=total_remaining_debt,
        total_amortized_all_time=total_amortized_all_time,
        years=years,
        chart_data_json=json.dumps(chart_data, ensure_ascii=False),
    )
    return templates.TemplateResponse(request, "insights.html", ctx)
