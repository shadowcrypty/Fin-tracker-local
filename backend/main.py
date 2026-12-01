"""Local portfolio dashboard API. Run: python backend/main.py  →  http://127.0.0.1:8000"""
import csv
import io
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

import db
import engine
import excel_sync
import providers
from providers import ENABLED_MARKETS, MARKETS, get_provider, provider_symbol

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="Portföy Takip")
db.init()


# ---------- models ----------
class PortfolioIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    budget: float | None = Field(default=None, gt=0)


class BudgetIn(BaseModel):
    budget: float | None = Field(default=None, gt=0)  # None removes the limit


class TradeIn(BaseModel):
    type: Literal["BUY", "SELL"]
    symbol: str = Field(min_length=1, max_length=20)
    market: str = "US"
    trade_date: date
    quantity: float = Field(gt=0)
    price: float = Field(gt=0)
    fee: float = Field(default=0, ge=0)
    note: str | None = None

    @field_validator("symbol")
    @classmethod
    def _upper(cls, v):
        return v.strip().upper()

    @field_validator("trade_date")
    @classmethod
    def _not_future(cls, v):
        if v > date.today():
            raise ValueError("İşlem tarihi gelecekte olamaz")
        return v


# ---------- helpers ----------
def _portfolio(conn, pid):
    p = conn.execute("SELECT * FROM portfolios WHERE id = ?", (pid,)).fetchone()
    if not p:
        raise HTTPException(404, "Portföy bulunamadı")
    return p


def _instrument(conn, symbol: str, market: str) -> int:
    if market not in MARKETS:
        raise HTTPException(400, f"Bilinmeyen piyasa: {market}")
    row = conn.execute("SELECT id FROM instruments WHERE symbol = ? AND market = ?", (symbol, market)).fetchone()
    if row:
        return row["id"]
    m = MARKETS[market]
    psym = provider_symbol(symbol, market)
    try:
        meta = get_provider(m["provider"]).metadata(psym)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        meta = {}  # provider down: still allow the trade, metadata can be refreshed later
    cur = conn.execute(
        """INSERT INTO instruments(symbol, market, provider_symbol, provider, currency, name, asset_type,
                                   dividend_rate, meta_updated_at) VALUES (?,?,?,?,?,?,?,?,datetime('now'))""",
        (symbol, market, psym, m["provider"], meta.get("currency") or m["currency"], meta.get("name"),
         meta.get("asset_type"), meta.get("dividend_rate")),
    )
    return cur.lastrowid


def _check_no_short(conn, pid):
    """Selling more than held at any point in time is rejected."""
    shares = {}
    for t in engine.load_transactions(conn, pid):
        s = shares.get(t["instrument_id"], 0.0)
        s += t["quantity"] if t["type"] == "BUY" else -t["quantity"]
        if s < -1e-9:
            raise HTTPException(400, f"{t['symbol']}: {t['trade_date']} tarihinde eldekinden fazla satış var")
        shares[t["instrument_id"]] = s


def _check_budget(conn, pid):
    """With a budget set, free budget may never go below zero at any point in time."""
    budget = engine.get_budget(conn, pid)
    if budget is None:
        return
    cash = budget
    for t in engine.load_transactions(conn, pid):
        cash += engine.cash_flow(t)
        if cash < -0.005:
            raise HTTPException(400, f"Bütçe yetersiz: {t['trade_date']} tarihli {t['symbol']} işleminden sonra "
                                     f"serbest bütçe {cash:,.2f} oluyor (bütçe {budget:,.2f})")


def _validate(conn, pid):
    _check_no_short(conn, pid)
    _check_budget(conn, pid)


def _changed():
    excel_sync.sync_async()


# ---------- routes ----------
@app.get("/api/markets")
def markets():
    return [{"code": k, "label": v["label"], "currency": v["currency"]} for k, v in MARKETS.items()
            if k in ENABLED_MARKETS]


@app.get("/api/portfolios")
def list_portfolios():
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM portfolios ORDER BY id")]


@app.post("/api/portfolios")
def create_portfolio(body: PortfolioIn):
    with db.connect() as conn:
        try:
            cur = conn.execute("INSERT INTO portfolios(name, budget) VALUES (?, ?)", (body.name.strip(), body.budget))
        except Exception:
            raise HTTPException(400, "Bu isimde bir portföy zaten var")
        pid = cur.lastrowid
    _changed()
    return {"id": pid}


