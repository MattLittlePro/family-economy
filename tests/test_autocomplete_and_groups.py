from __future__ import annotations

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.database import DEFAULT_GROUP_NAME, create_db_engine, init_db, seed_defaults
from app.models import BudgetEnvelope, Category, CategoryGroup, DescriptionCategoryRule, Transaction
from app.services.autocomplete import list_description_suggestions


def test_fresh_db_seeds_starter_mappings_and_groups(tmp_path) -> None:
    db_file = tmp_path / "starter_mappings.db"
    eng = create_db_engine(f"sqlite:///{db_file}")
    init_db(eng, seed=True)
    SL = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with SL() as session:
        suggestions = {
            item["description"]: (item["category_name"], item["group_name"])
            for item in list_description_suggestions(session)
        }
        assert suggestions["Bensin"] == ("Drivmedel", "Bil")
        assert suggestions["Hundvakt"] == ("Husdjur", "Husdjur")
        assert suggestions["Ica"] == ("Mat", "Mat")
        assert suggestions["Mat"] == ("Mat", "Mat")
        assert suggestions["Willys"] == ("Mat", "Mat")

        group_names = set(session.scalars(select(CategoryGroup.name)).all())
        assert {"Bil", "Husdjur", "Mat", DEFAULT_GROUP_NAME}.issubset(group_names)

    eng.dispose()


def test_quick_expense_autocomplete_starter_and_learning_flow(
    client: TestClient,
    db_session: Session,
) -> None:
    # Seedar standardkategorier + startkopplingar
    seed_defaults(db_session)

    # 1. Startsidan och JSON-endpointen exponerar startkopplingarna
    home = client.get("/")
    assert home.status_code == 200
    assert 'id="quick-description-suggestions"' in home.text
    assert 'id="quick-category-badge"' in home.text

    sugg_resp = client.get("/quick-expense/suggestions")
    assert sugg_resp.status_code == 200
    by_key = {s["normalized_key"]: s for s in sugg_resp.json()}
    assert by_key["bensin"]["category_name"] == "Drivmedel"
    assert by_key["bensin"]["group_name"] == "Bil"
    assert by_key["hundvakt"]["category_name"] == "Husdjur"
    assert by_key["ica"]["category_name"] == "Mat"
    assert by_key["willys"]["category_name"] == "Mat"

    # 2. Snabbutlägg med "Bensin" (utan explicit category_id) kopplas automatiskt till Drivmedel
    resp_bensin = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Bensin",
            "amount": "650",
            "account": "user_a",
            "split_type": "50/50",
        },
    )
    assert resp_bensin.status_code == 200
    assert "Drivmedel" in resp_bensin.text

    tx_bensin = db_session.scalar(select(Transaction).where(Transaction.note == "Bensin"))
    assert tx_bensin is not None
    assert tx_bensin.category.name == "Drivmedel"
    assert tx_bensin.category.group_name == "Bil"

    # 3. Första-ord-matchning: "Ica Maxi" kopplas automatiskt till Mat
    resp_ica = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Ica Maxi",
            "amount": "420",
            "account": "shared",
            "split_type": "50/50",
        },
    )
    assert resp_ica.status_code == 200
    tx_ica = db_session.scalar(select(Transaction).where(Transaction.note == "Ica Maxi"))
    assert tx_ica is not None
    assert tx_ica.category.name == "Mat"

    # 4. Manuell ändring av kategori för "Bensin" lär om till senast valda kategori
    other_cat = db_session.scalar(select(Category).where(Category.name == "Jobbutlägg (ersätts)"))
    assert other_cat is not None

    resp_override = client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Bensin",
            "amount": "500",
            "account": "user_a",
            "split_type": "reimbursable",
            "category_id": str(other_cat.id),
        },
    )
    assert resp_override.status_code == 200

    sugg_after = {
        s["normalized_key"]: s for s in client.get("/quick-expense/suggestions").json()
    }
    assert sugg_after["bensin"]["category_name"] == "Jobbutlägg (ersätts)"

    # 5. Ny beskrivning med vald kategori lärs in direkt
    mat_cat = db_session.scalar(select(Category).where(Category.name == "Mat"))
    assert mat_cat is not None
    client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Lidl",
            "amount": "215",
            "account": "user_b",
            "split_type": "50/50",
            "category_id": str(mat_cat.id),
        },
    )
    sugg_lidl = {
        s["normalized_key"]: s for s in client.get("/quick-expense/suggestions").json()
    }
    assert sugg_lidl["lidl"]["description"] == "Lidl"
    assert sugg_lidl["lidl"]["category_name"] == "Mat"

    # 6. Att spara med "Ej specificerat" skriver inte över en inlärd specifik regel
    unspec = db_session.scalar(select(Category).where(Category.name == "Ej specificerat"))
    assert unspec is not None
    client.post(
        "/quick-expense",
        headers={"HX-Request": "true"},
        data={
            "description": "Lidl",
            "amount": "50",
            "account": "user_a",
            "split_type": "50/50",
            "category_id": str(unspec.id),
        },
    )
    rule_lidl = db_session.scalar(
        select(DescriptionCategoryRule).where(DescriptionCategoryRule.normalized_key == "lidl")
    )
    assert rule_lidl is not None
    assert rule_lidl.category_id == mat_cat.id


