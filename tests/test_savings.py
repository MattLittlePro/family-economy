from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import Category, SavingsAccount, Transaction
from app.services.savings import (
    create_savings_account,
    get_savings_summary,
    update_savings_account,
)


def test_savings_start_midway_auto_fills_and_current_balance_edit(client, db_session):
    buffert_cat = Category(
        name="Buffert",
        type="allocation",
        cadence="fixed",
        group_name="Sparande",
        default_account="shared",
        default_split="50/50",
        default_amount=Decimal("4000.00"),
    )
    db_session.add(buffert_cat)
    db_session.commit()

    # Gammal transaktion FÖRE startdatum -> ska INTE plussas på nuvarande startbelopp
    db_session.add(
        Transaction(
            date="2026-01-28",
            amount=Decimal("4000.00"),
            category_id=buffert_cat.id,
            account="shared",
            split_type="50/50",
        )
    )
    db_session.commit()

    acc = create_savings_account(
        db_session,
        name="Buffertkonto",
        category_id=buffert_cat.id,
        starting_balance=Decimal("50000.00"),
        starting_date="2026-02-01",
        target_amount=Decimal("100000.00"),
    )

    # Nya avsättningar fr.o.m. 2026-02-01 fyller på saldot automatiskt
    db_session.add(
        Transaction(
            date="2026-02-28",
            amount=Decimal("4000.00"),
            category_id=buffert_cat.id,
            account="shared",
            split_type="50/50",
        )
    )
    db_session.commit()

    summary = get_savings_summary(db_session, acc, reference_year=2026)
    assert summary.contributed_total == Decimal("4000.00")
    assert summary.current_balance == Decimal("54000.00")
    assert summary.progress_pct == Decimal("54.0")

    # Användaren justerar nuvarande summa direkt (t.ex. efter ränta/uttag) till 48 000 kr
    update_savings_account(
        db_session,
        account_id=acc.id,
        name="Buffertkonto",
        category_id=buffert_cat.id,
        desired_current_balance=Decimal("48000.00"),
        starting_date="2026-02-01",
        target_amount=Decimal("100000.00"),
    )
    summary_after_edit = get_savings_summary(db_session, acc, reference_year=2026)
    assert summary_after_edit.current_balance == Decimal("48000.00")

    # Nästa månads avsättning (+4 000 kr) fyller på från 48 000 -> 52 000 kr!
    db_session.add(
        Transaction(
            date="2026-03-28",
            amount=Decimal("4000.00"),
            category_id=buffert_cat.id,
            account="shared",
            split_type="50/50",
        )
    )
    db_session.commit()
    summary_march = get_savings_summary(db_session, acc, reference_year=2026)
    assert summary_march.current_balance == Decimal("52000.00")


def test_savings_http_full_crud_and_auto_create_category(client, db_session):
    create_resp = client.post(
        "/loans/savings",
        data={
            "name": "Barnsparande A",
            "category_id": "",
            "starting_balance": "12500",
            "starting_date": "2026-03-01",
            "target_amount": "50000",
            "monthly_amount": "500",
            "auto_create_category": "1",
            "note": "ISK",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303

    acc = db_session.scalar(select(SavingsAccount).where(SavingsAccount.name == "Barnsparande A"))
    assert acc is not None
    assert acc.category_id is not None
    linked_cat = db_session.get(Category, acc.category_id)
    assert linked_cat is not None
    assert linked_cat.type == "allocation"
    assert linked_cat.default_amount == Decimal("500.00")

    # Redigera nuvarande saldo via HTTP
    upd_resp = client.post(
        f"/loans/savings/{acc.id}",
        data={
            "name": "Barnsparande A+",
            "category_id": str(acc.category_id),
            "current_balance": "15000",
            "starting_date": "2026-03-01",
            "target_amount": "60000",
            "note": "Uppdaterad",
        },
        follow_redirects=False,
    )
    assert upd_resp.status_code == 303
    db_session.refresh(acc)
    assert acc.name == "Barnsparande A+"
    assert acc.starting_balance == Decimal("15000.00")

    page = client.get("/loans")
    assert page.status_code == 200
    assert "Barnsparande A+" in page.text
    assert "15 000 kr" in page.text

    del_resp = client.post(f"/loans/savings/{acc.id}/delete", follow_redirects=False)
    assert del_resp.status_code == 303
    assert db_session.get(SavingsAccount, acc.id) is None


def test_savings_edit_monthly_amount_syncs_linked_category(client, db_session):
    acc = create_savings_account(
        db_session,
        name="Resekonto",
        starting_balance=Decimal("5000.00"),
        starting_date="2026-01-01",
        auto_create_category=True,
        monthly_amount=Decimal("800.00"),
    )
    assert acc.category_id is not None

    resp = client.post(
        f"/loans/savings/{acc.id}",
        data={
            "name": "Resekonto",
            "category_id": str(acc.category_id),
            "current_balance": "5000",
            "starting_date": "2026-01-01",
            "target_amount": "20000",
            "monthly_amount": "1200",
            "note": "",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    cat = db_session.get(Category, acc.category_id)
    assert cat is not None
    assert cat.default_amount == Decimal("1200.00")

