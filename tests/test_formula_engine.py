from __future__ import annotations

from decimal import Decimal

import pytest

from app.models import Category, FormulaField, Transaction
from app.services.formula_engine import (
    CircularReferenceError,
    add_formula_term,
    evaluate_formula,
)


def test_ac4_netto_efter_drift_and_month_view(client, db_session):
    salary = Category(
        name="Lön",
        type="income",
        cadence="fixed",
        group_name="Inkomst",
        default_account="shared",
        default_split="50/50",
    )
    el = Category(
        name="El",
        type="expense",
        cadence="fixed",
        group_name="Drift",
        default_account="shared",
        default_split="50/50",
    )
    internet = Category(
        name="Bredband",
        type="expense",
        cadence="fixed",
        group_name="Drift",
        default_account="shared",
        default_split="50/50",
    )
    food = Category(
        name="Mat",
        type="expense",
        cadence="variable",
        group_name="Hushåll",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add_all([salary, el, internet, food])
    db_session.flush()

    db_session.add_all(
        [
            Transaction(date="2026-05-25", amount=Decimal("60000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-05-10", amount=Decimal("2400.00"), category_id=el.id, account="shared", split_type="50/50"),
            Transaction(date="2026-05-12", amount=Decimal("600.00"), category_id=internet.id, account="shared", split_type="50/50"),
            Transaction(date="2026-05-15", amount=Decimal("5000.00"), category_id=food.id, account="shared", split_type="50/50"),
        ]
    )

    netto = FormulaField(name="Netto efter drift", divisor=Decimal("1.0"), show_on_month=True)
    db_session.add(netto)
    db_session.commit()

    add_formula_term(db_session, formula_field_id=netto.id, operator="+", source_type="filter", filter_type="income")
    add_formula_term(db_session, formula_field_id=netto.id, operator="-", source_type="group", target_group_name="Drift")

    val = evaluate_formula(db_session, netto.id, "2026-05-01", "2026-05-31")
    assert val == Decimal("57000.00")

    # Ska synas på månadsvyn
    resp = client.get("/month/2026/5")
    assert resp.status_code == 200
    assert "Netto efter drift" in resp.text
    assert "57 000 kr" in resp.text


def test_chained_formulas_constant_category_and_divisor(db_session):
    salary = Category(
        name="Lön",
        type="income",
        cadence="fixed",
        group_name="Inkomst",
        default_account="shared",
        default_split="50/50",
    )
    rent = Category(
        name="Hyra",
        type="expense",
        cadence="fixed",
        group_name="Boende",
        default_account="shared",
        default_split="50/50",
    )
    db_session.add_all([salary, rent])
    db_session.flush()

    db_session.add_all(
        [
            Transaction(date="2026-05-25", amount=Decimal("50000.00"), category_id=salary.id, account="shared", split_type="50/50"),
            Transaction(date="2026-05-28", amount=Decimal("14000.00"), category_id=rent.id, account="shared", split_type="50/50"),
        ]
    )

    base = FormulaField(name="Kvar efter hyra och fast spar", divisor=Decimal("1.0"))
    per_person = FormulaField(name="Per person", divisor=Decimal("2.0"))
    db_session.add_all([base, per_person])
    db_session.commit()

    add_formula_term(db_session, formula_field_id=base.id, operator="+", source_type="category", target_category_id=salary.id)
    add_formula_term(db_session, formula_field_id=base.id, operator="-", source_type="category", target_category_id=rent.id)
    add_formula_term(db_session, formula_field_id=base.id, operator="-", source_type="constant", constant_value=Decimal("6000.00"))

    add_formula_term(db_session, formula_field_id=per_person.id, operator="+", source_type="formula", target_formula_id=base.id)

    assert evaluate_formula(db_session, base.id, "2026-05-01", "2026-05-31") == Decimal("30000.00")
    assert evaluate_formula(db_session, per_person.id, "2026-05-01", "2026-05-31") == Decimal("15000.00")


def test_ac4_cycle_detection_rejects_direct_and_indirect_cycles(client, db_session):
    fx = FormulaField(name="Formel X", divisor=Decimal("1.0"))
    fy = FormulaField(name="Formel Y", divisor=Decimal("1.0"))
    fz = FormulaField(name="Formel Z", divisor=Decimal("1.0"))
    db_session.add_all([fx, fy, fz])
    db_session.commit()

    # Direkt självreferens X -> X
    with pytest.raises(CircularReferenceError):
        add_formula_term(
            db_session,
            formula_field_id=fx.id,
            operator="+",
            source_type="formula",
            target_formula_id=fx.id,
        )

    # Giltig kedja X -> Y -> Z
    add_formula_term(db_session, formula_field_id=fx.id, operator="+", source_type="formula", target_formula_id=fy.id)
    add_formula_term(db_session, formula_field_id=fy.id, operator="+", source_type="formula", target_formula_id=fz.id)

    # Cirkelreferens Y -> X (2-nods) och Z -> X (3-nods) ska blockeras
    with pytest.raises(CircularReferenceError):
        add_formula_term(db_session, formula_field_id=fy.id, operator="+", source_type="formula", target_formula_id=fx.id)

    with pytest.raises(CircularReferenceError):
        add_formula_term(db_session, formula_field_id=fz.id, operator="+", source_type="formula", target_formula_id=fx.id)

    # HTTP-routen ska också avvisa med tydligt felmeddelande
    resp = client.post(
        f"/formulas/{fz.id}/terms",
        headers={"Accept": "application/json"},
        data={
            "operator": "+",
            "source_type": "formula",
            "target_formula_id": str(fx.id),
        },
    )
    assert resp.status_code == 400
    assert "Cirkelreferens" in resp.json()["detail"]
