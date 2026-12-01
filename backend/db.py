"""SQLite storage. Transactions are the single source of truth; holdings are derived."""
import sqlite3
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "portfolio.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS portfolios (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    base_currency TEXT NOT NULL DEFAULT 'USD',
    budget        REAL,                       -- NULL = no budget limit
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One row per tradable thing. market/currency/provider make non-US markets a data change, not a schema change.
CREATE TABLE IF NOT EXISTS instruments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol        TEXT NOT NULL,              -- symbol as shown to the user (e.g. AAPL, THYAO)
    market        TEXT NOT NULL DEFAULT 'US', -- US, BIST, CRYPTO, ...
    provider_symbol TEXT NOT NULL,            -- symbol the price provider expects (e.g. THYAO.IS, BTC-USD)
    provider      TEXT NOT NULL DEFAULT 'yfinance',
    currency      TEXT NOT NULL DEFAULT 'USD',
    name          TEXT,
    asset_type    TEXT,
    dividend_rate REAL,                       -- annual dividend per share, from provider
    meta_updated_at TEXT,
    UNIQUE(symbol, market)
);

CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  INTEGER NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    instrument_id INTEGER NOT NULL REFERENCES instruments(id),
    type          TEXT NOT NULL CHECK (type IN ('BUY','SELL')),
    trade_date    TEXT NOT NULL,              -- YYYY-MM-DD
    quantity      REAL NOT NULL CHECK (quantity > 0),
    price         REAL NOT NULL CHECK (price > 0),
    fee           REAL NOT NULL DEFAULT 0,
    note          TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_tx_portfolio ON transactions(portfolio_id, trade_date);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        # migrations for databases created by earlier versions
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(portfolios)")}
        if "budget" not in cols:
            conn.execute("ALTER TABLE portfolios ADD COLUMN budget REAL")
        if not conn.execute("SELECT 1 FROM portfolios").fetchone():
            conn.execute("INSERT INTO portfolios(name) VALUES ('Ana Portföy')")
