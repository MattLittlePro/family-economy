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
