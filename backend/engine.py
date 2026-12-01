"""Derives holdings, P&L and history from the transaction log (average-cost method)."""
from collections import defaultdict
from datetime import date, timedelta

import pandas as pd

from providers import get_provider


def load_transactions(conn, portfolio_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT t.*, i.symbol, i.market, i.provider_symbol, i.provider, i.currency, i.name, i.dividend_rate
           FROM transactions t JOIN instruments i ON i.id = t.instrument_id
           WHERE t.portfolio_id = ? ORDER BY t.trade_date, t.id""",
        (portfolio_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def cash_flow(t: dict) -> float:
    """Effect of a transaction on free budget: buys spend (incl. fee), sells return (minus fee)."""
    amount = t["quantity"] * t["price"]
    fee = t["fee"] or 0.0
    return -(amount + fee) if t["type"] == "BUY" else amount - fee


def get_budget(conn, portfolio_id: int) -> float | None:
    row = conn.execute("SELECT budget FROM portfolios WHERE id = ?", (portfolio_id,)).fetchone()
    return row["budget"] if row else None


def replay(txs: list[dict]) -> dict[int, dict]:
    """Walk transactions in order. Returns per-instrument position state."""
    pos: dict[int, dict] = {}
    for t in txs:
        p = pos.setdefault(t["instrument_id"], {
            "instrument_id": t["instrument_id"], "symbol": t["symbol"], "market": t["market"],
            "provider_symbol": t["provider_symbol"], "provider": t["provider"], "currency": t["currency"],
            "name": t["name"], "dividend_rate": t["dividend_rate"],
            "shares": 0.0, "cost_basis": 0.0, "realized": 0.0, "lots": [],
        })
        q, px, fee = t["quantity"], t["price"], t["fee"] or 0.0
        if t["type"] == "BUY":
            p["shares"] += q
            p["cost_basis"] += q * px + fee
        else:  # SELL
            avg = p["cost_basis"] / p["shares"] if p["shares"] else 0.0
            p["realized"] += q * px - fee - q * avg
            p["cost_basis"] -= q * avg
            p["shares"] -= q
            if p["shares"] < 1e-9:
                p["shares"], p["cost_basis"] = 0.0, 0.0
        p["lots"].append({k: t[k] for k in ("id", "type", "trade_date", "quantity", "price", "fee", "note")})
    return pos


def holdings(conn, portfolio_id: int) -> dict:
    txs = load_transactions(conn, portfolio_id)
    pos = replay(txs)

    open_pos = [p for p in pos.values() if p["shares"] > 0]
    quotes = {}
    by_provider = defaultdict(list)
    for p in open_pos:
        by_provider[p["provider"]].append(p["provider_symbol"])
    for prov, syms in by_provider.items():
        quotes.update(get_provider(prov).quotes(syms))

    rows = []
    for p in open_pos:
        q = quotes.get(p["provider_symbol"])
        price = q.price if q else None
        change = q.change if q else None
        avg = p["cost_basis"] / p["shares"]
        value = price * p["shares"] if price is not None else None
        total_change = value - p["cost_basis"] if value is not None else None
        rows.append({
            "instrument_id": p["instrument_id"], "symbol": p["symbol"], "market": p["market"],
            "currency": p["currency"], "name": p["name"],
            "price": price, "change": change,
            "change_pct": (change / q.prev_close * 100) if change is not None and q.prev_close else None,
            "shares": p["shares"], "avg_cost": avg, "cost_basis": p["cost_basis"],
            "todays_gain": change * p["shares"] if change is not None else None,
            "est_annual_income": p["dividend_rate"] * p["shares"] if p["dividend_rate"] else None,
            "total_change": total_change,
            "total_change_pct": total_change / p["cost_basis"] * 100 if total_change is not None and p["cost_basis"] else None,
            "value": value, "realized": p["realized"],
            "lots": p["lots"],
        })

    total_value = sum(r["value"] for r in rows if r["value"] is not None)
    for r in rows:
        r["weight"] = r["value"] / total_value * 100 if r["value"] is not None and total_value else None

    def s(key):
        return sum(r[key] for r in rows if r[key] is not None)

    total_cost = s("cost_basis")
    today = s("todays_gain")
    prev_value = total_value - today
    closed = [{"symbol": p["symbol"], "realized": p["realized"], "lots": p["lots"]}
              for p in pos.values() if p["shares"] == 0]
    budget = get_budget(conn, portfolio_id)
    cash = budget + sum(cash_flow(t) for t in txs) if budget is not None else None
    return {
        "rows": sorted(rows, key=lambda r: r["value"] or 0, reverse=True),
        "closed": closed,
        "total": {
            "value": total_value, "cost_basis": total_cost,
            "todays_gain": today, "todays_pct": today / prev_value * 100 if prev_value else None,
            "total_change": total_value - total_cost,
            "total_change_pct": (total_value - total_cost) / total_cost * 100 if total_cost else None,
            "est_annual_income": s("est_annual_income"),
            "realized": sum(p["realized"] for p in pos.values()),
            "budget": budget,
            "cash": cash,                                            # free budget
            "equity": total_value + cash if cash is not None else None,  # holdings + free budget
            "budget_return_pct": (total_value + cash - budget) / budget * 100 if budget else None,
        },
    }


BUDGET_LOOKBACK_DAYS = 365  # with a budget, the cash is assumed to have been there this long before the first trade


def history(conn, portfolio_id: int) -> list[dict]:
    """Daily market value vs. invested capital.

    Without a budget: from the first trade. With a budget: the budget is assumed to have been held as cash
    for a year before (so the chart and comparisons have a past), and the return index is total equity
    (holdings + free budget) / budget — buys and sells only move money between cash and holdings.
    """
    txs = load_transactions(conn, portfolio_id)
    budget = get_budget(conn, portfolio_id)
    if not txs and budget is None:
        return []
    first = date.fromisoformat(txs[0]["trade_date"]) if txs else date.today()
    start = min(first, date.today() - timedelta(days=BUDGET_LOOKBACK_DAYS)) if budget is not None else first

    by_provider = defaultdict(set)
    for t in txs:
        by_provider[t["provider"]].add(t["provider_symbol"])
    frames = [get_provider(prov).history(sorted(syms), first) for prov, syms in by_provider.items()]
    closes = pd.concat(frames, axis=1).sort_index() if frames else pd.DataFrame()
    days = pd.bdate_range(start, date.today()).date
    closes = closes.reindex(sorted(set(closes.index) | set(days))).ffill()
    closes = closes.loc[[d for d in closes.index if d >= start]]
    out, i = [], 0
    shares: dict[str, float] = defaultdict(float)
    cost: dict[str, float] = defaultdict(float)
    realized = 0.0
    cash = budget
    # Time-weighted return index: daily return with the day's buys/sells netted out, so adding or
    # withdrawing money doesn't look like performance. Comparable with a ticker's price change.
    index, prev_value = 1.0, 0.0
    for d in closes.index:
        flow = 0.0  # money moved into holdings today (buys) minus money taken out (sells)
        while i < len(txs) and date.fromisoformat(txs[i]["trade_date"]) <= d:
            t = txs[i]
            s = t["provider_symbol"]
            flow -= cash_flow(t)
            if cash is not None:
                cash += cash_flow(t)
            if t["type"] == "BUY":
                shares[s] += t["quantity"]
                cost[s] += t["quantity"] * t["price"] + (t["fee"] or 0)
            else:
                avg = cost[s] / shares[s] if shares[s] else 0
                realized += t["quantity"] * t["price"] - (t["fee"] or 0) - t["quantity"] * avg
                cost[s] -= t["quantity"] * avg
                shares[s] -= t["quantity"]
            i += 1
        value = 0.0
        for s, q in shares.items():
            if q > 1e-9 and s in closes and pd.notna(closes.at[d, s]):
                value += q * float(closes.at[d, s])
        invested = sum(cost.values())
        base = prev_value + max(flow, 0.0)           # capital at work today
        if base > 1e-9:
            index *= (value - min(flow, 0.0)) / base     # sells returned to the investor count as kept value
        prev_value = value
        if budget:
            index = (value + cash) / budget
        point = {"date": d.isoformat(), "value": round(value, 2), "invested": round(invested, 2),
                 "pnl": round(value - invested + realized, 2), "index": round(index, 6)}
        if cash is not None:
            point["cash"] = round(cash, 2)
            point["equity"] = round(value + cash, 2)
        out.append(point)
    return out
