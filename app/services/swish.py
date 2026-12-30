from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional
from urllib.parse import quote

SWISH_APP_LINK_BASE = "https://app.swish.nu/1/p/sw/"
SWISH_MAX_MESSAGE_LENGTH = 50


def normalize_swish_phone(raw: str | None) -> str:
    """Normaliserar ett svenskt mobilnummer (eller 123-Swishnummer) till Swish-länkformat.

    Exempel:
      '070-123 45 67'       -> '46701234567'
      '+46 70 123 45 67'    -> '46701234567'
      '+46 (0)70 123 45 67' -> '46701234567'
      '0046701234567'       -> '46701234567'
      '46701234567'         -> '46701234567'
      '123 456 78 90'       -> '1234567890'
    """
    if not raw:
        return ""
    digits = re.sub(r"\D+", "", raw.strip())
    if not digits:
        return ""

    if digits.startswith("0046"):
        digits = "46" + digits[4:]
    if digits.startswith("460") and len(digits) >= 11:
        digits = "46" + digits[3:]
    elif digits.startswith("0") and not digits.startswith("00"):
        digits = "46" + digits[1:]

    if len(digits) < 7:
        return ""
    return digits


def format_swish_amount(amount: Decimal) -> str:
    """Formaterar belopp för Swish-länk med punkt som decimalavskiljare."""
    quantized = amount.quantize(Decimal("0.01"))
    if quantized == quantized.to_integral_value():
        return str(int(quantized))
    return f"{quantized:.2f}"


def build_swish_url(
    phone: str | None,
    amount: Decimal,
    message: str = "",
) -> Optional[str]:
    """Bygger en officiell Swish Universal/App Link (samma format som Swish QR-koder).

    Returnerar None om mottagarens nummer saknas/är ogiltigt eller om beloppet <= 0.
    """
    normalized_phone = normalize_swish_phone(phone)
    if not normalized_phone:
        return None

    dec_amount = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    quantized = dec_amount.quantize(Decimal("0.01"))
    if quantized <= 0:
        return None

    params = [
        f"sw={normalized_phone}",
        f"amt={format_swish_amount(quantized)}",
        "cur=SEK",
    ]
    clean_message = message.strip()[:SWISH_MAX_MESSAGE_LENGTH]
    if clean_message:
        params.append(f"msg={quote(clean_message, safe='')}")

    return f"{SWISH_APP_LINK_BASE}?{'&'.join(params)}"


def build_pocket_debt_context(
    rec,
    settings,
    *,
    month_name: str,
    default_settlement_date: str,
    redirect_to: str = "",
    source: str = "home",
) -> dict:
    """Bygger template-kontext för boxen 'Skulder sinsemellan'."""
    swish = None
    if rec.pocket_ab_balance != 0:
        if rec.pocket_ab_balance > 0:
            from_user, to_user = "user_b", "user_a"
            from_name, to_name = settings.user_b_name, settings.user_a_name
            swish_amount = rec.pocket_ab_balance
        else:
            from_user, to_user = "user_a", "user_b"
            from_name, to_name = settings.user_a_name, settings.user_b_name
            swish_amount = -rec.pocket_ab_balance

        swish_message = f"Fickpengar {month_name} {rec.year}"
        swish = {
            "from_user": from_user,
            "to_user": to_user,
            "from_name": from_name,
            "to_name": to_name,
            "amount": swish_amount,
            "message": swish_message,
            "url": build_swish_url(
                settings.swish_phone_for(to_user),
                swish_amount,
                swish_message,
            ),
        }

    def _format_outlay_items(txs) -> list[dict]:
        items: list[dict] = []
        for tx in txs:
            cat_name = tx.category.name if tx.category is not None else ""
            cat_type = tx.category.type if tx.category is not None else "expense"
            label = tx.note or cat_name
            items.append(
                {
                    "id": tx.id,
                    "date": tx.date,
                    "label": label,
                    "category_name": cat_name,
                    "category_type": cat_type,
                    "is_generated": bool(tx.is_generated),
                    "amount": tx.amount,
                }
            )
        return items

    shared_outlays = [
        {
            "account": "user_a",
            "name": settings.user_a_name,
            "amount": rec.unsettled_shared_outlay_a,
            "count": rec.unsettled_shared_outlay_a_count,
            "outlays": _format_outlay_items(rec.unsettled_shared_outlays_a),
        },
        {
            "account": "user_b",
            "name": settings.user_b_name,
            "amount": rec.unsettled_shared_outlay_b,
            "count": rec.unsettled_shared_outlay_b_count,
            "outlays": _format_outlay_items(rec.unsettled_shared_outlays_b),
        },
    ]

    return {
        "year": rec.year,
        "month": rec.month,
        "month_name": month_name,
        "month_a": rec.pocket_month_a,
        "month_b": rec.pocket_month_b,
        "default_settlement_date": default_settlement_date,
        "redirect_to": redirect_to,
        "source": source,
        "swish": swish,
        "shared_outlays": shared_outlays,
        "shared_outlays_total": rec.unsettled_shared_outlay_a + rec.unsettled_shared_outlay_b,
    }
