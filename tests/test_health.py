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


def test_dark_mode_toggle_and_persistence_config(client):
    for path in ("/", "/month", "/categories", "/loans", "/insights"):
        resp = client.get(path)
        assert resp.status_code == 200, f"Failed to load {path}"
        html = resp.text
        assert 'id="theme-toggle"' in html
        assert "darkMode: 'class'" in html
        assert "fe_theme" in html
        assert "prefers-color-scheme" not in html
        assert "dark:bg-slate-950" in html

    assert client.get("/register").status_code == 404

    insights_html = client.get("/insights").text
    assert "fe:themechange" in insights_html

