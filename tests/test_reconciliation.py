from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import BudgetEnvelope, Category, Settlement, Transaction
from app.services.reconciliation import calculate_monthly_reconciliation


def _make_base_categories(db_session):
    salary = Category(
        name="Lön",
        type="income",
        cadence="fixed",
        group_name="Inkomst",
        default_account="shared",
        default_split="50/50",
    )
    housing = Category(
        name="Boende",
        type="expense",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
    )
    car = Category(
        name="Bil",
        type="expense",
        cadence="variable",
        group_name="Bil",
        default_account="user_a",
        default_split="50/50",
    )
    hobby = Category(
        name="Privat nöje",
        type="expense",
        cadence="variable",
        group_name="Fickpengar",
        default_account="user_a",
        default_split="100_a",
    )
    db_session.add_all([salary, housing, car, hobby])
    db_session.commit()
    return salary, housing, car, hobby


def test_ac3_transfer_to_user_a_adds_private_outlays_without_double_counting_ab_debt(db_session):
    salary, housing, car, _ = _make_base_categories(db_session)

    # Totala inkomster = 50 000 kr, totala gemensamma utgifter = 42 000 kr
    # Överskott = 8 000 kr -> uträknade fickpengar per person = 4 000 kr
    # Användare A betalar 1 250 kr gemensamma utgifter från privat konto (user_a)
    db_session.add_all(
        [
            Transaction(
                date="2026-03-25",
                amount=Decimal("50000.00"),
                category_id=salary.id,
                account="shared",
                split_type="50/50",
            ),
            Transaction(
                date="2026-03-28",
                amount=Decimal("40750.00"),
                category_id=housing.id,
                account="shared",
                split_type="50/50",
            ),
            Transaction(
                date="2026-03-14",
                amount=Decimal("1250.00"),
                category_id=car.id,
                account="user_a",
                split_type="50/50",
                note="Däckbyte",
            ),
        ]
    )
    db_session.commit()

    rec = calculate_monthly_reconciliation(db_session, 2026, 3)

    assert rec.allowance_per_person == Decimal("4000.00")
    assert rec.outlay_a == Decimal("1250.00")
    assert rec.outlay_b == Decimal("0.00")
    assert rec.transfer_to_a == Decimal("5250.00")
    assert rec.transfer_to_b == Decimal("4000.00")
    assert rec.fixed_expenses == Decimal("40750.00")
    assert rec.variable_expenses == Decimal("1250.00")
    # Buggfix: hushållsutlägg ersätts via transfer_to_a och ska INTE skapa dubbel privat skuld
    assert rec.pocket_ab_balance == Decimal("0.00")
    assert rec.reconciliation_check == Decimal("0.00")

    rec_override = calculate_monthly_reconciliation(
        db_session, 2026, 3, allowance_override=Decimal("4000.00")
    )
    assert rec_override.transfer_to_a == Decimal("5250.00")


