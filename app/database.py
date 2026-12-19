from __future__ import annotations

from collections.abc import Generator
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import Base, Category, FormulaField, FormulaTerm


def _ensure_sqlite_dir(database_url: str) -> None:
    if database_url.startswith("sqlite:///") and not database_url.endswith(":memory:"):
        raw_path = database_url.removeprefix("sqlite:///")
        db_path = Path(raw_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_url
    _ensure_sqlite_dir(url)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args, future=True)

    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON;")
            if ":memory:" not in url:
                cursor.execute("PRAGMA journal_mode = WAL;")
            cursor.close()

    return engine


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


DEFAULT_CATEGORIES: list[dict] = [
    {
        "name": "Lön",
        "type": "income",
        "cadence": "fixed",
        "group_name": "Inkomst",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Barnbidrag / Övrig inkomst",
        "type": "income",
        "cadence": "fixed",
        "group_name": "Inkomst",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Boende / Avgift",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Boende",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "El",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Drift",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Bredband & TV",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Drift",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Hemförsäkring",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Drift",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Mat & Dagligvaror",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Hushåll",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Bil & Bränsle",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Bil",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Gemensamt sparande",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Sparande",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Amortering",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Boende",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Ränta",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Boende",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Övriga utgifter",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Övrigt",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
]


def seed_defaults(session: Session) -> None:
    existing = session.scalar(select(Category.id).limit(1))
    if existing is not None:
        return

    for cat_data in DEFAULT_CATEGORIES:
        session.add(Category(**cat_data))

    existing_formula = session.scalar(select(FormulaField.id).limit(1))
    if existing_formula is None:
        netto = FormulaField(
            name="Netto efter drift",
            description="Totala inkomster minus gruppen Drift",
            divisor=Decimal("1.0000"),
            show_on_month=True,
            sort_order=1,
        )
        session.add(netto)
        session.flush()
        session.add_all(
            [
                FormulaTerm(
                    formula_field_id=netto.id,
                    operator="+",
                    source_type="filter",
                    filter_type="income",
                    sort_order=1,
                ),
                FormulaTerm(
                    formula_field_id=netto.id,
                    operator="-",
                    source_type="group",
                    target_group_name="Drift",
                    sort_order=2,
                ),
            ]
        )

    session.commit()


def init_db(target_engine: Engine | None = None, *, seed: bool = True) -> None:
    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)
    if seed:
        with Session(eng) as session:
            seed_defaults(session)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
