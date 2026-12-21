from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.services.insights import SWEDISH_MONTHS

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def format_sek(value: Any, *, signed: bool = False) -> str:
    if value is None:
        return "–"
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    sign = ""
    if signed and dec > 0:
        sign = "+"
    elif dec < 0:
        sign = "−"
        dec = abs(dec)

    quantized = dec.quantize(Decimal("0.01"))
    whole, frac = f"{quantized:.2f}".split(".")
    # Mellanslag som tusentalsavgränsare (svensk standard)
    grouped = f"{int(whole):,}".replace(",", " ")
    if frac == "00":
        return f"{sign}{grouped} kr"
    return f"{sign}{grouped},{frac} kr"


def format_sek_signed(value: Any) -> str:
    return format_sek(value, signed=True)


def format_decimal_input(value: Any) -> str:
    if value is None:
        return ""
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    quantized = dec.quantize(Decimal("0.01"))
    if quantized == quantized.to_integral_value():
        return str(int(quantized))
    return f"{quantized:.2f}"


templates.env.filters["sek"] = format_sek
templates.env.filters["sek_signed"] = format_sek_signed
templates.env.filters["dec_input"] = format_decimal_input


def get_active_user(request: Request) -> str:
    cookie = request.cookies.get("active_user", "user_a")
    return cookie if cookie in ("user_a", "user_b") else "user_a"


def build_context(request: Request, *, active_nav: str = "", **extra: Any) -> dict[str, Any]:
    settings = get_settings()
    today = date.today()
    ctx: dict[str, Any] = {
        "request": request,
        "settings": settings,
        "active_user": get_active_user(request),
        "active_nav": active_nav,
        "account_labels": settings.account_labels(),
        "split_labels": settings.split_labels(),
        "payment_method_labels": settings.payment_method_labels(),
        "category_type_labels": settings.category_type_labels(),
        "user_labels": settings.user_labels(),
        "today": today.isoformat(),
        "current_year": today.year,
        "current_month": today.month,
        "swedish_months": SWEDISH_MONTHS,
    }
    ctx.update(extra)
    return ctx
