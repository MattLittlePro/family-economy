from __future__ import annotations

from collections.abc import Generator
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import Base, BudgetEnvelope, Category, CategoryGroup, DescriptionCategoryRule

DEFAULT_GROUP_NAME = "Övrigt"

STARTER_GROUPS: tuple[str, ...] = (
    "Inkomst",
    "Boende",
    "Drift",
    "Bil",
    "Hushåll",
    "Mat",
    "Husdjur",
    "Sparande",
    "Fickpengar",
    "Utlägg",
    DEFAULT_GROUP_NAME,
)

# Startkopplingar: (visningsbeskrivning, prioriterade kategorinamn att koppla till)
STARTER_DESCRIPTION_MAPPINGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Bensin", ("Drivmedel", "Bil & Bränsle", "Bensin")),
    ("Hundvakt", ("Husdjur",)),
    ("Ica", ("Mat", "Mat & Dagligvaror")),
    ("Mat", ("Mat", "Mat & Dagligvaror")),
    ("Willys", ("Mat", "Mat & Dagligvaror")),
)

UNSPECIFIED_CATEGORY_NAME = "Ej specificerat"
UNSPECIFIED_CATEGORY_DEFAULTS: dict = {
    "name": UNSPECIFIED_CATEGORY_NAME,
    "type": "expense",
    "cadence": "variable",
    "group_name": DEFAULT_GROUP_NAME,
    "default_account": "shared",
    "default_split": "50/50",
    "default_amount": None,
}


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
        "cadence": "variable",
        "group_name": "Drift",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Vatten & Renhållning",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Drift",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Bredband & TV",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Boende",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Hemförsäkring",
        "type": "expense",
        "cadence": "fixed",
        "group_name": "Boende",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Mat",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Mat",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Drivmedel",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Bil",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Husdjur",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Husdjur",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Buffert",
        "type": "allocation",
        "cadence": "fixed",
        "group_name": "Sparande",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Gemensamt sparande",
        "type": "allocation",
        "cadence": "fixed",
        "group_name": "Sparande",
        "default_account": "shared",
        "default_split": "50/50",
        "default_amount": None,
    },
    {
        "name": "Amortering",
        "type": "amortization",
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
    dict(UNSPECIFIED_CATEGORY_DEFAULTS),
    {
        "name": "Gemensamt ur fickpengar",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Fickpengar",
        "default_account": "user_a",
        "default_split": "pocket_50/50",
        "default_amount": None,
    },
    {
        "name": "Jobbutlägg (ersätts)",
        "type": "expense",
        "cadence": "variable",
        "group_name": "Utlägg",
        "default_account": "user_a",
        "default_split": "reimbursable",
        "default_amount": None,
    },
]


def _run_sqlite_table_rebuild(eng: Engine, statements: list[str]) -> None:
    """Kör SQLite-tabellåterskapning säkert i autocommit-läge med PRAGMA foreign_keys=OFF."""
    raw_conn = eng.raw_connection()
    prev_isolation = getattr(raw_conn, "isolation_level", "")
    try:
        raw_conn.isolation_level = None
        cur = raw_conn.cursor()
        cur.execute("PRAGMA foreign_keys = OFF;")
        cur.execute("BEGIN;")
        for stmt in statements:
            cur.execute(stmt)
        cur.execute("COMMIT;")
        cur.execute("PRAGMA foreign_keys = ON;")
        cur.close()
    except Exception:
        try:
            raw_conn.execute("ROLLBACK;")
        except Exception:
            pass
        raise
    finally:
        try:
            raw_conn.isolation_level = prev_isolation
        except Exception:
            pass
        raw_conn.close()


