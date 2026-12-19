from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from app.database import create_db_engine, init_db


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_pwa_manifest_and_icon(client):
    resp = client.get("/static/manifest.json")
    assert resp.status_code == 200
    data = resp.json()
    assert data["display"] == "standalone"
    assert data["start_url"] == "/"

    icon_resp = client.get("/static/icons/icon.svg")
    assert icon_resp.status_code == 200


def test_user_selector_cookie(client):
    resp = client.post(
        "/set-user",
        data={"user": "user_b", "next_url": "/categories"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/categories"
    assert resp.cookies.get("active_user") == "user_b"


def test_sqlite_wal_mode_and_seed(tmp_path: Path):
    db_file = tmp_path / "test_economy.db"
    eng = create_db_engine(f"sqlite:///{db_file}")
    init_db(eng, seed=True)
    with eng.connect() as conn:
        mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
        fk = conn.execute(text("PRAGMA foreign_keys;")).scalar()
        cat_count = conn.execute(text("SELECT COUNT(*) FROM categories;")).scalar()
    eng.dispose()

    assert mode.lower() == "wal"
    assert fk == 1
    assert cat_count >= 10