def test_group_crud_rename_cascade_and_delete_fallback_to_ovrigt(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_defaults(db_session)

    # 1. Visa grupper på /categories
    page = client.get("/categories")
    assert page.status_code == 200
    assert "Grupper" in page.text
    assert "Standardgrupp" in page.text

    # 2. Skapa en ny grupp
    create_resp = client.post(
        "/categories/groups",
        data={"name": "Resor"},
        follow_redirects=False,
    )
    assert create_resp.status_code == 303
    resor = db_session.scalar(select(CategoryGroup).where(CategoryGroup.name == "Resor"))
    assert resor is not None

    # Dubblett (skiftlägesokänslig) avvisas
    dup_resp = client.post(
        "/categories/groups",
        data={"name": "resor"},
        follow_redirects=False,
    )
    assert dup_resp.status_code == 303
    assert "error=" in dup_resp.headers["location"]

    # 3. Byt namn på grupp med kopplade kategorier och kuvert -> kaskaduppdaterar
    drift_grp = db_session.scalar(select(CategoryGroup).where(CategoryGroup.name == "Drift"))
    assert drift_grp is not None
    rename_resp = client.post(
        f"/categories/groups/{drift_grp.id}",
        data={"name": "Husdrift"},
        follow_redirects=False,
    )
    assert rename_resp.status_code == 303

    el_cat = db_session.scalar(select(Category).where(Category.name == "El"))
    assert el_cat is not None
    assert el_cat.group_name == "Husdrift"
    drift_env = db_session.scalar(
        select(BudgetEnvelope).where(BudgetEnvelope.name == "Driftskostnadskonto")
    )
    assert drift_env is not None
    assert drift_env.group_name == "Husdrift"

    # 4. Ta bort en grupp som har kategorier ("Bil") -> kategorierna flyttas till "Övrigt"
    bil_grp = db_session.scalar(select(CategoryGroup).where(CategoryGroup.name == "Bil"))
    assert bil_grp is not None
    del_resp = client.post(
        f"/categories/groups/{bil_grp.id}/delete",
        follow_redirects=False,
    )
    assert del_resp.status_code == 303
    assert db_session.scalar(select(CategoryGroup).where(CategoryGroup.name == "Bil")) is None

    drivmedel = db_session.scalar(select(Category).where(Category.name == "Drivmedel"))
    assert drivmedel is not None
    assert drivmedel.group_name == DEFAULT_GROUP_NAME

    # Ny GET /categories ska inte återskapa borttagna gruppen "Bil"
    page_after = client.get("/categories")
    assert page_after.status_code == 200
    assert db_session.scalar(select(CategoryGroup).where(CategoryGroup.name == "Bil")) is None

    # 5. Standardgruppen "Övrigt" kan varken byta namn eller tas bort
    ovrigt = db_session.scalar(
        select(CategoryGroup).where(CategoryGroup.name == DEFAULT_GROUP_NAME)
    )
    assert ovrigt is not None

    del_default = client.post(
        f"/categories/groups/{ovrigt.id}/delete",
        follow_redirects=False,
    )
    assert del_default.status_code == 303
    assert "error=" in del_default.headers["location"]
    assert db_session.get(CategoryGroup, ovrigt.id) is not None

    rename_default = client.post(
        f"/categories/groups/{ovrigt.id}",
        data={"name": "Annat"},
        follow_redirects=False,
    )
    assert rename_default.status_code == 303
    assert "error=" in rename_default.headers["location"]
    assert db_session.get(CategoryGroup, ovrigt.id).name == DEFAULT_GROUP_NAME


def test_editing_transaction_category_updates_learned_rule(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_defaults(db_session)
    unspec = db_session.scalar(select(Category).where(Category.name == "Ej specificerat"))
    husdjur = db_session.scalar(select(Category).where(Category.name == "Husdjur"))
    assert unspec is not None and husdjur is not None

    tx = Transaction(
        date="2026-12-20",
        amount=Decimal("299.00"),
        category_id=unspec.id,
        account="user_a",
        split_type="50/50",
        note="Arken Zoo",
        budget_year=2026,
        budget_month=12,
    )
    db_session.add(tx)
    db_session.commit()

    resp = client.post(
        f"/transactions/{tx.id}",
        data={
            "date": "2026-12-20",
            "amount": "299",
            "category_id": str(husdjur.id),
            "account": "user_a",
            "split_type": "50/50",
            "note": "Arken Zoo",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303

    sugg = {s["normalized_key"]: s for s in client.get("/quick-expense/suggestions").json()}
    assert sugg["arken zoo"]["category_name"] == "Husdjur"
    assert sugg["arken zoo"]["group_name"] == "Husdjur"
