from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import Category, Transaction
from app.services.reconciliation import generate_fixed_monthly_transactions


def test_ac1_create_category_available_in_registration_form(client, db_session):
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


def test_htmx_quick_registration_edit_and_delete(client, db_session):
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
            "note": "ICA Maxi",
        },
    )
    assert create_resp.status_code == 200
    assert "ICA Maxi" in create_resp.text
    assert "hx-swap-oob" in create_resp.text

    tx = db_session.scalar(select(Transaction))
    assert tx is not None
    assert tx.amount == Decimal("1250.50")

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
            "split_type": "50/50",
            "note": "Willys",
            "source": "home",
        },
    )
    assert update_resp.status_code == 200
    assert "Willys" in update_resp.text

    db_session.refresh(tx)
    assert tx.amount == Decimal("999.00")
    assert tx.account == "shared"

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

    resp = client.post(f"/categories/{cat.id}/toggle-active", follow_redirects=False)
    assert resp.status_code == 303
    db_session.refresh(cat)
    assert cat.is_active is False

    home = client.get("/")
    assert home.status_code == 200
    # Arkiverad kategori ska döljas i formulärets <select>, men finnas kvar i transaktionshistoriken
    select_block = home.text.split('<select id="category_id"')[1].split("</select>")[0]
    assert "Gammal prenumeration" not in select_block
    assert "Gammal prenumeration" in home.text

    # Historiken finns kvar i månadsvyn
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
                name="El",
                type="expense",
                cadence="fixed",
                group_name="Drift",
                default_account="shared",
                default_split="50/50",
                default_amount=None,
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
    assert {tx.amount for tx in first} == {Decimal("12000.00"), Decimal("0.00")}

    # Kör igen via HTTP-route: ska skapa 0 dubbletter
    resp = client.post("/month/2026/6/generate-fixed", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/month/2026/6?generated=0"

    all_txs = db_session.scalars(select(Transaction)).all()
    assert len(all_txs) == 2