@app.patch("/api/portfolios/{pid}")
def rename_portfolio(pid: int, body: PortfolioIn):
    with db.connect() as conn:
        _portfolio(conn, pid)
        conn.execute("UPDATE portfolios SET name = ? WHERE id = ?", (body.name.strip(), pid))
    _changed()
    return {"ok": True}


@app.put("/api/portfolios/{pid}/budget")
def set_budget(pid: int, body: BudgetIn):
    with db.connect() as conn:
        _portfolio(conn, pid)
        conn.execute("UPDATE portfolios SET budget = ? WHERE id = ?", (body.budget, pid))
        _check_budget(conn, pid)  # lowering below what's already spent is rejected (rolled back)
    _changed()
    return {"ok": True}


@app.delete("/api/portfolios/{pid}")
def delete_portfolio(pid: int):
    with db.connect() as conn:
        _portfolio(conn, pid)
        conn.execute("DELETE FROM portfolios WHERE id = ?", (pid,))
    _changed()
    return {"ok": True}


@app.get("/api/portfolios/{pid}/holdings")
def get_holdings(pid: int):
    with db.connect() as conn:
        _portfolio(conn, pid)
        try:
            data = engine.holdings(conn, pid)
        except Exception as e:
            raise HTTPException(502, f"Fiyat verisi alınamadı: {e}")
    data["as_of"] = datetime.now().isoformat(timespec="seconds")
    return data


@app.get("/api/portfolios/{pid}/history")
def get_history(pid: int):
    with db.connect() as conn:
        _portfolio(conn, pid)
        try:
            return engine.history(conn, pid)
        except Exception as e:
            raise HTTPException(502, f"Geçmiş fiyat verisi alınamadı: {e}")


@app.get("/api/portfolios/{pid}/transactions")
def get_transactions(pid: int):
    with db.connect() as conn:
        _portfolio(conn, pid)
        txs = engine.load_transactions(conn, pid)
    return list(reversed(txs))


@app.post("/api/portfolios/{pid}/transactions")
def add_transaction(pid: int, body: TradeIn):
    with db.connect() as conn:
        _portfolio(conn, pid)
        iid = _instrument(conn, body.symbol, body.market)
        cur = conn.execute(
            "INSERT INTO transactions(portfolio_id, instrument_id, type, trade_date, quantity, price, fee, note)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (pid, iid, body.type, body.trade_date.isoformat(), body.quantity, body.price, body.fee, body.note),
        )
        _validate(conn, pid)  # raising here rolls the insert back
        tid = cur.lastrowid
    _changed()
    return {"id": tid}


@app.put("/api/transactions/{tid}")
def edit_transaction(tid: int, body: TradeIn):
    with db.connect() as conn:
        row = conn.execute("SELECT portfolio_id FROM transactions WHERE id = ?", (tid,)).fetchone()
        if not row:
            raise HTTPException(404, "İşlem bulunamadı")
        iid = _instrument(conn, body.symbol, body.market)
        conn.execute(
            "UPDATE transactions SET instrument_id=?, type=?, trade_date=?, quantity=?, price=?, fee=?, note=?"
            " WHERE id=?",
            (iid, body.type, body.trade_date.isoformat(), body.quantity, body.price, body.fee, body.note, tid),
        )
        _validate(conn, row["portfolio_id"])
    _changed()
    return {"ok": True}


@app.delete("/api/transactions/{tid}")
def delete_transaction(tid: int):
    with db.connect() as conn:
        row = conn.execute("SELECT portfolio_id FROM transactions WHERE id = ?", (tid,)).fetchone()
        if not row:
            raise HTTPException(404, "İşlem bulunamadı")
        conn.execute("DELETE FROM transactions WHERE id = ?", (tid,))
        _validate(conn, row["portfolio_id"])
    _changed()
    return {"ok": True}


@app.get("/api/search")
def search_symbols(q: str, market: str = "US"):
    if market not in MARKETS:
        raise HTTPException(400, "Bilinmeyen piyasa")
    q = q.strip()
    if not q:
        return []
    try:
        return providers.search(q, market)
    except Exception as e:
        raise HTTPException(502, f"Arama yapılamadı: {e}")


