from __future__ import annotations

from decimal import Decimal

from app.models import Category, Settlement, Transaction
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


def test_ac3_transfer_to_user_a_adds_private_outlays_to_allowance(db_session):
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
    # Direkt nettoskuld mellan A och B: halva A:s utlägg = 625 kr (B -> A)
    assert rec.net_ab_balance == Decimal("625.00")

    # Även med explicit fickpeng-override ska 4 000 + 1 250 = 5 250 kr gälla
    rec_override = calculate_monthly_reconciliation(
        db_session, 2026, 3, allowance_override=Decimal("4000.00")
    )
    assert rec_override.transfer_to_a == Decimal("5250.00")


def test_personal_expenses_and_settlements(db_session):
    salary, housing, car, hobby = _make_base_categories(db_session)

    db_session.add_all(
        [
            Transaction(
                date="2026-04-25",
                amount=Decimal("40000.00"),
                category_id=salary.id,
                account="shared",
                split_type="50/50",
            ),
            Transaction(
                date="2026-04-28",
                amount=Decimal("30000.00"),
                category_id=housing.id,
                account="shared",
                split_type="50/50",
            ),
            # A:s privata köp från A:s egna konto -> ska INTE påverka överföringen
            Transaction(
                date="2026-04-05",
                amount=Decimal("800.00"),
                category_id=hobby.id,
                account="user_a",
                split_type="100_a",
            ),
            # A:s privata köp draget från gemensamt konto -> minskar överföringen till A med 300 kr
            Transaction(
                date="2026-04-06",
                amount=Decimal("300.00"),
                category_id=hobby.id,
                account="shared",
                split_type="100_a",
            ),
            # B betalar 1 000 kr gemensamt utlägg
            Transaction(
                date="2026-04-10",
                amount=Decimal("1000.00"),
                category_id=car.id,
                account="user_b",
                split_type="50/50",
            ),
            # Reglering från shared -> user_a på 2 000 kr
            Settlement(
                date="2026-04-29",
                from_user="shared",
                to_user="user_a",
                amount=Decimal("2000.00"),
                note="Delöverföring",
            ),
            # Swish reglering A -> B på 500 kr
            Settlement(
                date="2026-04-30",
                from_user="user_a",
                to_user="user_b",
                amount=Decimal("500.00"),
                note="Swish avstämning",
            ),
        ]
    )
    db_session.commit()

    rec = calculate_monthly_reconciliation(db_session, 2026, 4)
    # Gemensamma utgifter = 30 000 + 1 000 = 31 000 -> överskott = 9 000 -> fickpengar = 4 500 kr
    assert rec.allowance_per_person == Decimal("4500.00")
    assert rec.transfer_to_a == Decimal("4200.00")  # 4500 - 300
    assert rec.transfer_to_b == Decimal("5500.00")  # 4500 + 1000
    assert rec.remaining_transfer_to_a == Decimal("2200.00")  # 4200 - 2000
    # B lade ut 1000 (A skyldig 500), A swishade B 500 -> nettoskuld 0 kr!
    assert rec.net_ab_balance == Decimal("0.00")
