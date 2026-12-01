"""Free data via Yahoo Finance (yfinance). Prices may be delayed ~15 min; results are cached briefly."""
import time
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

from .base import PriceProvider, Quote

QUOTE_TTL = 60        # seconds
HISTORY_TTL = 3600    # seconds


class YFinanceProvider(PriceProvider):
    def __init__(self):
        self._quote_cache: dict[str, tuple[float, Quote]] = {}
        self._hist_cache: dict[tuple, tuple[float, pd.DataFrame]] = {}
        self._search_cache: dict[str, tuple[float, list]] = {}

    def quotes(self, symbols):
        now = time.time()
        out, missing = {}, []
        for s in symbols:
            hit = self._quote_cache.get(s)
            if hit and now - hit[0] < QUOTE_TTL:
                out[s] = hit[1]
            else:
                missing.append(s)
        if missing:
            # 5 days of daily bars covers weekends/holidays; last bar = today (live during session).
            df = yf.download(missing, period="5d", interval="1d", auto_adjust=False,
                             progress=False, group_by="column", threads=True)
            closes = _close_frame(df, missing)
            for s in missing:
                col = closes[s].dropna() if s in closes else pd.Series(dtype=float)
                q = Quote(
                    price=float(col.iloc[-1]) if len(col) >= 1 else None,
                    prev_close=float(col.iloc[-2]) if len(col) >= 2 else None,
                )
                self._quote_cache[s] = (now, q)
                out[s] = q
        return out

    def history(self, symbols, start):
        key = (tuple(sorted(symbols)), start.isoformat())
        hit = self._hist_cache.get(key)
        if hit and time.time() - hit[0] < HISTORY_TTL:
            return hit[1]
        df = yf.download(symbols, start=start - timedelta(days=7), end=date.today() + timedelta(days=1),
                         interval="1d", auto_adjust=False, progress=False, group_by="column", threads=True)
        closes = _close_frame(df, symbols)
        closes.index = pd.to_datetime(closes.index).date
        self._hist_cache[key] = (time.time(), closes)
        return closes

    def search(self, query):
        key = query.strip().lower()
        hit = self._search_cache.get(key)
        if hit and time.time() - hit[0] < HISTORY_TTL:
            return hit[1]
        quotes = yf.Search(query, max_results=12, news_count=0, lists_count=0, include_cb=False,
                           enable_fuzzy_query=True, timeout=8).quotes or []
        out = [{
            "symbol": q["symbol"],
            "name": q.get("shortname") or q.get("longname") or "",
            "exchange": q.get("exchange", ""),
            "exchange_name": q.get("exchDisp", ""),
            "type": q.get("quoteType", ""),
        } for q in quotes if q.get("symbol")]
        self._search_cache[key] = (time.time(), out)
        return out

    def metadata(self, symbol):
        t = yf.Ticker(symbol)
        try:
            info = t.info or {}
        except Exception:
            info = {}
        if not info.get("quoteType") and not info.get("regularMarketPrice"):
            # fall back: does it have any price at all?
            if t.history(period="5d").empty:
                raise ValueError(f"Sembol bulunamadı: {symbol}")
        return {
            "name": info.get("shortName") or info.get("longName"),
            "asset_type": info.get("quoteType"),
            "dividend_rate": info.get("dividendRate") or info.get("trailingAnnualDividendRate"),
            "currency": info.get("currency"),
        }


def _close_frame(df: pd.DataFrame, symbols: list[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=symbols)
    close = df["Close"]
    if isinstance(close, pd.Series):  # single ticker
        close = close.to_frame(symbols[0])
    return close
