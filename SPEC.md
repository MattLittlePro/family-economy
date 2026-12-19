# Teknisk Kravspecifikation – Hushållsekonomi (Självhostad PWA)

## 1. Projektöversikt
En självhostad, mobilanpassad webbapplikation (PWA) för att hantera hushållsekonomi mellan två personer (**Användare A** och **Användare B**). Appen ersätter Google Forms och Google Sheets/Excel med ett snabbare gränssnitt för löpande utlägg, automatisk 50/50-avräkning, egna Excel-liknande beräkningsfält, lånespårning och periodiska insikter.

### Drift & Teknikstack
- **Backend:** Python 3.12+, FastAPI
- **Databas:** SQLite (via SQLModel eller SQLAlchemy 2.0)
- **Frontend:** Server-renderad HTML med Jinja2, HTMX och Tailwind CSS (CDN i v1)
- **Grafer:** Chart.js (via CDN)
- **Paketering & Drift:** Docker + Docker Compose på Ubuntu Server LTS, åtkomst över Tailscale (HTTPS via Tailscale Serve / Caddy för PWA-stöd)
- **Testning:** `pytest` (all affärs- och beräkningslogik ska vara frikopplad från FastAPI-routes i `app/services/`)

---

## 2. Användare & Grundprinciper
- **Användare:** Två fasta användare i hushållet (`user_a` och `user_b`, visningsnamn konfigurerbara via miljövariabler, t.ex. `USER_A_NAME` och `USER_B_NAME`).
- **Session:** Enkel användarväljare i sidhuvudet som sparas i cookie för att förvälja rätt konto i formulär (ingen tung auth krävs då appen körs bakom privat Tailnet).
- **Ekonomisk grundmodell:**
  - Hushållet delar gemensamma kostnader **50/50**.
  - Båda parter tilldelas **fickpengar** varje månad utöver gemensamt sparande.
  - Systemet skiljer strikt på **betalande konto** (`shared`, `user_a`, `user_b`) och **kostnadsbärare/fördelning** (`50/50`, `100_a`, `100_b`).
  - Gemensamma utgifter som dras från ett privat bankkonto räknas som utlägg för hushållet och ska **inte** belasta personens fickpengar, utan adderas till överföringen till den personen.

---

## 3. Funktionella krav (FR)

### FR-1: Dynamiska kategorier och fält
Användaren ska kunna skapa, redigera och arkivera egna poster/kategorier via `/categories` utan kodändringar.
Varje kategori har:
- `name`: Namn (t.ex. *Lön*, *El*, *Försäkring bil*, *Mat*).
- `type`: `income` (Inkomst) eller `expense` (Utgift).
- `cadence`: `fixed` (Stående) eller `variable` (Tillfällig).
- `group_name`: Valfritt område för insikter (t.ex. *Drift*, *Boende*, *Bil*, *Hushåll*, *Sparande*, *Fickpengar*).
- `default_account`: `shared`, `user_a` eller `user_b`.
- `default_split`: `50/50`, `100_a` eller `100_b`.
- `default_amount`: Valfritt standardbelopp (används vid generering av stående månadsutgifter/inkomster).
- `is_active`: Boolean (arkiverade kategorier döljs i formulär men behålls i historik).

**AC-1:** Användaren kan skapa en ny stående utgift *"Försäkring bil"* i gruppen *"Bil"* med standardkonto `user_a` och fördelning `50/50`, och den blir direkt valbar i registreringsformuläret.

### FR-2: Snabbregistrering & Stående månadsposter
- **Startvy (`/`):** Mobilanpassat formulär för snabb registrering av utgifter och inkomster.
  - Val av kategori förfyller automatiskt `account` och `split_type` via HTMX (manuellt ändringsbart).
  - Beloppsfält använder `inputmode="decimal"`.
  - Vid spara uppdateras listan "Senaste transaktioner" och aktuellt saldo direkt via HTMX utan sidomladdning.
  - Möjlighet att radera eller redigera en transaktion direkt i listan.
- **Stående poster:** På månadsvyn (`/month/{year}/{month}`) finns en knapp *"Generera månadens stående poster"* som skapar transaktioner utifrån alla aktiva kategorier med `cadence = 'fixed'`.
  - **Idempotens:** Funktionen får inte skapa dubbletter för kategorier som redan genererats för vald månad.

### FR-3: Månadsavräkning, Fickpengar & Överföringar
Service-modulen `app/services/reconciliation.py` beräknar för vald månad:
- Totala inkomster och utgifter, uppdelat på `fixed` vs `variable`.
- Totala gemensamma kostnader samt hur mycket som betalats från `shared`, `user_a` respektive `user_b`.
- Månadens nettoskuld mellan A och B samt **Överföring till A/B**.
- Möjlighet att logga en skuldreglering (`settlements`, t.ex. *"Swish avstämning"*).

