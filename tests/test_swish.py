from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Category, Transaction
from app.services.swish import build_swish_url, normalize_swish_phone


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("070-123 45 67", "46701234567"),
        ("0701234567", "46701234567"),
        ("+46 70 123 45 67", "46701234567"),
        ("+46 (0)70-123 45 67", "46701234567"),
        ("0046 70 123 45 67", "46701234567"),
        ("46701234567", "46701234567"),
        ("123 456 78 90", "1234567890"),
        ("", ""),
        ("   ", ""),
        ("123", ""),
        (None, ""),
    ],
)
def test_normalize_swish_phone(raw: str | None, expected: str) -> None:
    assert normalize_swish_phone(raw) == expected


def test_build_swish_url_formats_amount_and_message() -> None:
    url = build_swish_url("070-123 45 67", Decimal("192.00"), "Fickpengar December 2026")
    assert url == (
        "https://app.swish.nu/1/p/sw/"
        "?sw=46701234567&amt=192&cur=SEK&msg=Fickpengar%20December%202026"
    )

    url_ore = build_swish_url("+46701234567", Decimal("192.50"), "Kvittning")
    assert url_ore == (
        "https://app.swish.nu/1/p/sw/"
        "?sw=46701234567&amt=192.50&cur=SEK&msg=Kvittning"
    )


def test_build_swish_url_truncates_message_to_50_chars() -> None:
    long_msg = "A" * 80
    url = build_swish_url("0701234567", Decimal("50"), long_msg)
    assert url is not None
    assert f"msg={'A' * 50}" in url
    assert f"msg={'A' * 51}" not in url


def test_build_swish_url_returns_none_for_missing_phone_or_non_positive_amount() -> None:
    assert build_swish_url("", Decimal("192")) is None
    assert build_swish_url("0701234567", Decimal("0")) is None
    assert build_swish_url("0701234567", Decimal("-10")) is None


def _seed_pocket_expense(
    db: Session,
    *,
    account: str,
    amount: Decimal,
    tx_date: str = "2026-12-10",
) -> None:
    cat = Category(
        name="Nöje",
        group_name="Övrigt",
        type="expense",
        cadence="variable",
        default_split="pocket_50/50",
        default_account=account,
    )
    db.add(cat)
    db.flush()
    db.add(
        Transaction(
            date=tx_date,
            category_id=cat.id,
            amount=amount,
            account=account,
            split_type="pocket_50/50",
            budget_year=2026,
            budget_month=12,
        )
    )
    db.commit()