def _migrate_sqlite_schema(eng: Engine) -> None:
    """Uppgraderar befintlig SQLite-databas idempotent utan att tappa data."""
    insp = inspect(eng)
    table_names = set(insp.get_table_names())

    # Rensa gamla borttagna formeltabeller så deras FK:er inte blockerar kategoriborttagning
    if "formula_terms" in table_names or "formula_fields" in table_names:
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS formula_terms"))
            conn.execute(text("DROP TABLE IF EXISTS formula_fields"))

    if "transactions" in table_names:
        existing_cols = {c["name"] for c in insp.get_columns("transactions")}
        with eng.begin() as conn:
            if "payment_method" not in existing_cols:
                conn.execute(text("ALTER TABLE transactions ADD COLUMN payment_method VARCHAR(24)"))
            if "is_reimbursed" not in existing_cols:
                conn.execute(
                    text("ALTER TABLE transactions ADD COLUMN is_reimbursed BOOLEAN NOT NULL DEFAULT 0")
                )
            if "budget_year" not in existing_cols:
                conn.execute(text("ALTER TABLE transactions ADD COLUMN budget_year INTEGER"))
            if "budget_month" not in existing_cols:
                conn.execute(text("ALTER TABLE transactions ADD COLUMN budget_month INTEGER"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_transactions_budget_period "
                    "ON transactions (budget_year, budget_month)"
                )
            )

        with eng.connect() as conn:
            tx_sql = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type='table' AND name='transactions'")
            ).scalar()
        if tx_sql and ("'pocket_50/50'" not in tx_sql or "'reimbursable'" not in tx_sql):
            _run_sqlite_table_rebuild(
                eng,
                [
                    """
                    CREATE TABLE transactions_new (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        date VARCHAR(10) NOT NULL,
                        amount NUMERIC(12, 2) NOT NULL,
                        category_id INTEGER NOT NULL,
                        account VARCHAR(16) NOT NULL,
                        split_type VARCHAR(16) NOT NULL,
                        payment_method VARCHAR(24),
                        is_reimbursed BOOLEAN NOT NULL DEFAULT 0,
                        note TEXT,
                        is_generated BOOLEAN NOT NULL DEFAULT 0,
                        budget_year INTEGER,
                        budget_month INTEGER,
                        created_at VARCHAR(32) NOT NULL,
                        CONSTRAINT ck_transactions_amount CHECK (amount >= 0),
                        CONSTRAINT ck_transactions_account CHECK (account IN ('shared', 'user_a', 'user_b')),
                        CONSTRAINT ck_transactions_split_type CHECK (split_type IN ('50/50', 'pocket_50/50', '100_a', '100_b', 'reimbursable')),
                        FOREIGN KEY(category_id) REFERENCES categories (id)
                    )
                    """,
                    """
                    INSERT INTO transactions_new
                        (id, date, amount, category_id, account, split_type, payment_method, is_reimbursed, note, is_generated, budget_year, budget_month, created_at)
                    SELECT id, date, amount, category_id, account, split_type, payment_method, is_reimbursed, note, is_generated, budget_year, budget_month, created_at
                    FROM transactions
                    """,
                    "DROP TABLE transactions;",
                    "ALTER TABLE transactions_new RENAME TO transactions;",
                    "CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions (date);",
                    "CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions (category_id);",
                    "CREATE INDEX IF NOT EXISTS idx_transactions_budget_period ON transactions (budget_year, budget_month);",
                ],
            )

    if "settlements" in table_names:
        settlement_cols = {c["name"] for c in insp.get_columns("settlements")}
        with eng.begin() as conn:
            if "budget_year" not in settlement_cols:
                conn.execute(text("ALTER TABLE settlements ADD COLUMN budget_year INTEGER"))
            if "budget_month" not in settlement_cols:
                conn.execute(text("ALTER TABLE settlements ADD COLUMN budget_month INTEGER"))

    if "loans" in table_names:
        loan_cols = {c["name"] for c in insp.get_columns("loans")}
        with eng.begin() as conn:
            if "monthly_amortization" not in loan_cols:
                conn.execute(text("ALTER TABLE loans ADD COLUMN monthly_amortization NUMERIC(12, 2)"))
            if "opening_amortized" not in loan_cols:
                conn.execute(
                    text("ALTER TABLE loans ADD COLUMN opening_amortized NUMERIC(12, 2) NOT NULL DEFAULT 0")
                )
            if "linked_category_id" not in loan_cols:
                conn.execute(
                    text(
                        "ALTER TABLE loans ADD COLUMN linked_category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL"
                    )
                )

    if "categories" in table_names:
        with eng.connect() as conn:
            create_sql = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type='table' AND name='categories'")
            ).scalar()
        required_tokens = ("'amortization'", "'allocation'", "'pocket_50/50'", "'reimbursable'")
        if create_sql and any(tok not in create_sql for tok in required_tokens):
            _run_sqlite_table_rebuild(
                eng,
                [
                    """
                    CREATE TABLE categories_new (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        name VARCHAR(120) NOT NULL UNIQUE,
                        type VARCHAR(16) NOT NULL,
                        cadence VARCHAR(16) NOT NULL,
                        group_name VARCHAR(80) NOT NULL,
                        default_account VARCHAR(16) NOT NULL,
                        default_split VARCHAR(16) NOT NULL,
                        default_amount NUMERIC(12, 2),
                        is_active BOOLEAN NOT NULL,
                        created_at VARCHAR(32) NOT NULL,
                        CONSTRAINT ck_categories_type CHECK (type IN ('income', 'expense', 'allocation', 'amortization')),
                        CONSTRAINT ck_categories_cadence CHECK (cadence IN ('fixed', 'variable')),
                        CONSTRAINT ck_categories_default_account CHECK (default_account IN ('shared', 'user_a', 'user_b')),
                        CONSTRAINT ck_categories_default_split CHECK (default_split IN ('50/50', 'pocket_50/50', '100_a', '100_b', 'reimbursable'))
                    )
                    """,
                    """
                    INSERT INTO categories_new
                        (id, name, type, cadence, group_name, default_account, default_split, default_amount, is_active, created_at)
                    SELECT id, name, type, cadence, group_name, default_account, default_split, default_amount, is_active, created_at
                    FROM categories
                    """,
                    "DROP TABLE categories;",
                    "ALTER TABLE categories_new RENAME TO categories;",
                ],
            )

    _fix_known_typos(eng, table_names)