@app.get("/api/compare")
def compare(symbols: str, start: date, market: str = "US"):
    """Daily closes for comparison tickers from `start`. {symbol: [{date, close}]}"""
    if market not in MARKETS:
        raise HTTPException(400, "Bilinmeyen piyasa")
    syms = list(dict.fromkeys(x.strip().upper() for x in symbols.split(",") if x.strip()))[:10]
    if not syms:
        return {}
    psyms = {provider_symbol(x, market): x for x in syms}
    try:
        closes = get_provider(MARKETS[market]["provider"]).history(sorted(psyms), start)
    except Exception as e:
        raise HTTPException(502, f"Karşılaştırma verisi alınamadı: {e}")
    closes = closes.sort_index().ffill()
    out = {}
    for ps, sym in psyms.items():
        col = closes[ps].dropna() if ps in closes else []
        out[sym] = [{"date": d.isoformat(), "close": round(float(v), 4)} for d, v in col.items() if d >= start]
    return out


@app.get("/api/quote/{market}/{symbol}")
def quote(market: str, symbol: str):
    if market not in MARKETS:
        raise HTTPException(400, "Bilinmeyen piyasa")
    psym = provider_symbol(symbol, market)
    q = get_provider(MARKETS[market]["provider"]).quotes([psym]).get(psym)
    if not q or q.price is None:
        raise HTTPException(404, f"{symbol.upper()} için fiyat bulunamadı")
    return {"symbol": symbol.upper(), "price": q.price, "prev_close": q.prev_close}


@app.get("/api/export.xlsx")
def export_xlsx(portfolio_id: int | None = None):
    wb = excel_sync.build_workbook(portfolio_id)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"portfoy_{date.today().isoformat()}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/export.csv")
def export_csv(portfolio_id: int | None = None):
    with db.connect() as conn:
        q = "SELECT * FROM portfolios" + (" WHERE id = ?" if portfolio_id else "")
        portfolios = conn.execute(q, (portfolio_id,) if portfolio_id else ()).fetchall()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "portfolio", "trade_date", "type", "symbol", "market", "currency",
                    "quantity", "price", "fee", "note"])
        for p in portfolios:
            for t in engine.load_transactions(conn, p["id"]):
                w.writerow([t["id"], p["name"], t["trade_date"], t["type"], t["symbol"], t["market"],
                            t["currency"], t["quantity"], t["price"], t["fee"], t["note"] or ""])
    return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="islemler_{date.today()}.csv"'})


@app.get("/api/excel-mirror")
def excel_mirror():
    """The always-updated mirror file in data/."""
    if not excel_sync.XLSX_PATH.exists():
        excel_sync.sync()
    return FileResponse(excel_sync.XLSX_PATH, filename="portfolio.xlsx")


app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")

def _console_commands():
    """Keyboard commands in the server window. Runs in the reloader (parent) process."""
    import os
    import signal
    import webbrowser

    help_text = ("\n  Komutlar:  r = yeniden başlat   o = tarayıcıda aç   q = kapat   (yazıp Enter'a bas)\n"
                 "  Backend (.py) dosyaları değişince sunucu kendiliğinden yeniden başlar;\n"
                 "  arayüz (html/js/css) değişiklikleri için tarayıcıda F5 yeterli.\n")
    print(help_text, flush=True)
    while True:
        try:
            cmd = input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if cmd in ("r", "restart"):
            print("  ↻ Yeniden başlatılıyor…", flush=True)
            Path(__file__).touch()  # the reloader sees a changed file and restarts the server
        elif cmd in ("o", "open"):
            webbrowser.open(URL)
        elif cmd in ("q", "quit", "exit"):
            print("  Kapatılıyor…", flush=True)
            signal.raise_signal(signal.SIGINT)
            return
        elif cmd:
            print(help_text, flush=True)


HOST, PORT = "127.0.0.1", 8000
URL = f"http://{HOST}:{PORT}"

if __name__ == "__main__":
    import threading
    import uvicorn

    threading.Thread(target=_console_commands, daemon=True).start()
    uvicorn.run("main:app", host=HOST, port=PORT, reload=True, app_dir=str(Path(__file__).resolve().parent),
                reload_dirs=[str(Path(__file__).resolve().parent)])