def test_monthly_page_renders_swish_button_and_confirm_flow_when_phone_configured(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Anna (user_b) lägger ut 384 kr på pocket_50/50 -> Mattias (user_a) är skyldig Anna 192 kr
    _seed_pocket_expense(db_session, account="user_b", amount=Decimal("384.00"))

    custom_settings = Settings(
        user_a_name="Mattias",
        user_b_name="Anna",
        user_a_swish_phone="070-111 22 33",
        user_b_swish_phone="070-999 88 77",
    )
    monkeypatch.setattr("app.routes.monthly.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.web.get_settings", lambda: custom_settings)

    resp = client.get("/month/2026/12")
    assert resp.status_code == 200
    html = resp.text

    assert "Mattias är skyldig Anna" in html
    assert "Swisha Anna (192 kr)" in html
    assert (
        'href="https://app.swish.nu/1/p/sw/?sw=46709998877&amp;amt=192&amp;cur=SEK&amp;msg=Fickpengar%20December%202026"'
        in html
    )
    assert "Har 192 kr swishats till Anna?" in html
    assert "Ja, markera som swishad" in html
    assert "Avbryt" in html
    assert 'name="from_user" value="user_a"' in html
    assert 'name="to_user" value="user_b"' in html
    assert 'name="amount" value="192"' in html


def test_monthly_page_uses_user_a_phone_when_user_b_owes_user_a(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Mattias (user_a) lägger ut 250 kr på pocket_50/50 -> Anna (user_b) är skyldig Mattias 125 kr
    _seed_pocket_expense(db_session, account="user_a", amount=Decimal("250.00"))

    custom_settings = Settings(
        user_a_name="Mattias",
        user_b_name="Anna",
        user_a_swish_phone="+46 70 111 22 33",
        user_b_swish_phone="",
    )
    monkeypatch.setattr("app.routes.monthly.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.web.get_settings", lambda: custom_settings)

    resp = client.get("/month/2026/12")
    assert resp.status_code == 200
    html = resp.text

    assert "Anna är skyldig Mattias" in html
    assert "Swisha Mattias (125 kr)" in html
    assert "sw=46701112233&amp;amt=125" in html


def test_monthly_page_falls_back_to_plain_button_without_phone(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_pocket_expense(db_session, account="user_b", amount=Decimal("384.00"))

    custom_settings = Settings(
        user_a_name="Mattias",
        user_b_name="Anna",
        user_a_swish_phone="",
        user_b_swish_phone="",
    )
    monkeypatch.setattr("app.routes.monthly.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.web.get_settings", lambda: custom_settings)

    resp = client.get("/month/2026/12")
    assert resp.status_code == 200
    html = resp.text

    assert "Mattias är skyldig Anna" in html
    assert "Markera som Swishad (192 kr)" in html
    assert 'id="pocket-swish-launch"' not in html


def test_quick_expense_page_shows_pocket_debt_box_and_updates_oob_on_htmx(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    custom_settings = Settings(
        user_a_name="Mattias",
        user_b_name="Anna",
        user_a_swish_phone="070-111 22 33",
        user_b_swish_phone="070-999 88 77",
    )
    monkeypatch.setattr("app.routes.transactions.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.routes.monthly.get_settings", lambda: custom_settings)
    monkeypatch.setattr("app.web.get_settings", lambda: custom_settings)

    # Från början helt kvitt på Snabbutlägg
    initial = client.get("/")
    assert initial.status_code == 200
    assert "Skulder sinsemellan (ur fickpengar)" in initial.text
    assert "Helt kvitt!" in initial.text

    # Lägg till ett pocket_50/50-utlägg via HTMX -> boxen uppdateras via OOB
    htmx_resp = client.post(
        "/quick-expense",
        data={
            "description": "Biobiljetter",
            "amount": "384",
            "account": "user_b",
            "split_type": "pocket_50/50",
        },
        headers={"HX-Request": "true"},
    )
    assert htmx_resp.status_code == 200
    assert 'id="pocket-debt-card"' in htmx_resp.text
    assert 'hx-swap-oob="outerHTML"' in htmx_resp.text
    assert "Mattias är skyldig Anna" in htmx_resp.text
    assert "Swisha Anna (192 kr)" in htmx_resp.text
    assert "sw=46709998877&amp;amt=192" in htmx_resp.text
    assert 'name="redirect_to" value="/"' in htmx_resp.text

    # Ladda om Snabbutlägg -> visar skulden och Swish-knappen
    after_get = client.get("/")
    assert after_get.status_code == 200
    assert "Swisha Anna (192 kr)" in after_get.text
    assert "Har 192 kr swishats till Anna?" in after_get.text

    # Bekräfta kvittning med redirect_to="/" -> redirectar tillbaka till / och nollar skulden
    from datetime import date

    today = date.today()
    settle_resp = client.post(
        f"/month/{today.year}/{today.month}/settlements",
        data={
            "date": today.isoformat(),
            "from_user": "user_a",
            "to_user": "user_b",
            "amount": "192",
            "note": "Swish kvittning fickpengar",
            "redirect_to": "/",
        },
        follow_redirects=False,
    )
    assert settle_resp.status_code == 303
    assert settle_resp.headers["location"] == "/"

    settled_home = client.get("/")
    assert settled_home.status_code == 200
    assert "Helt kvitt!" in settled_home.text


def test_create_settlement_ignores_unsafe_redirect_to(
    client: TestClient,
    db_session: Session,
) -> None:
    resp = client.post(
        "/month/2026/12/settlements",
        data={
            "date": "2026-12-27",
            "from_user": "user_a",
            "to_user": "user_b",
            "amount": "100",
            "note": "Test",
            "redirect_to": "//evil.example/phish",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/month/2026/12"