**AC-3:** Om uträknade fickpengar per person är `4 000 kr` och Användare A har betalat `1 250 kr` i gemensamma utgifter från sitt privata konto (`user_a`), ska beräknad överföring till Användare A bli exakt `5 250 kr` (`4 000 + 1 250`).

### FR-4: Konfigurerbar formelmotor (Excel-liknande beräkningsfält)
Via `/formulas` kan användaren skapa egna nyckeltal/rader som utvärderas i `app/services/formula_engine.py` för valfri tidsperiod.
- Varje beräkningsfält (`formula_fields`) har ett namn, valfri divisor (default `1.0`, t.ex. `2.0` för 50/50-delning), visningsordning och en lista med termer (`formula_terms`).
- Varje term har en operator (`+` eller `-`) och pekar på en källa (`source_type`):
  - `category`: Summan av en specifik kategori.
  - `group`: Summan av alla transaktioner i en viss `group_name` (t.ex. *Drift*).
  - `filter`: Filtrerad summa på transaktioner (t.ex. `type=expense`, `split_type=50/50`, `account=user_a`).
  - `formula`: Refererar till ett annat beräkningsfält (kedjade formler).
  - `constant`: Ett fast numeriskt belopp (t.ex. fast sparande).
- **Validering:** Systemet måste detektera och blockera cirkelreferenser innan en formel sparas.

**AC-4:** Skapande av fältet *"Netto efter drift"* = `Summa(Inkomster)` `-` `Grupp(Drift)` visar korrekt summa på månadsvyn. En cirkelreferens (X -> Y -> X) avvisas med ett tydligt valideringsfel.

### FR-5: Lån & Avbetalning
Via `/loans` hanteras samtliga lån på samma plats (t.ex. Bostadslån, Billån, Privatlån från föräldrar).
- Stöd för `0.0 %` ränta (privatlån).
- Kvarvarande skuld beräknas alltid dynamiskt: `initial_amount - SUM(loan_payments.amortization)`.
- Formulär för att logga en betalning (`amortization` + `interest`), med kryssruta för att samtidigt skapa motsvarande utgiftstransaktion(er) i `transactions`.
- Progressbar som visar hur stor andel av respektive lån som är avbetalt.

### FR-6: Insikter (Månad, Kvartal, År)
Via `/insights` visas ekonomisk uppföljning:
- Tidsfilter: **Månad**, **Kvartal** (`Q1–Q4`) och **År**, inklusive jämförelse mot föregående period.
- Summering och grafer per **Grupp** (t.ex. total driftskostnad över tid).
- Fördelning mellan **Stående** (`fixed`) och **Tillfälliga** (`variable`) kostnader.

---

## 4. Databasmodell (SQLite-schema)

Alla belopp lagras som `REAL` eller `NUMERIC(12, 2)` (i Python-logiken rekommenderas `Decimal` vid beräkningar för att undvika flyttalsfel). Datum lagras i ISO-8601 (`YYYY-MM-DD`).

