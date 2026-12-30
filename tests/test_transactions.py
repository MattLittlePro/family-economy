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

    home_page = client.get("/")
    assert home_page.status_code == 200
    assert "Försäkring bil" in home_page.text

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

    home_page = client.get("/")
    assert home_page.status_code == 200
    select_block = home_page.text.split('<select id="quick-category"')[1].split("</select>")[0]
    assert "Gammal prenumeration" not in select_block
    assert "Gammal prenumeration" in home_page.text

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


def test_htmx_transaction_error_returns_swappable_message(client, db_session):
    cat = Category(
        name="Övrigt",
        type="expense",
        cadence="variable",
        group_name="Övrigt",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add(cat)
    db_session.commit()

    bad_resp = client.post(
        "/transactions",
        headers={"HX-Request": "true"},
        data={
            "date": "2026-12-22",
            "amount": "inte-ett-tal",
            "category_id": str(cat.id),
            "account": "shared",
            "split_type": "50/50",
            "payment_method": "",
            "note": "",
        },
    )
    assert bad_resp.status_code == 400
    assert bad_resp.headers.get("X-HTMX-Error-Swap") == "true"
    assert "Ogiltigt tal" in bad_resp.text


def test_sqlite_migration_rebuilds_old_v1_transactions_and_categories_constraints(tmp_path):
    import sqlite3
    from sqlalchemy.orm import sessionmaker
    from app.database import create_db_engine, init_db

    old_db = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(old_db)
    conn.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name VARCHAR(120) NOT NULL UNIQUE,
            type VARCHAR(16) NOT NULL CHECK (type IN ('income', 'expense')),
            cadence VARCHAR(16) NOT NULL CHECK (cadence IN ('fixed', 'variable')),
            group_name VARCHAR(80) NOT NULL DEFAULT 'Övrigt',
            default_account VARCHAR(16) NOT NULL CHECK (default_account IN ('shared', 'user_a', 'user_b')),
            default_split VARCHAR(16) NOT NULL CHECK (default_split IN ('50/50', '100_a', '100_b')),
            default_amount NUMERIC(12, 2),
            is_active BOOLEAN NOT NULL DEFAULT 1,
            created_at VARCHAR(32) NOT NULL DEFAULT '2026-01-01 00:00:00'
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date VARCHAR(10) NOT NULL,
            amount NUMERIC(12, 2) NOT NULL CHECK (amount >= 0),
            category_id INTEGER NOT NULL REFERENCES categories(id),
            account VARCHAR(16) NOT NULL CHECK (account IN ('shared', 'user_a', 'user_b')),
            split_type VARCHAR(16) NOT NULL CHECK (split_type IN ('50/50', '100_a', '100_b')),
            note TEXT,
            is_generated BOOLEAN NOT NULL DEFAULT 0,
            created_at VARCHAR(32) NOT NULL DEFAULT '2026-01-01 00:00:00'
        );
        CREATE TABLE formula_fields (id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR(120));
        CREATE TABLE formula_terms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            formula_field_id INTEGER NOT NULL REFERENCES formula_fields(id),
            target_category_id INTEGER REFERENCES categories(id)
        );
        INSERT INTO categories (name, type, cadence, group_name, default_account, default_split)
        VALUES ('Övrigt', 'expense', 'variable', 'Övrigt', 'shared', '50/50');
        INSERT INTO transactions (date, amount, category_id, account, split_type, note)
        VALUES ('2026-12-01', 250, 1, 'shared', '50/50', 'Gammal post');
        """
    )
    conn.commit()
    conn.close()

    eng = create_db_engine(f"sqlite:///{old_db}")
    init_db(eng, seed=False)
    SL = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with SL() as session:
        # Både nya split_types (pocket_50/50, reimbursable) och nya category-typer ska fungera utan 500!
        for split in ("50/50", "pocket_50/50", "reimbursable"):
            session.add(
                Transaction(
                    date="2026-12-22",
                    amount=Decimal("123.00"),
                    category_id=1,
                    account="user_a",
                    split_type=split,
                    payment_method="walley",
                )
            )
        session.commit()
        total = len(session.scalars(select(Transaction)).all())
        assert total == 4

    conn = sqlite3.connect(old_db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "formula_fields" not in tables
    assert "formula_terms" not in tables
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
    eng.dispose()


def test_undo_generated_monthly_posts_removes_only_generated_in_target_month(client, db_session):
    rent = Category(
        name="Hyra",
        type="expense",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
        default_amount=Decimal("12000.00"),
    )
    buffert = Category(
        name="Buffert",
        type="allocation",
        cadence="fixed",
        group_name="Sparande",
        default_account="shared",
        default_split="50/50",
        default_amount=Decimal("3000.00"),
    )
    food = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Hushåll",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add_all([rent, buffert, food])
    db_session.flush()

    manual_june = Transaction(
        date="2026-06-15",
        amount=Decimal("450.00"),
        category_id=food.id,
        account="shared",
        split_type="50/50",
        note="Manuell handling",
        is_generated=False,
    )
    db_session.add(manual_june)
    db_session.commit()

    # Generera poster för både juni och juli
    gen_june = client.post("/month/2026/6/generate-fixed", follow_redirects=False)
    assert gen_june.status_code == 303
    assert gen_june.headers["location"] == "/month/2026/6?generated=2"

    gen_july = client.post("/month/2026/7/generate-fixed", follow_redirects=False)
    assert gen_july.status_code == 303
    assert gen_july.headers["location"] == "/month/2026/7?generated=2"

    june_page = client.get("/month/2026/6?generated=2")
    assert june_page.status_code == 200
    assert "Ångra genererade poster (2)" in june_page.text
    assert "/month/2026/6/undo-generated" in june_page.text

    # Ångra genererade poster för juni
    undo_resp = client.post("/month/2026/6/undo-generated", follow_redirects=False)
    assert undo_resp.status_code == 303
    assert undo_resp.headers["location"] == "/month/2026/6?undone=2"

    june_after = client.get("/month/2026/6?undone=2")
    assert june_after.status_code == 200
    assert "Ångrade och tog bort" in june_after.text
    assert "Ångra genererade poster" not in june_after.text

    # Manuell junipost och julis genererade poster ska vara helt orörda
    remaining = db_session.scalars(select(Transaction).order_by(Transaction.date)).all()
    assert len(remaining) == 3
    assert any(tx.id == manual_june.id and not tx.is_generated for tx in remaining)
    assert sum(1 for tx in remaining if tx.date.startswith("2026-07-") and tx.is_generated) == 2

    # Idempotent ångra när inga genererade poster finns kvar
    undo_again = client.post("/month/2026/6/undo-generated", follow_redirects=False)
    assert undo_again.status_code == 303
    assert undo_again.headers["location"] == "/month/2026/6?undone=0"


def test_sqlite_migration_fixes_bolam_typo_in_categories_and_loans(tmp_path):
    from sqlalchemy.orm import sessionmaker
    from app.database import create_db_engine, init_db
    from app.models import Loan

    db_file = tmp_path / "typo_bolam.db"
    eng = create_db_engine(f"sqlite:///{db_file}")
    init_db(eng, seed=False)
    SL = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with SL() as session:
        c1 = Category(
            name="bolåm",
            type="amortization",
            cadence="fixed",
            group_name="bolåm",
            default_account="shared",
            default_split="50/50",
        )
        c2 = Category(
            name="Amortering – bolåm",
            type="amortization",
            cadence="fixed",
            group_name="Boende",
            default_account="shared",
            default_split="50/50",
        )
        loan = Loan(
            name="Bolåm",
            lender="Bank",
            initial_amount=Decimal("2000000.00"),
            interest_rate=Decimal("3.000"),
            start_date="2025-01-01",
        )
        session.add_all([c1, c2, loan])
        session.commit()

    # Kör init_db igen (simulerar appstart)
    init_db(eng, seed=False)
    with SL() as session:
        cat_names = sorted(session.scalars(select(Category.name)).all())
        assert cat_names == ["Amortering – Bolån", "Bolån"]
        cat_bolan = session.scalar(select(Category).where(Category.name == "Bolån"))
        assert cat_bolan is not None
        assert cat_bolan.group_name == "Bolån"
        loan_fixed = session.scalar(select(Loan))
        assert loan_fixed is not None
        assert loan_fixed.name == "Bolån"

    # Andra körningen ska vara helt idempotent
    init_db(eng, seed=False)
    eng.dispose()


def test_generate_monthly_posts_auto_includes_savings_and_loans_and_allows_editing_amount(
    client, db_session
):
    from app.models import Loan, SavingsAccount
    from app.services.loans import get_loan_summary
    from app.services.savings import create_savings_account, get_savings_summary

    # 1. Aktivt lån utan kopplad kategori men med månadsamortering
    active_loan = Loan(
        name="Bolån",
        lender="SBAB",
        initial_amount=Decimal("2000000.00"),
        interest_rate=Decimal("3.100"),
        monthly_amortization=Decimal("3500.00"),
        opening_amortized=Decimal("100000.00"),
        linked_category_id=None,
        start_date="2025-01-01",
        is_active=True,
    )
    # 2. Avslutat lån med fast kategori -> ska INTE genereras
    closed_loan_cat = Category(
        name="Amortering – Gammalt lån",
        type="amortization",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
        default_amount=Decimal("1000.00"),
    )
    db_session.add_all([active_loan, closed_loan_cat])
    db_session.flush()
    closed_loan = Loan(
        name="Gammalt lån",
        lender="Bank",
        initial_amount=Decimal("50000.00"),
        interest_rate=Decimal("0.000"),
        monthly_amortization=Decimal("1000.00"),
        linked_category_id=closed_loan_cat.id,
        start_date="2024-01-01",
        is_active=False,
    )
    db_session.add(closed_loan)

    # 3. Aktivt sparkonto med kopplad kategori & månadsspar
    linked_savings = create_savings_account(
        db_session,
        name="Buffert",
        starting_balance=Decimal("50000.00"),
        starting_date="2026-06-01",
        auto_create_category=True,
        monthly_amount=Decimal("2500.00"),
    )
    # 4. Aktivt sparkonto utan kopplad kategori -> ska kopplas & genereras automatiskt
    unlinked_savings = create_savings_account(
        db_session,
        name="Semesterkassa",
        starting_balance=Decimal("10000.00"),
        starting_date="2026-06-01",
        auto_create_category=False,
    )
    # 5. Pausat sparkonto -> ska INTE genereras
    paused_savings = create_savings_account(
        db_session,
        name="Pausat spar",
        starting_balance=Decimal("5000.00"),
        starting_date="2026-06-01",
        auto_create_category=True,
        monthly_amount=Decimal("1000.00"),
    )
    paused_savings.is_active = False
    db_session.commit()

    resp = client.post("/month/2026/6/generate-fixed", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/month/2026/6?generated=3"

    db_session.refresh(active_loan)
    db_session.refresh(unlinked_savings)
    assert active_loan.linked_category_id is not None
    assert unlinked_savings.category_id is not None

    txs = db_session.scalars(select(Transaction)).all()
    assert len(txs) == 3
    by_cat_id = {tx.category_id: tx for tx in txs}
    assert by_cat_id[active_loan.linked_category_id].amount == Decimal("3500.00")
    assert by_cat_id[linked_savings.category_id].amount == Decimal("2500.00")
    assert by_cat_id[unlinked_savings.category_id].amount == Decimal("0.00")
    assert closed_loan_cat.id not in by_cat_id
    assert paused_savings.category_id not in by_cat_id

    # Kontrollera att låne- och sparkontosaldon uppdaterats automatiskt
    assert get_loan_summary(active_loan, session=db_session).remaining_debt == Decimal("1896500.00")
    assert get_savings_summary(db_session, linked_savings, reference_year=2026).current_balance == Decimal("52500.00")

    # Kontrollera att månadsvyn visar "Ange belopp" för 0 kr-posten
    month_page = client.get("/month/2026/6")
    assert month_page.status_code == 200
    assert "Ange belopp" in month_page.text

    # Redigera beloppet på både lånets och sparkontots genererade månadsposter via HTMX
    loan_tx = by_cat_id[active_loan.linked_category_id]
    upd_loan_tx = client.post(
        f"/transactions/{loan_tx.id}",
        headers={"HX-Request": "true"},
        data={
            "date": loan_tx.date,
            "amount": "4200",
            "category_id": str(loan_tx.category_id),
            "account": loan_tx.account,
            "split_type": loan_tx.split_type,
            "payment_method": "",
            "note": loan_tx.note or "",
            "source": "month",
        },
    )
    assert upd_loan_tx.status_code == 200
    assert upd_loan_tx.headers.get("HX-Refresh") == "true"

    unlinked_tx = by_cat_id[unlinked_savings.category_id]
    upd_sav_tx = client.post(
        f"/transactions/{unlinked_tx.id}",
        headers={"HX-Request": "true"},
        data={
            "date": unlinked_tx.date,
            "amount": "1500",
            "category_id": str(unlinked_tx.category_id),
            "account": unlinked_tx.account,
            "split_type": unlinked_tx.split_type,
            "payment_method": "",
            "note": unlinked_tx.note or "",
            "source": "month",
        },
    )
    assert upd_sav_tx.status_code == 200
    assert upd_sav_tx.headers.get("HX-Refresh") == "true"

    # Saldon på Spar & Lån speglar direkt de redigerade beloppen!
    assert get_loan_summary(active_loan, session=db_session).remaining_debt == Decimal("1895800.00")
    assert get_savings_summary(db_session, unlinked_savings, reference_year=2026).current_balance == Decimal("11500.00")

    # Ångra genererade månadsposter återställer både lån och sparkonton!
    undo_resp = client.post("/month/2026/6/undo-generated", follow_redirects=False)
    assert undo_resp.status_code == 303
    assert undo_resp.headers["location"] == "/month/2026/6?undone=3"
    assert get_loan_summary(active_loan, session=db_session).remaining_debt == Decimal("1900000.00")
    assert get_savings_summary(db_session, linked_savings, reference_year=2026).current_balance == Decimal("50000.00")
    assert get_savings_summary(db_session, unlinked_savings, reference_year=2026).current_balance == Decimal("10000.00")


def test_edit_transaction_can_move_between_budget_periods_and_keep_settled_flag(client, db_session):
    cat = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Hushåll",
        default_account="user_a",
        default_split="50/50",
    )
    db_session.add(cat)
    db_session.commit()

    tx = Transaction(
        date="2026-12-23",
        amount=Decimal("600.00"),
        category_id=cat.id,
        account="user_a",
        split_type="50/50",
        budget_year=2026,
        budget_month=12,
        is_reimbursed=False,
    )
    db_session.add(tx)
    db_session.commit()

    edit_html = client.get(f"/transactions/{tx.id}/edit?source=month")
    assert edit_html.status_code == 200
    assert 'name="budget_period"' in edit_html.text
    assert 'name="is_reimbursed"' in edit_html.text

    upd = client.post(
        f"/transactions/{tx.id}",
        headers={"HX-Request": "true"},
        data={
            "date": "2026-12-23",
            "budget_period": "2027-01",
            "amount": "650",
            "category_id": str(cat.id),
            "account": "user_a",
            "split_type": "50/50",
            "payment_method": "",
            "is_reimbursed": "1",
            "note": "Flyttad till januari",
            "source": "month",
        },
    )
    assert upd.status_code == 200
    assert upd.headers.get("HX-Refresh") == "true"

    db_session.refresh(tx)
    assert tx.budget_year == 2027
    assert tx.budget_month == 1
    assert tx.amount == Decimal("650.00")
    assert tx.is_reimbursed is True


def test_quick_expense_landing_page_defaults_and_hamburger_menu(client, db_session):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    # Landningssidan heter Transaktioner med Inkomster/Utgifter/Netto överst och Betalt av & Fördelning ovanför Beskrivning & Belopp
    assert "Transaktioner" in html
    assert "Snabbutlägg" not in html
    assert 'id="month-summary-strip"' in html
    assert 'name="description"' in html
    assert 'name="amount"' in html
    assert 'name="account"' in html
    assert "Betalt av" in html
    assert 'name="note"' not in html
    assert 'id="split-default-50-50"' in html
    assert 'value="50/50"' in html
    assert "Ej specificerat" in html
    assert (
        html.index('id="month-summary-strip"')
        < html.index("Betalt av")
        < html.index("Fördelning")
        < html.index('id="quick-description"')
        < html.index('id="quick-amount"')
        < html.index('id="pocket-debt-card"')
        < html.index('id="recent-transactions"')
    )

    # Hamburgermeny och alla 5 sidor finns i navigationen (Registrera är borttagen)
    assert 'id="mobile-menu-toggle"' in html
    assert 'id="mobile-menu"' in html
    assert 'href="/"' in html
    assert 'href="/register"' not in html
    assert 'href="/month"' in html
    assert 'href="/categories"' in html
    assert 'href="/loans"' in html
    assert 'href="/insights"' in html
    assert client.get("/register").status_code == 404

    # Kategorin "Ej specificerat" skapades automatiskt
    cat = db_session.scalar(select(Category).where(Category.name == "Ej specificerat"))
    assert cat is not None
    assert cat.type == "expense"
    assert cat.cadence == "variable"
    assert cat.default_split == "50/50"


def test_quick_expense_submission_minimal_fields_and_validation(client, db_session):
    from datetime import date

    # Skicka beskrivning, belopp, vem som betalade och fördelning via HTMX
    resp = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "ICA Maxi fredagshandling",
            "amount": "349,50",
            "account": "user_a",
            "split_type": "50/50",
        },
    )
    assert resp.status_code == 200
    assert "ICA Maxi fredagshandling" in resp.text
    assert "Ej specificerat" in resp.text
    assert "hx-swap-oob" in resp.text

    tx = db_session.scalar(select(Transaction))
    assert tx is not None
    assert tx.note == "ICA Maxi fredagshandling"
    assert tx.amount == Decimal("349.50")
    assert tx.split_type == "50/50"
    assert tx.account == "user_a"
    assert tx.date == date.today().isoformat()
    assert tx.category.name == "Ej specificerat"

    # Non-HTMX submit med annan betalare & fördelning redirectar till "/"
    resp2 = client.post(
        "/quick-expense",
        data={
            "description": "Kaffe på stan",
            "amount": "85",
            "split_type": "pocket_50/50",
            "account": "user_b",
        },
        follow_redirects=False,
    )
    assert resp2.status_code == 303
    assert resp2.headers["location"] == "/"

    txs = db_session.scalars(select(Transaction).order_by(Transaction.id)).all()
    assert len(txs) == 2
    assert txs[1].note == "Kaffe på stan"
    assert txs[1].split_type == "pocket_50/50"
    assert txs[1].account == "user_b"

    # Validering: saknad betalare avvisas
    missing_account = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Glömde vem som betalade",
            "amount": "100",
            "split_type": "50/50",
        },
    )
    assert missing_account.status_code == 400
    assert missing_account.headers.get("X-HTMX-Error-Swap") == "true"
    assert "Välj vem som gjort utlägget" in missing_account.text

    # Validering: tom beskrivning avvisas
    empty_desc = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "   ",
            "amount": "100",
            "account": "user_a",
            "split_type": "50/50",
        },
    )
    assert empty_desc.status_code == 400
    assert empty_desc.headers.get("X-HTMX-Error-Swap") == "true"
    assert "Beskrivning krävs" in empty_desc.text

    # Validering: belopp 0 avvisas
    zero_amount = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Nollutlägg",
            "amount": "0",
            "account": "user_a",
            "split_type": "50/50",
        },
    )
    assert zero_amount.status_code == 400
    assert "större än 0" in zero_amount.text


def test_seed_defaults_adds_unspecified_category_to_existing_db_idempotently(tmp_path):
    from sqlalchemy.orm import sessionmaker
    from app.database import create_db_engine, init_db

    db_file = tmp_path / "existing_without_unspecified.db"
    eng = create_db_engine(f"sqlite:///{db_file}")
    init_db(eng, seed=False)
    SL = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with SL() as session:
        session.add(
            Category(
                name="Mat",
                type="expense",
                cadence="variable",
                group_name="Hushåll",
                default_account="shared",
                default_split="50/50",
            )
        )
        session.commit()

    # Appstart med seed=True ska lägga till "Ej specificerat" utan att dubblera eller röra befintliga kategorier
    init_db(eng, seed=True)
    init_db(eng, seed=True)
    with SL() as session:
        names = sorted(session.scalars(select(Category.name)).all())
        assert names == ["Ej specificerat", "Mat"]

    eng.dispose()


def test_deleted_budget_envelope_is_not_recreated_on_restart(tmp_path):
    from sqlalchemy.orm import sessionmaker
    from app.database import create_db_engine, init_db

    db_file = tmp_path / "envelope_delete_test.db"
    eng = create_db_engine(f"sqlite:///{db_file}")

    # Ny databas skapar standardkuvertet
    init_db(eng, seed=True)
    SL = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with SL() as session:
        envelopes = session.scalars(select(BudgetEnvelope)).all()
        assert len(envelopes) == 1
        # Användaren tar bort kuvertet
        session.delete(envelopes[0])
        session.commit()

    # Omstart av appen (init_db med seed=True) får INTE återskapa kuvertet!
    init_db(eng, seed=True)
    with SL() as session:
        assert session.scalars(select(BudgetEnvelope)).all() == []

    eng.dispose()


def test_shared_outlays_summary_bulk_settle_and_confirmations(client, db_session, monkeypatch):
    from datetime import date
    from app.config import Settings
    from app.models import BudgetPeriod

    today = date.today()
    active_y, active_m = today.year, today.month
    prev_y, prev_m = (active_y - 1, 12) if active_m == 1 else (active_y, active_m - 1)
    active_ym_prefix = f"{active_y:04d}-{active_m:02d}"
    prev_ym_prefix = f"{prev_y:04d}-{prev_m:02d}"

    custom_settings = Settings(user_a_name="Mattias", user_b_name="Anna")
    monkeypatch.setattr("app.routes.transactions.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.routes.monthly.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.web.get_settings", lambda: custom_settings)

    # Föregående månad är avslutad, nuvarande månad är aktiv budgetperiod
    db_session.add(
        BudgetPeriod(
            year=prev_y,
            month=prev_m,
            start_date=f"{prev_ym_prefix}-01",
            end_date=f"{prev_ym_prefix}-25",
            is_closed=True,
        )
    )
    db_session.add(
        BudgetPeriod(
            year=active_y,
            month=active_m,
            start_date=f"{prev_ym_prefix}-25",
            is_closed=False,
        )
    )

    expense_cat = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Mat",
        default_account="shared",
        default_split="50/50",
    )
    income_cat = Category(
        name="Lön",
        type="income",
        cadence="fixed",
        group_name="Inkomst",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add_all([expense_cat, income_cat])
    db_session.flush()

    # Äldre/avslutad månad: ett ej avbockat utlägg på 5 000 kr -> ska INTE räknas med i aktiv månad!
    mattias_prev_month = Transaction(
        date=f"{prev_ym_prefix}-15",
        amount=Decimal("5000.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="50/50",
        is_reimbursed=False,
        note="Gammal bilservice",
        budget_year=prev_y,
        budget_month=prev_m,
    )
    # Mattias (user_a) i aktiv månad: två ej kvittade 50/50-utlägg (totalt 1 250 kr)
    mattias_tx1 = Transaction(
        date=f"{active_ym_prefix}-05",
        amount=Decimal("450.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="50/50",
        is_reimbursed=False,
        note="ICA Maxi",
        budget_year=active_y,
        budget_month=active_m,
    )
    mattias_tx2 = Transaction(
        date=f"{active_ym_prefix}-10",
        amount=Decimal("800.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="50/50",
        is_reimbursed=False,
        note="Willys",
        budget_year=active_y,
        budget_month=active_m,
    )
    # Redan kvittat utlägg för Mattias -> ska INTE räknas med
    mattias_settled = Transaction(
        date=f"{active_ym_prefix}-02",
        amount=Decimal("300.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="50/50",
        is_reimbursed=True,
        note="Redan kvittad",
        budget_year=active_y,
        budget_month=active_m,
    )
    # Fickpengsutlägg & jobbutlägg & inkomst & 0-kr-placeholder -> ska INTE räknas med i gemensamma utlägg
    mattias_pocket = Transaction(
        date=f"{active_ym_prefix}-11",
        amount=Decimal("200.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="pocket_50/50",
        is_reimbursed=False,
        note="Bio",
        budget_year=active_y,
        budget_month=active_m,
    )
    mattias_job = Transaction(
        date=f"{active_ym_prefix}-12",
        amount=Decimal("500.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="reimbursable",
        is_reimbursed=False,
        note="Tågbiljett jobb",
        budget_year=active_y,
        budget_month=active_m,
    )
    mattias_income = Transaction(
        date=f"{active_ym_prefix}-25",
        amount=Decimal("25000.00"),
        category_id=income_cat.id,
        account="user_a",
        split_type="50/50",
        is_reimbursed=False,
        note="Lön",
        budget_year=active_y,
        budget_month=active_m,
    )
    mattias_zero = Transaction(
        date=f"{active_ym_prefix}-01",
        amount=Decimal("0.00"),
        category_id=expense_cat.id,
        account="user_a",
        split_type="50/50",
        is_reimbursed=False,
        is_generated=True,
        note="Stående månadspost",
        budget_year=active_y,
        budget_month=active_m,
    )
    # Anna (user_b): ett ej kvittat 50/50-utlägg (620 kr)
    anna_tx = Transaction(
        date=f"{active_ym_prefix}-14",
        amount=Decimal("620.00"),
        category_id=expense_cat.id,
        account="user_b",
        split_type="50/50",
        is_reimbursed=False,
        note="Apoteket",
        budget_year=active_y,
        budget_month=active_m,
    )
    db_session.add_all(
        [
            mattias_prev_month,
            mattias_tx1,
            mattias_tx2,
            mattias_settled,
            mattias_pocket,
            mattias_job,
            mattias_income,
            mattias_zero,
            anna_tx,
        ]
    )
    db_session.commit()

    home = client.get("/")
    assert home.status_code == 200
    html = home.text

    # Boxen Skulder sinsemellan visar enbart aktiva periodens ej kvittade utlägg (inte 5 000 kr från avslutad månad!)
    outlays_section = html.split('id="shared-outlays-summary"')[1].split("</section>")[0]
    assert "Utlägg att betala från gemensamma kontot" in outlays_section
    assert "1 250 kr" in outlays_section
    assert "2 ej kvittade utlägg" in outlays_section
    assert "Visa utlägg (2)" in outlays_section
    assert "ICA Maxi" in outlays_section
    assert "Willys" in outlays_section
    assert "Gammal bilservice" not in outlays_section
    assert "6 250 kr" not in outlays_section
    assert "620 kr" in outlays_section
    assert "1 ej kvittat utlägg" in outlays_section
    assert "Visa utlägg (1)" in outlays_section
    assert "Apoteket" in outlays_section
    assert "Kvitta alla för Mattias" in outlays_section
    assert "Kvitta alla för Anna" in outlays_section

    # Extra bekräftelse (hx-confirm) krävs både för bulk-kvittning och för enskilda utlägg
    assert (
        'hx-confirm="Markera alla 2 ej kvittade utlägg (1 250 kr) för Mattias som kvittade?"'
        in html
    )
    assert (
        'hx-confirm="Markera 1 ej kvittat utlägg (620 kr) för Anna som kvittat?"'
        in html
    )
    assert 'hx-confirm="Markera Willys (800 kr) som kvittad?"' in html
    assert "hx-confirm=\"Ta bort markeringen 'Kvittad' på Redan kvittad (300 kr)?\"" in html
    assert 'hx-confirm="Markera Tågbiljett jobb (500 kr) som ersatt?"' in html

    # Även månadsvyn har bekräftelse på Markera ersatt för jobbutlägg
    month_html = client.get(f"/month/{active_y}/{active_m}").text
    assert 'data-confirm="Markera Tågbiljett jobb (500 kr) som ersatt?"' in month_html
    assert 'onsubmit="return confirm(this.dataset.confirm)"' in month_html

    # Bulk-kvitta alla för Mattias via HTMX (source=home)
    settle_mattias = client.post(
        "/transactions/settle-outlays",
        headers={"HX-Request": "true"},
        data={
            "account": "user_a",
            "year": str(active_y),
            "month": str(active_m),
            "source": "home",
        },
    )
    assert settle_mattias.status_code == 200
    assert "Kvittade 2 utlägg (1 250 kr) för Mattias." in settle_mattias.text
    assert 'id="pocket-debt-card"' in settle_mattias.text
    assert 'hx-swap-oob="outerHTML"' in settle_mattias.text
    assert "Kvitta alla för Mattias" not in settle_mattias.text
    assert "Kvitta alla för Anna" in settle_mattias.text

    # Verifiera i databasen att enbart Mattias aktiva periods 50/50-utlägg (> 0 kr) kvittades
    # och att avslutade föregående månads utlägg på 5 000 kr lämnades orört!
    for tx in (
        mattias_prev_month,
        mattias_tx1,
        mattias_tx2,
        mattias_settled,
        mattias_pocket,
        mattias_job,
        mattias_income,
        mattias_zero,
        anna_tx,
    ):
        db_session.refresh(tx)

    assert mattias_prev_month.is_reimbursed is False
    assert mattias_tx1.is_reimbursed is True
    assert mattias_tx2.is_reimbursed is True
    assert mattias_settled.is_reimbursed is True
    assert mattias_pocket.is_reimbursed is False
    assert mattias_job.is_reimbursed is False
    assert mattias_income.is_reimbursed is False
    assert mattias_zero.is_reimbursed is False
    assert anna_tx.is_reimbursed is False

    # Bulk-kvitta alla för Anna från månadsvyn (source=month -> HX-Refresh: true)
    settle_anna = client.post(
        "/transactions/settle-outlays",
        headers={"HX-Request": "true"},
        data={
            "account": "user_b",
            "year": str(active_y),
            "month": str(active_m),
            "source": "month",
        },
    )
    assert settle_anna.status_code == 200
    assert settle_anna.headers.get("HX-Refresh") == "true"
    db_session.refresh(anna_tx)
    assert anna_tx.is_reimbursed is True

    # Ogiltigt konto avvisas med 400
    bad_account = client.post(
        "/transactions/settle-outlays",
        headers={"HX-Request": "true"},
        data={"account": "shared", "source": "home"},
    )
    assert bad_account.status_code == 400
    assert bad_account.headers.get("X-HTMX-Error-Swap") == "true"




