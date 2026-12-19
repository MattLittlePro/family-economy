from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Category, FormulaField, FormulaTerm, Transaction

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


class FormulaValidationError(ValueError):
    """Ogiltig konfiguration i ett beräkningsfält eller en term."""


class CircularReferenceError(FormulaValidationError):
    """Cirkelreferens upptäcktes mellan beräkningsfält."""


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def validate_formula_graph(edges: dict[int, list[int]]) -> None:
    """Validerar att beroendegrafen mellan formler är acyklisk (DAG)."""
    visiting: set[int] = set()
    visited: set[int] = set()

    def dfs(node: int, path: list[int]) -> None:
        if node in visiting:
            cycle_start = path.index(node)
            cycle_str = " -> ".join(str(n) for n in path[cycle_start:] + [node])
            raise CircularReferenceError(
                f"Cirkelreferens upptäcktes mellan beräkningsfält ({cycle_str})."
            )
        if node in visited:
            return
        visiting.add(node)
        for nxt in edges.get(node, []):
            dfs(nxt, path + [nxt])
        visiting.remove(node)
        visited.add(node)

    for node in list(edges.keys()):
        if node not in visited:
            dfs(node, [node])


def validate_no_cycle(
    session: Session,
    formula_field_id: int,
    target_formula_id: int,
) -> None:
    """Kontrollerar om tillägg av kanten formula_field_id -> target_formula_id skapar en cykel."""
    if formula_field_id == target_formula_id:
        raise CircularReferenceError(
            "Ett beräkningsfält kan inte referera till sig självt."
        )

    existing_terms = session.scalars(
        select(FormulaTerm).where(
            FormulaTerm.source_type == "formula",
            FormulaTerm.target_formula_id.is_not(None),
        )
    ).all()

    edges: dict[int, list[int]] = {}
    for term in existing_terms:
        edges.setdefault(term.formula_field_id, []).append(term.target_formula_id)  # type: ignore[arg-type]

    edges.setdefault(formula_field_id, []).append(target_formula_id)
    validate_formula_graph(edges)


def add_formula_term(
    session: Session,
    *,
    formula_field_id: int,
    operator: str,
    source_type: str,
    target_category_id: Optional[int] = None,
    target_group_name: Optional[str] = None,
    target_formula_id: Optional[int] = None,
    constant_value: Optional[Decimal] = None,
    filter_type: Optional[str] = None,
    filter_cadence: Optional[str] = None,
    filter_account: Optional[str] = None,
    filter_split: Optional[str] = None,
    sort_order: int = 0,
) -> FormulaTerm:
    if operator not in ("+", "-"):
        raise FormulaValidationError("Operator måste vara '+' eller '-'.")
    if source_type not in ("category", "group", "filter", "formula", "constant"):
        raise FormulaValidationError("Ogiltig källtyp för formelterm.")

    if source_type == "category" and not target_category_id:
        raise FormulaValidationError("Välj en kategori för termen.")
    if source_type == "group" and not (target_group_name and target_group_name.strip()):
        raise FormulaValidationError("Ange ett gruppnamn för termen.")
    if source_type == "constant" and constant_value is None:
        raise FormulaValidationError("Ange ett konstant belopp för termen.")
    if source_type == "formula":
        if not target_formula_id:
            raise FormulaValidationError("Välj ett beräkningsfält att referera till.")
        validate_no_cycle(session, formula_field_id, target_formula_id)

    term = FormulaTerm(
        formula_field_id=formula_field_id,
        operator=operator,
        source_type=source_type,
        target_category_id=target_category_id if source_type == "category" else None,
        target_group_name=target_group_name.strip() if source_type == "group" and target_group_name else None,
        target_formula_id=target_formula_id if source_type == "formula" else None,
        constant_value=quantize_money(Decimal(constant_value)) if source_type == "constant" and constant_value is not None else None,
        filter_type=filter_type or None if source_type == "filter" else None,
        filter_cadence=filter_cadence or None if source_type == "filter" else None,
        filter_account=filter_account or None if source_type == "filter" else None,
        filter_split=filter_split or None if source_type == "filter" else None,
        sort_order=sort_order,
    )
    session.add(term)
    session.commit()
    session.refresh(term)
    return term


@dataclass(frozen=True)
class TermEvaluation:
    term: FormulaTerm
    label: str
    raw_value: Decimal
    signed_value: Decimal


@dataclass(frozen=True)
class FormulaResult:
    formula: FormulaField
    value: Decimal
    raw_total: Decimal
    terms: list[TermEvaluation]


