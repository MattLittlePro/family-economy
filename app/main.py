from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.database import init_db
from app.routes import categories, formulas, insights, loans, monthly, transactions

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(seed=True)
    yield


app = FastAPI(title="Hushållsekonomi", lifespan=lifespan)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(transactions.router)
app.include_router(categories.router)
app.include_router(monthly.router)
app.include_router(formulas.router)
app.include_router(loans.router)
app.include_router(insights.router)


@app.get("/health")
def health_check():
    return JSONResponse({"status": "ok"})


@app.post("/set-user")
def set_active_user(request: Request, user: str = Form(...), next_url: str = Form("/")):
    chosen = user if user in ("user_a", "user_b") else "user_a"
    safe_next = next_url if next_url.startswith("/") else "/"
    response = RedirectResponse(url=safe_next, status_code=303)
    response.set_cookie(
        key="active_user",
        value=chosen,
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        samesite="lax",
    )
    return response