def _fix_bolam_typo(value: str) -> str:
    if not value or "bolåm" not in value.lower():
        return value
    updated = value.replace("BOLÅM", "BOLÅN").replace("Bolåm", "Bolån")
    if updated.strip() == "bolåm":
        return updated.replace("bolåm", "Bolån")
    updated = updated.replace("– bolåm", "– Bolån").replace("- bolåm", "- Bolån")
    return updated.replace("bolåm", "bolån")


def _fix_known_typos(eng: Engine, table_names: set[str]) -> None:
    """Rättar stavfelet 'bolåm' -> 'Bolån' idempotent i befintlig databas."""
    with eng.begin() as conn:
        if "categories" in table_names:
            rows = conn.execute(text("SELECT id, name, group_name FROM categories")).fetchall()
            existing_names = {r[1] for r in rows}
            for cat_id, cat_name, group_name in rows:
                new_name = _fix_bolam_typo(cat_name)
                new_group = _fix_bolam_typo(group_name)
                if new_name != cat_name and new_name not in existing_names:
                    conn.execute(
                        text("UPDATE categories SET name = :new_name WHERE id = :id"),
                        {"new_name": new_name, "id": cat_id},
                    )
                    existing_names.discard(cat_name)
                    existing_names.add(new_name)
                if new_group != group_name:
                    conn.execute(
                        text("UPDATE categories SET group_name = :new_group WHERE id = :id"),
                        {"new_group": new_group, "id": cat_id},
                    )

        if "loans" in table_names:
            loan_rows = conn.execute(text("SELECT id, name FROM loans")).fetchall()
            existing_loan_names = {r[1] for r in loan_rows}
            for loan_id, loan_name in loan_rows:
                new_loan_name = _fix_bolam_typo(loan_name)
                if new_loan_name != loan_name and new_loan_name not in existing_loan_names:
                    conn.execute(
                        text("UPDATE loans SET name = :new_name WHERE id = :id"),
                        {"new_name": new_loan_name, "id": loan_id},
                    )
                    existing_loan_names.discard(loan_name)
                    existing_loan_names.add(new_loan_name)


def find_group_ci(session: Session, group_name: str) -> CategoryGroup | None:
    """Hittar en grupp skiftlägesokänsligt med korrekt stöd för svenska Å/Ä/Ö i SQLite."""
    target = (group_name or "").strip().lower()
    if not target:
        return None
    for grp in session.scalars(select(CategoryGroup)).all():
        if grp.name.strip().lower() == target:
            return grp
    return None


