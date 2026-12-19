from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import Loan, Transaction
from app.services.loans import get_loan_summary, record_loan_payment


def test_zero_interest_private_loan_dynamic_remaining_debt(db_session):
    loan = Loan(
        name="Privatlån föräldrar",
        lender="Mamma & Pappa",
        initial_amount=Decimal("100000.00"),
        interest_rate=Decimal("0.000"),
        start_date="2026-01-01",
    )
    db_session.add(loan)
    db_session.commit()

    record_loan_payment(
        db_session,
        loan_id=loan.id,
        date="2026-02-01",
        amortization=Decimal("10000.00"),
        interest=Decimal("0.00"),
        account="shared",
        create_transactions=False,
    )
    record_loan_payment(
        db_session,
        loan_id=loan.id,
        date="2026-03-01",
        amortization=Decimal("15000.00"),
        interest=Decimal("0.00"),
        account="shared",
        create_transactions=False,
    )

    db_session.refresh(loan)
    summary = get_loan_summary(loan)
    assert summary.total_amortized == Decimal("25000.00")
    assert summary.total_interest == Decimal("0.00")
    assert summary.remaining_debt == Decimal("75000.00")
    assert summary.paid_percentage == Decimal("25.0")


def test_loan_payment_creates_matching_expense_transactions(client, db_session):
    loan = Loan(
        name="Bostadslån",
        lender="SBAB",
        initial_amount=Decimal("2000000.00"),
        interest_rate=Decimal("3.450"),
        start_date="2025-01-01",
    )
    db_session.add(loan)
    db_session.commit()

    resp = client.post(
        f"/loans/{loan.id}/payments",
        data={
            "date": "2026-05-28",
            "amortization": "4000",
            "interest": "5750",
            "account": "shared",
            "split_type": "50/50",
            "note": "Majbetalning",
            "create_transactions": "1",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303

    txs = db_session.scalars(select(Transaction).order_by(Transaction.amount)).all()
    assert len(txs) == 2
    assert {tx.amount for tx in txs} == {Decimal("4000.00"), Decimal("5750.00")}

    loans_page = client.get("/loans")
    assert loans_page.status_code == 200
    assert "Bostadslån" in loans_page.text
    assert "1 996 000 kr" in loans_page.text
