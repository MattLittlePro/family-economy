from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import Category, Loan, LoanPayment, Transaction
from app.services.loans import create_loan, get_loan_summary, record_loan_payment


def test_zero_interest_private_loan_dynamic_remaining_debt(db_session):
    loan = Loan(
        name="Privatlån",
        lender="Familj",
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
    summary = get_loan_summary(loan, session=db_session)
    assert summary.total_amortized == Decimal("25000.00")
    assert summary.total_interest == Decimal("0.00")
    assert summary.remaining_debt == Decimal("75000.00")
    assert summary.paid_percentage == Decimal("25.0")


def test_loan_linked_category_opening_amortized_and_no_double_counting(db_session):
    loan = create_loan(
        db_session,
        name="Bostadslån",
        lender="Bank",
        initial_amount=Decimal("2000000.00"),
        interest_rate=Decimal("3.000"),
        start_date="2024-01-01",
        monthly_amortization=Decimal("3500.00"),
        opening_amortized=Decimal("100000.00"),
        auto_create_category=True,
    )
    assert loan.linked_category_id is not None
    cat = db_session.get(Category, loan.linked_category_id)
    assert cat is not None
    assert cat.type == "amortization"
    assert cat.default_amount == Decimal("3500.00")

    # Månadens stående amortering via transaktion (utan LoanPayment)
    db_session.add(
        Transaction(
            date="2026-04-01",
            amount=Decimal("3500.00"),
            category_id=cat.id,
            account="shared",
            split_type="50/50",
        )
    )
    db_session.commit()

    # Extraamortering + ränta via record_loan_payment med create_transactions=True (får EJ dubbelräknas!)
    record_loan_payment(
        db_session,
        loan_id=loan.id,
        date="2026-04-28",
        amortization=Decimal("10000.00"),
        interest=Decimal("4750.00"),
        account="shared",
        create_transactions=True,
    )

    db_session.refresh(loan)
    summary = get_loan_summary(loan, session=db_session)
    # 100 000 (före start) + 3 500 (stående tx) + 10 000 (extraamortering) = 113 500 (ej 123 500!)
    assert summary.opening_amortized == Decimal("100000.00")
    assert summary.linked_tx_amortized == Decimal("3500.00")
    assert summary.payments_amortized == Decimal("10000.00")
    assert summary.total_amortized == Decimal("113500.00")
    assert summary.remaining_debt == Decimal("1886500.00")

    # Kontrollera att räntan fick type='expense' ("pengar i sjön") och amorteringen type='amortization'
    interest_cat = db_session.scalar(select(Category).where(Category.name == "Ränta"))
    assert interest_cat is not None
    assert interest_cat.type == "expense"


def test_loan_and_payment_full_crud(client, db_session):
    loan = Loan(
        name="Bostadslån",
        lender="Bank",
        initial_amount=Decimal("2000000.00"),
        interest_rate=Decimal("3.450"),
        start_date="2025-01-01",
    )
    db_session.add(loan)
    db_session.commit()

    # Uppdatera lån inkl. månadsamortering och redan avbetalt
    upd_loan = client.post(
        f"/loans/{loan.id}",
        data={
            "name": "Bostadslån 1",
            "lender": "Bank AB",
            "initial_amount": "2100000",
            "interest_rate": "2.95",
            "monthly_amortization": "3500",
            "opening_amortized": "50000",
            "linked_category_id": "",
            "start_date": "2025-01-01",
        },
        follow_redirects=False,
    )
    assert upd_loan.status_code == 303
    db_session.refresh(loan)
    assert loan.name == "Bostadslån 1"
    assert loan.initial_amount == Decimal("2100000.00")
    assert loan.interest_rate == Decimal("2.950")
    assert loan.monthly_amortization == Decimal("3500.00")
    assert loan.opening_amortized == Decimal("50000.00")

    # Logga betalning med transaktioner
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

    payment = db_session.scalar(select(LoanPayment))
    assert payment is not None

    # Uppdatera betalning
    upd_pay = client.post(
        f"/loans/payments/{payment.id}",
        data={
            "date": "2026-05-29",
            "amortization": "5000",
            "interest": "5500",
            "account": "shared",
            "note": "Korrigerad",
        },
        follow_redirects=False,
    )
    assert upd_pay.status_code == 303
    db_session.refresh(payment)
    assert payment.amortization == Decimal("5000.00")
    assert payment.note == "Korrigerad"

    loans_page = client.get("/loans")
    assert loans_page.status_code == 200
    assert "Bostadslån 1" in loans_page.text
    # 2 100 000 - 50 000 (opening) - 5 000 (payment) = 2 045 000 kr
    assert "2 045 000 kr" in loans_page.text

    # Radera lån
    del_loan = client.post(f"/loans/{loan.id}/delete", follow_redirects=False)
    assert del_loan.status_code == 303
    assert db_session.get(Loan, loan.id) is None


def test_update_loan_syncs_linked_category_name_and_monthly_amortization(client, db_session):
    loan = create_loan(
        db_session,
        name="Bolåm",
        lender="Bank",
        initial_amount=Decimal("2000000.00"),
        interest_rate=Decimal("3.000"),
        start_date="2025-01-01",
        monthly_amortization=Decimal("3000.00"),
        auto_create_category=True,
    )
    assert loan.linked_category_id is not None

    resp = client.post(
        f"/loans/{loan.id}",
        data={
            "name": "Bolån",
            "lender": "Bank",
            "initial_amount": "2000000",
            "interest_rate": "3.000",
            "monthly_amortization": "3750",
            "opening_amortized": "0",
            "linked_category_id": str(loan.linked_category_id),
            "start_date": "2025-01-01",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    cat = db_session.get(Category, loan.linked_category_id)
    assert cat is not None
    assert cat.name == "Amortering – Bolån"
    assert cat.default_amount == Decimal("3750.00")

