#!/usr/bin/env python3
"""Generiskt importskript som läser fasta inkomster, utgifter, avsättningar och
driftskostnadskuvert från en lokal Excel-fil (.xlsx) med fliken 'Månadsbudget'
till appens lokala SQLite-databas.

Användning:
    .venv/bin/python scripts/import_from_sheet.py /sökväg/till/fil.xlsx [--reset]
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.database import create_db_engine, init_db  # noqa: E402
from app.models import Base, BudgetEnvelope, Category  # noqa: E402

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")


def _read_xlsx_sheet(xlsx_path: Path, sheet_name: str) -> dict[tuple[str, int], str]:
    """Läser ett kalkylblad från en .xlsx-fil utan externa beroenden.
    Returnerar {(kolumnbokstav, radnummer): strängvärde}.
    """
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst_root.findall(f"{{{NS_MAIN}}}si"):
                parts = [t.text or "" for t in si.iter(f"{{{NS_MAIN}}}t")]
                shared_strings.append("".join(parts))

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels_root.findall(f"{{{NS_PKG_REL}}}Relationship")
        }

        target_path: str | None = None
        for sheet in wb_root.iter(f"{{{NS_MAIN}}}sheet"):
            if sheet.attrib.get("name") == sheet_name:
                rid = sheet.attrib.get(f"{{{NS_REL}}}id")
                if rid and rid in rel_map:
                    rel_target = rel_map[rid].lstrip("/")
                    target_path = rel_target if rel_target.startswith("xl/") else f"xl/{rel_target}"
                break

        if not target_path or target_path not in zf.namelist():
            raise ValueError(f"Hittade inte fliken '{sheet_name}' i {xlsx_path}.")

        ws_root = ET.fromstring(zf.read(target_path))
        cells: dict[tuple[str, int], str] = {}
        for c in ws_root.iter(f"{{{NS_MAIN}}}c"):
            ref = c.attrib.get("r", "")
            m = CELL_REF_RE.match(ref)
            if not m:
                continue
            col, row = m.group(1), int(m.group(2))
            cell_type = c.attrib.get("t", "")
            val = ""
            if cell_type == "s":
                v_el = c.find(f"{{{NS_MAIN}}}v")
                if v_el is not None and v_el.text is not None:
                    idx = int(v_el.text)
                    val = shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
            elif cell_type == "inlineStr":
                val = "".join(t.text or "" for t in c.iter(f"{{{NS_MAIN}}}t"))
            else:
                v_el = c.find(f"{{{NS_MAIN}}}v")
                if v_el is not None and v_el.text is not None:
                    val = v_el.text
            cleaned = val.strip()
            if cleaned:
                cells[(col, row)] = cleaned
        return cells


def _to_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    try:
        return Decimal(raw.replace(",", ".").replace(" ", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _infer_expense_group(name: str) -> str:
    low = name.lower()
    if any(k in low for k in ("bil", "bensin", "bränsle", "parkering")):
        return "Bil"
    if any(k in low for k in ("förs", "a-kassa", "fack", "tandvård")):
        return "Försäkring & Fack"
    if any(k in low for k in ("internet", "tele", "tv", "dn", "microsoft", "ngenic", "spotify", "netflix", "hbo")):
        return "Abonnemang"
    if any(k in low for k in ("förskola", "csn", "barn", "hund", "djur")):
        return "Hushåll & Familj"
    return "Övrigt"


def _upsert_category(session: Session, **kwargs) -> tuple[Category, bool]:
    existing = session.scalar(select(Category).where(Category.name == kwargs["name"]))
    if existing is not None:
        for k, v in kwargs.items():
            setattr(existing, k, v)
        return existing, False
    cat = Category(**kwargs)
    session.add(cat)
    return cat, True


def import_monthly_budget(xlsx_path: Path, *, reset: bool = False) -> dict[str, int]:
    cells = _read_xlsx_sheet(xlsx_path, "Månadsbudget")

    # Läs kontonamnen dynamiskt från kalkylbladets kontolista (B46:B48)
    shared_label = cells.get(("B", 46), "Gemensamt").strip().lower()
    user_a_label = cells.get(("B", 47), "").strip().lower()
    user_b_label = cells.get(("B", 48), "").strip().lower()

    def map_account(raw_acc: str) -> str:
        low = raw_acc.strip().lower()
        if user_a_label and low == user_a_label:
            return "user_a"
        if user_b_label and low == user_b_label:
            return "user_b"
        if low == shared_label or not low:
            return "shared"
        return "shared"

    eng = create_db_engine()
    if reset:
        Base.metadata.drop_all(bind=eng)
    init_db(eng, seed=False)

    stats = {"incomes": 0, "expenses": 0, "allocations": 0, "envelopes": 0}

    with Session(eng) as session:
        # 1. Inkomster (kolumn B–C, från "Fasta inkomster" t.o.m. "Totala inkomster")
        cadence = "fixed"
        for row in range(5, 16):
            label = cells.get(("B", row), "")
            if not label:
                continue
            low = label.lower()
            if "totala inkomster" in low:
                break
            if "fasta inkomster" in low:
                cadence = "fixed"
                continue
            if "rörliga inkomster" in low:
                cadence = "variable"
                continue
            amt = _to_decimal(cells.get(("C", row)))
            # Löner kan variera månad för månad -> lämna standardbelopp tomt för enkel manuell ifyllnad
            default_amt = None if (cadence == "variable" or low.startswith("inkomst")) else (
                amt if (amt is not None and amt > 0) else None
            )
            _upsert_category(
                session,
                name=label,
                type="income",
                cadence=cadence,
                group_name="Inkomst",
                default_account="shared",
                default_split="50/50",
                default_amount=default_amt,
                is_active=True,
            )
            stats["incomes"] += 1

        # 2. Sparande & avsättningar (kolumn B–C under "Sparande & avsättningar")
        in_savings = False
        for row in range(15, 25):
            label = cells.get(("B", row), "")
            low = label.lower()
            if "sparande & avsättningar" in low:
                in_savings = True
                continue
            if not in_savings:
                continue
            if not label or "summa sparande" in low:
                break
            amt = _to_decimal(cells.get(("C", row)))
            _upsert_category(
                session,
                name=label,
                type="allocation",
                cadence="fixed",
                group_name="Sparande",
                default_account="shared",
                default_split="50/50",
                default_amount=amt if (amt is not None and amt > 0) else None,
                is_active=True,
            )
            stats["allocations"] += 1

        # 3. Driftskostnadskonto (utjämningskuvert från B38:C39)
        drift_budget = _to_decimal(cells.get(("C", 39))) or Decimal("4000.00")
        existing_env = session.scalar(
            select(BudgetEnvelope).where(BudgetEnvelope.group_name == "Drift")
        )
        today = date.today()
        if existing_env is not None:
            existing_env.monthly_budget = drift_budget
        else:
            session.add(
                BudgetEnvelope(
                    name="Driftskostnadskonto",
                    group_name="Drift",
                    monthly_budget=drift_budget,
                    opening_balance=Decimal("0.00"),
                    opening_date=f"{today.year:04d}-01-01",
                    direct_debit=False,
                    is_active=True,
                )
            )
        stats["envelopes"] += 1

        # Rörliga driftskategorier som faller in under kuvertet Drift
        for drift_cat in ("El", "Vatten", "Renhållning", "Väg & samfällighet", "Sotning", "Fastighetsavgift"):
            _upsert_category(
                session,
                name=drift_cat,
                type="expense",
                cadence="variable",
                group_name="Drift",
                default_account="shared",
                default_split="50/50",
                default_amount=None,
                is_active=True,
            )

        # 4. Stående utgifter i kolumn E–I (hoppa över lån, 0-rader och duplicerad Driftskostnad)
        for row in range(5, 100):
            item_name = cells.get(("E", row), "")
            if not item_name:
                continue
            low = item_name.lower()
            # Hoppa över lån (hanteras separat/manuellt) samt Driftskostnad (hanteras av kuvert)
            if any(skip in low for skip in ("amortering", "ränta", "billån", "driftskostnad")):
                continue
            amt = _to_decimal(cells.get(("H", row)))
            if amt is None or amt <= 0:
                continue

            person = cells.get(("F", row), "").strip()
            paid_from = map_account(cells.get(("G", row), ""))
            comment = cells.get(("I", row), "").strip()

            # Avgör om posten är en avsättning (t.ex. "→ Matkonto" eller barnsparande)
            is_alloc = comment.startswith("→") or "sparande" in low
            if is_alloc:
                if comment.startswith("→"):
                    grp = comment.lstrip("→").strip() or "Sparande"
                else:
                    grp = "Sparande"
                cat_type = "allocation"
                display_name = item_name
                stats["allocations"] += 1
            else:
                grp = _infer_expense_group(item_name)
                cat_type = "expense"
                display_name = (
                    f"{item_name} ({person})"
                    if (person and person.lower() not in low)
                    else item_name
                )
                stats["expenses"] += 1

            _upsert_category(
                session,
                name=display_name,
                type=cat_type,
                cadence="fixed",
                group_name=grp,
                default_account=paid_from,
                default_split="50/50",
                default_amount=amt,
                is_active=True,
            )

        # 5. Kompletterande generiska kategorier för löpande registrering
        helper_cats = [
            ("Ränta & amortering (manuell)", "expense", "fixed", "Boende", "shared", "50/50"),
            ("Tillfälliga hushållsköp", "expense", "variable", "Hushåll", "shared", "50/50"),
            ("Gemensamt ur fickpengar", "expense", "variable", "Fickpengar", "user_a", "pocket_50/50"),
            ("Jobbutlägg (ersätts)", "expense", "variable", "Utlägg", "user_a", "reimbursable"),
        ]
        for cname, ctype, ccad, cgrp, cacc, csplit in helper_cats:
            _upsert_category(
                session,
                name=cname,
                type=ctype,
                cadence=ccad,
                group_name=cgrp,
                default_account=cacc,
                default_split=csplit,
                default_amount=None,
                is_active=True,
            )

        session.commit()

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Importera stående poster och inkomster från Excel (.xlsx).")
    parser.add_argument("xlsx_path", type=Path, help="Sökväg till lokal .xlsx-fil")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Rensa och återskapa databasen innan import (använd endast på tom/ny databas)",
    )
    args = parser.parse_args()

    if not args.xlsx_path.exists():
        raise SystemExit(f"Filen hittades inte: {args.xlsx_path}")

    stats = import_monthly_budget(args.xlsx_path, reset=args.reset)
    print(
        f"Import klar: {stats['incomes']} inkomster, {stats['expenses']} stående utgifter, "
        f"{stats['allocations']} avsättningar, {stats['envelopes']} utjämningskuvert."
    )


if __name__ == "__main__":
    main()