def test_budget_envelope_surplus_deficit_no_double_counting_and_zero_check(db_session):
    salary, housing, _, _ = _make_base_categories(db_session)
    el = Category(
        name="El",
        type="expense",
        cadence="variable",
        group_name="Drift",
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
    env = BudgetEnvelope(
        name="Driftskostnadskonto",
        group_name="Drift",
        monthly_budget=Decimal("4000.00"),
        opening_balance=Decimal("10000.00"),
        opening_date="2026-01-01",
        direct_debit=False,
        is_active=True,
    )
    db_session.add_all([el, buffert, env])
    db_session.flush()

    # Januari (överskottsmånad): Inkomst 50 000, Boende 26 000, Buffert 4 000, faktisk El 2 500
    # Budgeterade hushållsutgifter = 26 000 + 4 000 (kuvert) = 30 000 (EJ 32 500!)
    # Kvar efter avsättning 4 000 = 16 000 -> fickpengar 8 000 vardera
    # Överföring till Driftskostnadskonto = 4 000 - 2 500 = +1 500 kr
    db_session.add_all(
        [
            Transaction(date="2026-01-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-01-28", amount=Decimal("26000.00"), category_id=housing.id, account="shared", split_type="50/50"),
            Transaction(date="2026-01-28", amount=Decimal("4000.00"), category_id=buffert.id, account="shared", split_type="50/50"),
            Transaction(date="2026-01-20", amount=Decimal("2500.00"), category_id=el.id, account="shared", split_type="50/50"),
            # Februari (underskottsmånad): faktisk El 5 500 (> 4 000 budget) -> ta tillbaka 1 500 kr
            Transaction(date="2026-02-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-02-28", amount=Decimal("26000.00"), category_id=housing.id, account="shared", split_type="50/50"),
            Transaction(date="2026-02-28", amount=Decimal("4000.00"), category_id=buffert.id, account="shared", split_type="50/50"),
            Transaction(date="2026-02-20", amount=Decimal("5500.00"), category_id=el.id, account="shared", split_type="50/50"),
        ]
    )
    db_session.commit()

    jan = calculate_monthly_reconciliation(db_session, 2026, 1)
    assert jan.budgeted_shared_expenses == Decimal("30000.00")
    assert jan.allocations_total == Decimal("4000.00")
    assert jan.allowance_per_person == Decimal("8000.00")
    assert len(jan.envelopes) == 1
    assert jan.envelopes[0].actual_expenses == Decimal("2500.00")
    assert jan.envelopes[0].transfer_amount == Decimal("1500.00")
    assert jan.envelopes[0].current_balance == Decimal("11500.00")
    assert jan.reconciliation_check == Decimal("0.00")

    feb = calculate_monthly_reconciliation(db_session, 2026, 2)
    # Fickpengarna förblir identiska (8 000 kr) trots dyr elräkning!
    assert feb.allowance_per_person == Decimal("8000.00")
    assert feb.envelopes[0].actual_expenses == Decimal("5500.00")
    assert feb.envelopes[0].transfer_amount == Decimal("-1500.00")
    assert feb.envelopes[0].current_balance == Decimal("10000.00")
    assert feb.envelopes[0].rolling_avg_monthly == Decimal("4000.00")
    assert feb.reconciliation_check == Decimal("0.00")


def test_pocket_50_50_rolls_across_months_and_reimbursables_do_not_affect_allowance(db_session):
    salary, housing, _, _ = _make_base_categories(db_session)
    pocket = Category(
        name="Fickpengar utlägg",
        type="expense",
        cadence="variable",
        group_name="Fickpengar",
        default_account="user_a",
        default_split="pocket_50/50",
    )
    work = Category(
        name="Jobbutlägg",
        type="expense",
        cadence="variable",
        group_name="Utlägg",
        default_account="user_a",
        default_split="reimbursable",
    )
    db_session.add_all([pocket, work])
    db_session.flush()

    db_session.add_all(
        [
            # Månad 1: Inkomst 40 000, Boende 30 000 -> fickpengar 5 000
            Transaction(date="2026-04-25", amount=Decimal("40000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-28", amount=Decimal("30000.00"), category_id=housing.id, account="shared", split_type="50/50"),
            # A betalar Pizza 260 kr ur fickpengar -> B skyldig A 130 kr
            Transaction(date="2026-04-10", amount=Decimal("260.00"), category_id=pocket.id, account="user_a", split_type="pocket_50/50", note="Pizza"),
            # A gör ett jobbutlägg på 1 500 kr -> ska INTE påverka fickpengar
            Transaction(date="2026-04-12", amount=Decimal("1500.00"), category_id=work.id, account="user_a", split_type="reimbursable", note="Tågbiljett"),
            # Månad 2: A betalar 450 kr till ur fickpengar -> ackumulerat B skyldig A (260+450)/2 = 355 kr
            Transaction(date="2026-05-05", amount=Decimal("450.00"), category_id=pocket.id, account="user_a", split_type="pocket_50/50", note="Middag"),
        ]
    )
    db_session.commit()

    apr = calculate_monthly_reconciliation(db_session, 2026, 4)
    assert apr.allowance_per_person == Decimal("5000.00")
    assert apr.transfer_to_a == Decimal("5000.00")
    assert apr.transfer_to_b == Decimal("5000.00")
    assert apr.pocket_ab_balance == Decimal("130.00")
    assert apr.open_reimbursables_total == Decimal("1500.00")
    assert apr.reconciliation_check == Decimal("0.00")

    # Skulden rullar vidare in i maj!
    may = calculate_monthly_reconciliation(db_session, 2026, 5)
    assert may.pocket_ab_balance == Decimal("355.00")

    # Swish från B -> A på 355 kr kvittar saldot helt
    db_session.add(
        Settlement(
            date="2026-05-10",
            from_user="user_b",
            to_user="user_a",
            amount=Decimal("355.00"),
            note="Swish kvittning",
        )
    )
    db_session.commit()
    may_settled = calculate_monthly_reconciliation(db_session, 2026, 5)
    assert may_settled.pocket_ab_balance == Decimal("0.00")


def test_personal_expenses_and_settlement_crud(client, db_session):
    salary, housing, car, hobby = _make_base_categories(db_session)

    db_session.add_all(
        [
            Transaction(date="2026-04-25", amount=Decimal("40000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-28", amount=Decimal("30000.00"), category_id=housing.id, account="shared", split_type="50/50"),
            Transaction(date="2026-04-05", amount=Decimal("800.00"), category_id=hobby.id, account="user_a", split_type="100_a"),
            Transaction(date="2026-04-06", amount=Decimal("300.00"), category_id=hobby.id, account="shared", split_type="100_a"),
            Transaction(date="2026-04-10", amount=Decimal("1000.00"), category_id=car.id, account="user_b", split_type="50/50"),
        ]
    )
    db_session.commit()

    # Skapa, uppdatera och radera settlement via HTTP (full CRUD)
    create_resp = client.post(
        "/month/2026/4/settlements",
        data={
            "date": "2026-04-29",
            "from_user": "shared",
            "to_user": "user_a",
            "amount": "1500",
            "note": "Delöverföring",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303

    settlement = db_session.scalar(select(Settlement))
    assert settlement is not None

    update_resp = client.post(
        f"/month/2026/4/settlements/{settlement.id}",
        data={
            "date": "2026-04-29",
            "from_user": "shared",
            "to_user": "user_a",
            "amount": "2000",
            "note": "Uppdaterad delöverföring",
        },
        follow_redirects=False,
    )
    assert update_resp.status_code == 303
    db_session.refresh(settlement)
    assert settlement.amount == Decimal("2000.00")

    rec = calculate_monthly_reconciliation(db_session, 2026, 4)
    assert rec.allowance_per_person == Decimal("4500.00")
    assert rec.transfer_to_a == Decimal("4200.00")
    assert rec.transfer_to_b == Decimal("5500.00")
    assert rec.remaining_transfer_to_a == Decimal("2200.00")
    assert rec.reconciliation_check == Decimal("0.00")

    del_resp = client.post(
        f"/month/2026/4/settlements/{settlement.id}/delete",
        follow_redirects=False,
    )
    assert del_resp.status_code == 303
    assert db_session.get(Settlement, settlement.id) is None


def test_amortization_reduces_allowance_and_preserves_zero_reconciliation_check(db_session):
    salary, housing, _, _ = _make_base_categories(db_session)
    amort = Category(
        name="Amortering Bostadslån",
        type="amortization",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add(amort)
    db_session.flush()

    # Inkomst 50 000, Boende (utgift) 26 000, Amortering 4 000 -> kvar 20 000 -> fickpengar 10 000 vardera
    db_session.add_all(
        [
            Transaction(date="2026-06-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-06-28", amount=Decimal("26000.00"), category_id=housing.id, account="shared", split_type="50/50"),
            Transaction(date="2026-06-28", amount=Decimal("4000.00"), category_id=amort.id, account="shared", split_type="50/50"),
        ]
    )
    db_session.commit()

    rec = calculate_monthly_reconciliation(db_session, 2026, 6)
    assert rec.total_expenses == Decimal("26000.00")
    assert rec.amortizations_total == Decimal("4000.00")
    assert rec.allowance_per_person == Decimal("10000.00")
    assert rec.shared_account_bills == Decimal("30000.00")
    assert rec.reconciliation_check == Decimal("0.00")


def test_manual_budget_period_close_starts_next_period_and_routes_new_outlays(client, db_session):
    from app.services.insights import calculate_insights
    from app.services.periods import get_active_budget_period

    salary, housing, car, _ = _make_base_categories(db_session)

    # 1. December 2026 har befintliga räkningar t.o.m. 2026-12-23
    db_session.add_all(
        [
            Transaction(
                date="2026-12-22",
                amount=Decimal("50000.00"),
                category_id=salary.id,
                account="shared",
                split_type="50/50",
            ),
            Transaction(
                date="2026-12-23",
                amount=Decimal("30000.00"),
                category_id=housing.id,
                account="shared",
                split_type="50/50",
                note="Julräkningar",
            ),
        ]
    )
    db_session.commit()

    # 2. Användaren avslutar budgetperiod December 2026 den 2026-12-23
    close_resp = client.post(
        "/month/2026/12/close-period",
        data={"closed_date": "2026-12-23"},
        follow_redirects=False,
    )
    assert close_resp.status_code == 303
    assert close_resp.headers["location"] == "/month/2027/1?closed_from=2026-12"

    # Aktiv budgetperiod ska nu automatiskt vara Januari 2027!
    assert get_active_budget_period(db_session) == (2027, 1)

    # /month ska automatiskt skicka vidare till /month/2027/1
    redir = client.get("/month", follow_redirects=False)
    assert redir.status_code == 302
    assert redir.headers["location"] == "/month/2027/1"

    # Startsidan ska förvälja Januari 2027 som aktiv budgetperiod
    home = client.get("/")
    assert home.status_code == 200
    assert 'value="2027-01" selected' in home.text

    # 3. Nytt utlägg senare samma dag (2026-12-23) med formulärets valda aktiva period (2027-01)
    same_day_resp = client.post(
        "/transactions",
        headers={"HX-Request": "true"},
        data={
            "date": "2026-12-23",
            "amount": "800",
            "category_id": str(car.id),
            "account": "user_a",
            "split_type": "50/50",
            "budget_period": "2027-01",
            "note": "Julhandel efter stängning",
        },
    )
    assert same_day_resp.status_code == 200
    assert "Period: Jan 2027" in same_day_resp.text

    # 4. Nytt utlägg 2026-12-24 utan explicit budget_period -> härleds automatiskt till Januari 2027
    next_day_resp = client.post(
        "/transactions",
        data={
            "date": "2026-12-24",
            "amount": "1200",
            "category_id": str(car.id),
            "account": "shared",
            "split_type": "50/50",
            "note": "Julafton",
        },
        follow_redirects=False,
    )
    assert next_day_resp.status_code == 303

    # December 2026 ska fortfarande ha exakt 30 000 kr i utgifter (opåverkad!)
    dec_rec = calculate_monthly_reconciliation(db_session, 2026, 12)
    assert dec_rec.total_income == Decimal("50000.00")
    assert dec_rec.total_expenses == Decimal("30000.00")
    assert dec_rec.reconciliation_check == Decimal("0.00")

    # Januari 2027 ska ha båda nya utläggen (800 + 1200 = 2000 kr)
    jan_rec = calculate_monthly_reconciliation(db_session, 2027, 1)
    assert jan_rec.total_expenses == Decimal("2000.00")
    assert jan_rec.outlay_a == Decimal("800.00")

    # Insikter för Januari 2027 ska också inkludera de 2 000 kr (och inte December 2026)
    dec_ins = calculate_insights(db_session, period_type="month", year=2026, month=12)
    jan_ins = calculate_insights(db_session, period_type="month", year=2027, month=1)
    assert dec_ins.total_expenses == Decimal("30000.00")
    assert jan_ins.total_expenses == Decimal("2000.00")

    # Stängd vy visar "Avslutad" och "Återöppna period"
    dec_page = client.get("/month/2026/12")
    assert dec_page.status_code == 200
    assert "Avslutad 2026-12-23" in dec_page.text
    assert "Återöppna period" in dec_page.text

    # 5. Återöppna period fungerar (och behåller januari-transaktioner i januari)
    reopen_resp = client.post("/month/2026/12/reopen-period", follow_redirects=False)
    assert reopen_resp.status_code == 303
    assert reopen_resp.headers["location"] == "/month/2026/12?reopened=1"
    jan_after_reopen = calculate_monthly_reconciliation(db_session, 2027, 1)
    assert jan_after_reopen.total_expenses == Decimal("2000.00")


def test_reopen_budget_period_returns_active_when_next_period_is_empty(client, db_session):
    from app.services.periods import get_active_budget_period

    client.post(
        "/month/2026/12/close-period",
        data={"closed_date": "2026-12-23"},
        follow_redirects=False,
    )
    assert get_active_budget_period(db_session) == (2027, 1)

    client.post("/month/2026/12/reopen-period", follow_redirects=False)
    assert get_active_budget_period(db_session) == (2026, 12)


def test_settle_private_outlay_checkbox_updates_transfers_and_keeps_zero_check(client, db_session):
    salary, housing, car, _ = _make_base_categories(db_session)
    pocket = Category(
        name="Fickpengar utlägg",
        type="expense",
        cadence="variable",
        group_name="Fickpengar",
        default_account="user_a",
        default_split="pocket_50/50",
    )
    db_session.add(pocket)
    db_session.flush()

    outlay_tx = Transaction(
        date="2026-08-10",
        amount=Decimal("1250.00"),
        category_id=car.id,
        account="user_a",
        split_type="50/50",
        note="Bilservice utlägg",
    )
    pocket_tx = Transaction(
        date="2026-08-12",
        amount=Decimal("300.00"),
        category_id=pocket.id,
        account="user_a",
        split_type="pocket_50/50",
        note="Pizza",
    )
    db_session.add_all(
        [
            Transaction(
                date="2026-08-25",
                amount=Decimal("50000.00"),
                category_id=salary.id,
                account="shared",
                split_type="50/50",
            ),
            Transaction(
                date="2026-08-28",
                amount=Decimal("30000.00"),
                category_id=housing.id,
                account="shared",
                split_type="50/50",
            ),
            outlay_tx,
            pocket_tx,
        ]
    )
    db_session.commit()

    # Före kvittning:
    # Utgifter = 31 250 -> kvar 18 750 -> fickpengar 9 375 vardera
    # Överföring till A = 9 375 + 1 250 = 10 625 kr
    # Privat fickpengsskuld B -> A = 150 kr
    before = calculate_monthly_reconciliation(db_session, 2026, 8)
    assert before.allowance_per_person == Decimal("9375.00")
    assert before.outlay_a == Decimal("1250.00")
    assert before.settled_outlay_a == Decimal("0.00")
    assert before.transfer_to_a == Decimal("10625.00")
    assert before.pocket_ab_balance == Decimal("150.00")
    assert before.reconciliation_check == Decimal("0.00")

    # Månadsvyn visar checkboxen för utlägget
    month_html = client.get("/month/2026/8")
    assert month_html.status_code == 200
    assert f"/transactions/{outlay_tx.id}/toggle-reimbursed?source=month" in month_html.text

    # Användaren bockar av hushållsutlägget (1 250 kr) som kvittat/överfört från gemensamt konto
    toggle_outlay = client.post(
        f"/transactions/{outlay_tx.id}/toggle-reimbursed?source=month",
        headers={"HX-Request": "true"},
    )
    assert toggle_outlay.status_code == 200
    assert toggle_outlay.headers.get("HX-Refresh") == "true"

    # Efter kvittning av hushållsutlägg:
    # Totala utgifter och fickpengar oförändrade (9 375 kr), men outlay_a = 0 och transfer_to_a = 9 375 kr!
    after_outlay = calculate_monthly_reconciliation(db_session, 2026, 8)
    assert after_outlay.total_expenses == Decimal("31250.00")
    assert after_outlay.allowance_per_person == Decimal("9375.00")
    assert after_outlay.outlay_a == Decimal("0.00")
    assert after_outlay.settled_outlay_a == Decimal("1250.00")
    assert after_outlay.transfer_to_a == Decimal("9375.00")
    assert after_outlay.transfer_to_b == Decimal("9375.00")
    assert after_outlay.shared_account_bills == Decimal("31250.00")
    assert after_outlay.reconciliation_check == Decimal("0.00")

    # Månadsvyn visar nu "Redan kvittade utlägg: 1 250 kr" och "Kvittad ✓"
    month_after = client.get("/month/2026/8")
    assert "Redan kvittade utlägg: 1 250 kr" in month_after.text
    assert "Kvittad ✓" in month_after.text

    # Bocka även av fickpengsutlägget via startsidan (source=home -> returnerar uppdaterad rad + OOB summary)
    toggle_pocket = client.post(
        f"/transactions/{pocket_tx.id}/toggle-reimbursed?source=home",
        headers={"HX-Request": "true"},
    )
    assert toggle_pocket.status_code == 200
    assert "Kvittad ✓" in toggle_pocket.text
    assert "hx-swap-oob" in toggle_pocket.text

    after_pocket = calculate_monthly_reconciliation(db_session, 2026, 8)
    assert after_pocket.pocket_ab_balance == Decimal("0.00")
    assert after_pocket.reconciliation_check == Decimal("0.00")

