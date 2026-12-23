from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.database import init_db
from app.routes import categories, insights, loans, monthly, transactions

logger = logging.getLogger("hushallsekonomi")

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
app.include_router(loans.router)
app.include_router(insights.router)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if request.headers.get("HX-Request") == "true":
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Oväntat serverfel på %s %s", request.method, request.url.path)
    detail = f"Ett oväntat serverfel inträffade ({type(exc).__name__}: {exc})"
    if request.headers.get("HX-Request") == "true":
        return PlainTextResponse(detail, status_code=500)
    return HTMLResponse(
        f"<!doctype html><html lang='sv'><body style='font-family:sans-serif;padding:2rem;'>"
        f"<h1>Serverfel (500)</h1><p>{detail}</p>"
        f"<p><a href='/'>← Tillbaka till startsidan</a></p></body></html>",
        status_code=500,
    )


@app.get("/health")
def health_check():
    return JSONResponse({"status": "ok"})