```sql
PRAGMA foreign_keys = ON;

-- 1. Dynamiska kategorier / fält
CREATE TABLE categories (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    type            TEXT NOT NULL CHECK (type IN ('income', 'expense')),
    cadence         TEXT NOT NULL CHECK (cadence IN ('fixed', 'variable')),
    group_name      TEXT NOT NULL DEFAULT 'Övrigt',
    default_account TEXT NOT NULL CHECK (default_account IN ('shared', 'user_a', 'user_b')),
    default_split   TEXT NOT NULL CHECK (default_split IN ('50/50', '100_a', '100_b')),
    default_amount  NUMERIC(12, 2),
    is_active       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2. Transaktioner (inkomster & utgifter)
CREATE TABLE transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    date            TEXT NOT NULL, -- YYYY-MM-DD
    amount          NUMERIC(12, 2) NOT NULL CHECK (amount >= 0),
    category_id     INTEGER NOT NULL REFERENCES categories(id),
    account         TEXT NOT NULL CHECK (account IN ('shared', 'user_a', 'user_b')),
    split_type      TEXT NOT NULL CHECK (split_type IN ('50/50', '100_a', '100_b')),
    note            TEXT,
    is_generated    INTEGER NOT NULL DEFAULT 0, -- 1 om genererad från stående post
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX idx_transactions_date ON transactions(date);
CREATE INDEX idx_transactions_category ON transactions(category_id);

-- 3. Skuldregleringar mellan A och B
CREATE TABLE settlements (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    date            TEXT NOT NULL,
    from_user       TEXT NOT NULL CHECK (from_user IN ('user_a', 'user_b', 'shared')),
    to_user         TEXT NOT NULL CHECK (to_user IN ('user_a', 'user_b', 'shared')),
    amount          NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    note            TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 4. Egna beräkningsfält (Excel-liknande rader)
CREATE TABLE formula_fields (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    description     TEXT,
    divisor         NUMERIC(10, 4) NOT NULL DEFAULT 1.0 CHECK (divisor != 0),
    show_on_month   INTEGER NOT NULL DEFAULT 1,
    sort_order      INTEGER NOT NULL DEFAULT 0
);

-- 5. Termer som ingår i ett beräkningsfält (+ / -)
CREATE TABLE formula_terms (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    formula_field_id    INTEGER NOT NULL REFERENCES formula_fields(id) ON DELETE CASCADE,
    operator            TEXT NOT NULL CHECK (operator IN ('+', '-')),
    source_type         TEXT NOT NULL CHECK (source_type IN ('category', 'group', 'filter', 'formula', 'constant')),
    -- Beroende på source_type används ett av fälten nedan:
    target_category_id  INTEGER REFERENCES categories(id),
    target_group_name   TEXT,
    target_formula_id   INTEGER REFERENCES formula_fields(id),
    constant_value      NUMERIC(12, 2),
    -- Filterfält (används när source_type = 'filter', NULL = alla värden)
    filter_type         TEXT CHECK (filter_type IN ('income', 'expense')),
    filter_cadence      TEXT CHECK (filter_cadence IN ('fixed', 'variable')),
    filter_account      TEXT CHECK (filter_account IN ('shared', 'user_a', 'user_b')),
    filter_split        TEXT CHECK (filter_split IN ('50/50', '100_a', '100_b')),
    sort_order          INTEGER NOT NULL DEFAULT 0
);

-- 6. Lån (Bostadslån, Billån, Privatlån)
CREATE TABLE loans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    lender          TEXT NOT NULL,
    initial_amount  NUMERIC(12, 2) NOT NULL CHECK (initial_amount > 0),
    interest_rate   NUMERIC(5, 3) NOT NULL DEFAULT 0.0 CHECK (interest_rate >= 0),
    start_date      TEXT NOT NULL,
    is_active       INTEGER NOT NULL DEFAULT 1
);

-- 7. Avbetalningar på lån
CREATE TABLE loan_payments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    loan_id         INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
    date            TEXT NOT NULL,
    amortization    NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (amortization >= 0),
    interest        NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (interest >= 0),
    account         TEXT NOT NULL CHECK (account IN ('shared', 'user_a', 'user_b')),
    transaction_id  INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    note            TEXT
);
```

---

## 5. Rekommenderad projektstruktur

```text
hushallsekonomi/
├── SPEC.md
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .env.example             # USER_A_NAME, USER_B_NAME, DATABASE_URL
├── data/                    # Monterad Docker-volym för economy.db
├── app/
│   ├── main.py              # FastAPI-instans, routers, static/templates
│   ├── config.py            # Miljövariabler & inställningar
│   ├── database.py          # SQLite-engine, session, init_db & seed
│   ├── models.py            # SQLModel/SQLAlchemy-modeller
│   ├── routes/
│   │   ├── transactions.py  # Startsida (/), snabbregistrering, CRUD
│   │   ├── categories.py    # Hantering av dynamiska fält (/categories)
│   │   ├── monthly.py       # Månadsavstämning & stående poster (/month)
│   │   ├── formulas.py      # Formelbyggare (/formulas)
│   │   ├── loans.py         # Lån & avbetalningar (/loans)
│   │   └── insights.py      # Månad/Kvartal/År-insikter (/insights)
│   ├── services/
│   │   ├── reconciliation.py # Ren affärslogik för 50/50, fickpengar & överföringar
│   │   ├── formula_engine.py # Utvärdering av formler + cirkelreferensdetektering
│   │   └── insights.py       # Aggregeringar för månad/kvartal/år
│   ├── static/
│   │   ├── manifest.json    # PWA-manifest
│   │   └── icons/
│   └── templates/
│       ├── base.html        # Layout, nav, användarväljare, Tailwind & HTMX
│       ├── index.html
│       ├── categories.html
│       ├── monthly.html
│       ├── formulas.html
│       ├── loans.html
│       ├── insights.html
│       └── partials/        # HTMX-fragment
└── tests/
    ├── conftest.py          # In-memory SQLite-databas för snabba tester
    ├── test_health.py
    ├── test_transactions.py
    ├── test_reconciliation.py
    ├── test_formula_engine.py
    └── test_loans.py
```

---

## 6. Icke-funktionella krav & Drift (NFR)
1. **PWA-stöd:** `manifest.json`, `<meta name="viewport">`, samt mobilvänliga tryckytor (minst 44 px höjd på knappar och inputs).
2. **Säkerhetskopiering:** SQLite-filen ligger i `/app/data/economy.db` (mappad till `./data` på Ubuntu-värden) och körs i `WAL`-läge (`PRAGMA journal_mode=WAL;`) för stabilitet och säkra online-backuper via `sqlite3 .backup`.
3. **Kodkvalitet:** All ekonomisk logik i `app/services/` ska använda `Decimal` och verifieras med automatiserade tester i `pytest` innan respektive steg anses klart.