def describe_term(term: FormulaTerm) -> str:
    if term.source_type == "category":
        name = term.target_category.name if term.target_category else f"Kategori #{term.target_category_id}"
        return f"Kategori({name})"
    if term.source_type == "group":
        return f"Grupp({term.target_group_name})"
    if term.source_type == "formula":
        name = term.target_formula.name if term.target_formula else f"Formel #{term.target_formula_id}"
        return f"Formel({name})"
    if term.source_type == "constant":
        val = term.constant_value if term.constant_value is not None else ZERO
        return f"Konstant({val} kr)"
    if term.source_type == "filter":
        parts = []
        if term.filter_type:
            parts.append("Inkomster" if term.filter_type == "income" else "Utgifter")
        if term.filter_cadence:
            parts.append("Stående" if term.filter_cadence == "fixed" else "Tillfälliga")
        if term.filter_account:
            parts.append(f"konto={term.filter_account}")
        if term.filter_split:
            parts.append(f"fördelning={term.filter_split}")
        inner = ", ".join(parts) if parts else "Alla transaktioner"
        return f"Summa({inner})"
    return term.source_type


def _sum_transactions(
    txs: list[Transaction],
    *,
    category_id: Optional[int] = None,
    group_name: Optional[str] = None,
    filter_type: Optional[str] = None,
    filter_cadence: Optional[str] = None,
    filter_account: Optional[str] = None,
    filter_split: Optional[str] = None,
) -> Decimal:
    total = ZERO
    for tx in txs:
        if category_id is not None and tx.category_id != category_id:
            continue
        if group_name is not None and tx.category.group_name != group_name:
            continue
        if filter_type is not None and tx.category.type != filter_type:
            continue
        if filter_cadence is not None and tx.category.cadence != filter_cadence:
            continue
        if filter_account is not None and tx.account != filter_account:
            continue
        if filter_split is not None and tx.split_type != filter_split:
            continue
        total += Decimal(tx.amount)
    return quantize_money(total)


def _evaluate_formula_internal(
    formula_id: int,
    formulas_by_id: dict[int, FormulaField],
    txs: list[Transaction],
    cache: dict[int, FormulaResult],
    visiting: set[int],
) -> FormulaResult:
    if formula_id in cache:
        return cache[formula_id]
    if formula_id in visiting:
        raise CircularReferenceError(
            f"Cirkelreferens upptäcktes vid utvärdering av beräkningsfält #{formula_id}."
        )
    formula = formulas_by_id.get(formula_id)
    if formula is None:
        raise FormulaValidationError(f"Beräkningsfält #{formula_id} hittades inte.")

    visiting.add(formula_id)
    raw_total = ZERO
    term_evals: list[TermEvaluation] = []

    for term in formula.terms:
        if term.source_type == "category":
            raw_val = _sum_transactions(txs, category_id=term.target_category_id)
        elif term.source_type == "group":
            raw_val = _sum_transactions(txs, group_name=term.target_group_name)
        elif term.source_type == "filter":
            raw_val = _sum_transactions(
                txs,
                filter_type=term.filter_type,
                filter_cadence=term.filter_cadence,
                filter_account=term.filter_account,
                filter_split=term.filter_split,
            )
        elif term.source_type == "constant":
            raw_val = quantize_money(Decimal(term.constant_value or ZERO))
        elif term.source_type == "formula":
            assert term.target_formula_id is not None
            nested = _evaluate_formula_internal(
                term.target_formula_id, formulas_by_id, txs, cache, visiting
            )
            raw_val = nested.value
        else:
            raw_val = ZERO

        signed = raw_val if term.operator == "+" else -raw_val
        raw_total += signed
        term_evals.append(
            TermEvaluation(
                term=term,
                label=describe_term(term),
                raw_value=raw_val,
                signed_value=quantize_money(signed),
            )
        )

    visiting.remove(formula_id)

    divisor = Decimal(formula.divisor)
    if divisor == 0:
        raise FormulaValidationError("Divisor får inte vara 0.")
    final_value = quantize_money(raw_total / divisor)
    result = FormulaResult(
        formula=formula,
        value=final_value,
        raw_total=quantize_money(raw_total),
        terms=term_evals,
    )
    cache[formula_id] = result
    return result


def evaluate_all_formulas(
    session: Session,
    start_date: str,
    end_date: str,
    *,
    only_month_visible: bool = False,
) -> list[FormulaResult]:
    formulas = session.scalars(
        select(FormulaField)
        .options(
            joinedload(FormulaField.terms).joinedload(FormulaTerm.target_category),
            joinedload(FormulaField.terms).joinedload(FormulaTerm.target_formula),
        )
        .order_by(FormulaField.sort_order, FormulaField.id)
    ).unique().all()

    txs = session.scalars(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.date >= start_date, Transaction.date <= end_date)
    ).all()

    formulas_by_id = {f.id: f for f in formulas}
    cache: dict[int, FormulaResult] = {}
    results: list[FormulaResult] = []

    for f in formulas:
        if only_month_visible and not f.show_on_month:
            continue
        results.append(_evaluate_formula_internal(f.id, formulas_by_id, txs, cache, set()))

    return results


def evaluate_formula(
    session: Session,
    formula_id: int,
    start_date: str,
    end_date: str,
) -> Decimal:
    results = evaluate_all_formulas(session, start_date, end_date, only_month_visible=False)
    for res in results:
        if res.formula.id == formula_id:
            return res.value
    raise FormulaValidationError(f"Beräkningsfält #{formula_id} hittades inte.")