def ensure_group_exists(session: Session, group_name: str) -> CategoryGroup:
    """Säkerställer att angiven grupp finns i category_groups (skiftlägesokänsligt inkl. Å/Ä/Ö)."""
    cleaned = (group_name or "").strip() or DEFAULT_GROUP_NAME
    existing = find_group_ci(session, cleaned)
    if existing is not None:
        return existing

    grp = CategoryGroup(name=cleaned)
    session.add(grp)
    session.flush()
    return grp


def ensure_default_group(session: Session) -> CategoryGroup:
    """Säkerställer att standardgruppen 'Övrigt' alltid finns."""
    return ensure_group_exists(session, DEFAULT_GROUP_NAME)


def sync_category_groups(session: Session) -> None:
    """Initierar category_groups idempotent utan att återskapa raderade grupper."""
    has_any_groups = session.scalar(select(CategoryGroup.id).limit(1)) is not None

    ensure_default_group(session)
    if not has_any_groups:
        for grp_name in STARTER_GROUPS:
            ensure_group_exists(session, grp_name)

    used_names: set[str] = set()
    for grp_name in session.scalars(select(Category.group_name)).all():
        if grp_name and grp_name.strip():
            used_names.add(grp_name.strip())
    for grp_name in session.scalars(select(BudgetEnvelope.group_name)).all():
        if grp_name and grp_name.strip():
            used_names.add(grp_name.strip())

    for grp_name in sorted(used_names):
        ensure_group_exists(session, grp_name)


def seed_starter_description_rules(session: Session) -> None:
    """Skapar startkopplingar (t.ex. Bensin -> Drivmedel) om målkategorin finns och ingen regel redan sparats."""
    active_cats = list(
        session.scalars(select(Category).where(Category.is_active.is_(True))).all()
    )
    cats_by_lower = {cat.name.strip().lower(): cat for cat in active_cats}
    existing_keys = set(
        session.scalars(select(DescriptionCategoryRule.normalized_key)).all()
    )

    for display_desc, candidate_names in STARTER_DESCRIPTION_MAPPINGS:
        norm_key = " ".join(display_desc.strip().split()).lower()
        if norm_key in existing_keys:
            continue
        matched_cat = None
        for cand in candidate_names:
            matched_cat = cats_by_lower.get(cand.strip().lower())
            if matched_cat is not None:
                break
        if matched_cat is not None:
            session.add(
                DescriptionCategoryRule(
                    description=display_desc,
                    normalized_key=norm_key,
                    category_id=matched_cat.id,
                )
            )
            existing_keys.add(norm_key)

    session.flush()


def ensure_unspecified_category(session: Session) -> Category:
    """Säkerställer att standardkategorin 'Ej specificerat' finns i databasen."""
    ensure_default_group(session)
    existing = None
    target_lower = UNSPECIFIED_CATEGORY_NAME.lower()
    for cat in session.scalars(select(Category)).all():
        if cat.name.strip().lower() == target_lower:
            existing = cat
            break
    if existing is not None:
        return existing

    cat = Category(**UNSPECIFIED_CATEGORY_DEFAULTS, is_active=True)
    session.add(cat)
    session.flush()
    return cat


def seed_defaults(session: Session) -> None:
    existing = session.scalar(select(Category.id).limit(1))
    if existing is None:
        for cat_data in DEFAULT_CATEGORIES:
            session.add(Category(**cat_data))
        session.flush()

        existing_env = session.scalar(select(BudgetEnvelope.id).limit(1))
        if existing_env is None:
            today = date.today()
            session.add(
                BudgetEnvelope(
                    name="Driftskostnadskonto",
                    group_name="Drift",
                    monthly_budget=Decimal("4000.00"),
                    opening_balance=Decimal("0.00"),
                    opening_date=f"{today.year:04d}-01-01",
                    direct_debit=False,
                    is_active=True,
                )
            )

    sync_category_groups(session)
    ensure_unspecified_category(session)
    seed_starter_description_rules(session)
    session.commit()


def init_db(target_engine: Engine | None = None, *, seed: bool = True) -> None:
    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)
    _migrate_sqlite_schema(eng)
    if seed:
        with Session(eng) as session:
            seed_defaults(session)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
