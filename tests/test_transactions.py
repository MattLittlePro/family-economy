from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import BudgetEnvelope, Category, Transaction
from app.services.reconciliation import generate_fixed_monthly_transactions


def test_ac1_create_edit_and_delete_category_and_envelope(client, db_session):
    resp = client.post(
        "/categories",
        data={
            "name": "Försäkring bil",
            "type": "expense",
            "cadence": "fixed",
            "group_name": "Bil",
            "default_account": "user_a",
            "default_split": "50/50",
            "default_amount": "650",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303

    cat = db_session.scalar(select(Category).where(Category.name == "Försäkring bil"))
    assert cat is not None
    assert cat.group_name == "Bil"
    assert cat.default_account == "user_a"
    assert cat.default_split == "50/50"
    assert cat.default_amount == Decimal("650.00")

    home = client.get("/")
    assert home.status_code == 200
    assert "Försäkring bil" in home.text

    defaults_resp = client.get(f"/transactions/category-defaults?category_id={cat.id}")
    assert defaults_resp.status_code == 200
    assert 'value="user_a" selected' in defaults_resp.text
    assert 'value="50/50" selected' in defaults_resp.text

    # Delete empty category works (full CRUD)
    del_cat = client.post(f"/categories/{cat.id}/delete", follow_redirects=False)
    assert del_cat.status_code == 303
    assert db_session.get(Category, cat.id) is None

    # BudgetEnvelope full CRUD
    env_create = client.post(
        "/categories/envelopes",
        data={
            "name": "Driftskostnadskonto",
            "group_name": "Drift",
            "monthly_budget": "4250",
            "opening_balance": "5000",
            "opening_date": "2026-01-01",
        },
        follow_redirects=False,
    )
    assert env_create.status_code == 303
    env = db_session.scalar(select(BudgetEnvelope).where(BudgetEnvelope.group_name == "Drift"))
    assert env is not None
    assert env.monthly_budget == Decimal("4250.00")

    env_upd = client.post(
        f"/categories/envelopes/{env.id}",
        data={
            "name": "Driftskonto",
            "group_name": "Drift",
            "monthly_budget": "4500",
            "opening_balance": "6000",
            "opening_date": "2026-01-01",
            "direct_debit": "1",
        },
        follow_redirects=False,
    )
    assert env_upd.status_code == 303
    db_session.refresh(env)
    assert env.name == "Driftskonto"
    assert env.monthly_budget == Decimal("4500.00")
    assert env.direct_debit is True

    env_del = client.post(f"/categories/envelopes/{env.id}/delete", follow_redirects=False)
    assert env_del.status_code == 303
    assert db_session.get(BudgetEnvelope, env.id) is None


def test_htmx_quick_registration_payment_method_reimbursable_edit_and_delete(client, db_session):
    cat = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Hushåll",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add(cat)
    db_session.commit()

    create_resp = client.post(
        "/transactions",
        headers={"HX-Request": "true"},
        data={
            "date": "2026-05-10",
            "amount": "1 250,50",
            "category_id": str(cat.id),
            "account": "user_a",
            "split_type": "50/50",
            "payment_method": "walley",
            "note": "Webbutik",
        },
    )
    assert create_resp.status_code == 200
    assert "Webbutik" in create_resp.text
    assert "Walley" in create_resp.text
    assert "hx-swap-oob" in create_resp.text

    tx = db_session.scalar(select(Transaction))
    assert tx is not None
    assert tx.amount == Decimal("1250.50")
    assert tx.payment_method == "walley"

    # Filtrera på betalsätt på månadsvyn
    month_walley = client.get("/month/2026/5?payment_method=walley")
    assert month_walley.status_code == 200
    assert "Webbutik" in month_walley.text

    month_klarna = client.get("/month/2026/5?payment_method=klarna")
    assert month_klarna.status_code == 200
    assert "Webbutik" not in month_klarna.text

    edit_form = client.get(f"/transactions/{tx.id}/edit")
    assert edit_form.status_code == 200
    assert "1250.50" in edit_form.text

    update_resp = client.post(
        f"/transactions/{tx.id}",
        headers={"HX-Request": "true"},
        data={
            "date": "2026-05-11",
            "amount": "999",
            "category_id": str(cat.id),
            "account": "shared",
            "split_type": "reimbursable",
            "payment_method": "klarna",
            "note": "Resa jobb",
            "source": "home",
        },
    )
    assert update_resp.status_code == 200
    assert "Resa jobb" in update_resp.text
    assert "Klarna" in update_resp.text

    db_session.refresh(tx)
    assert tx.amount == Decimal("999.00")
    assert tx.payment_method == "klarna"
    assert tx.split_type == "reimbursable"
    assert tx.is_reimbursed is False

    toggle_resp = client.post(
        f"/transactions/{tx.id}/toggle-reimbursed",
        data={"redirect_to": "/month/2026/5"},
        follow_redirects=False,
    )
    assert toggle_resp.status_code == 303
    db_session.refresh(tx)
    assert tx.is_reimbursed is True

    del_resp = client.delete(f"/transactions/{tx.id}", headers={"HX-Request": "true"})
    assert del_resp.status_code == 200
    assert db_session.get(Transaction, tx.id) is None


def test_archive_category_hides_from_form_but_keeps_history(client, db_session):
    cat = Category(
        name="Gammal prenumeration",
        type="expense",
        cadence="fixed",
        group_name="Övrigt",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add(cat)
    db_session.flush()
    db_session.add(
        Transaction(
            date="2026-04-01",
            amount=Decimal("199.00"),
            category_id=cat.id,
            account="shared",
            split_type="50/50",
        )
    )
    db_session.commit()

    # Kan inte raderas när den har transaktioner
    del_attempt = client.post(f"/categories/{cat.id}/delete", follow_redirects=False)
    assert del_attempt.status_code == 303
    assert "error=" in del_attempt.headers["location"]
    assert db_session.get(Category, cat.id) is not None

    resp = client.post(f"/categories/{cat.id}/toggle-active", follow_redirects=False)
    assert resp.status_code == 303
    db_session.refresh(cat)
    assert cat.is_active is False

    home = client.get("/")
    assert home.status_code == 200
    select_block = home.text.split('<select id="category_id"')[1].split("</select>")[0]
    assert "Gammal prenumeration" not in select_block
    assert "Gammal prenumeration" in home.text

    month_view = client.get("/month/2026/4")
    assert month_view.status_code == 200
    assert "Gammal prenumeration" in month_view.text


def test_generate_fixed_monthly_posts_is_idempotent(client, db_session):
    db_session.add_all(
        [
            Category(
                name="Hyra",
                type="expense",
                cadence="fixed",
                group_name="Boende",
                default_account="shared",
                default_split="50/50",
                default_amount=Decimal("12000.00"),
            ),
            Category(
                name="Buffert",
                type="allocation",
                cadence="fixed",
                group_name="Sparande",
                default_account="shared",
                default_split="50/50",
                default_amount=Decimal("3000.00"),
            ),
            Category(
                name="Mat",
                type="expense",
                cadence="variable",
                group_name="Hushåll",
                default_account="shared",
                default_split="50/50",
            ),
            Category(
                name="Arkiverad stående",
                type="expense",
                cadence="fixed",
                group_name="Drift",
                default_account="shared",
                default_split="50/50",
                is_active=False,
            ),
        ]
    )
    db_session.commit()

    first = generate_fixed_monthly_transactions(db_session, 2026, 6)
    assert len(first) == 2
    assert {tx.amount for tx in first} == {Decimal("12000.00"), Decimal("3000.00")}

    resp = client.post("/month/2026/6/generate-fixed", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/month/2026/6?generated=0"

    all_txs = db_session.scalars(select(Transaction)).all()
    assert len(all_txs) == 2
