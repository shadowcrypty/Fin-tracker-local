"""Price providers and market definitions.

Adding a new market = add an entry to MARKETS (and a provider if Yahoo doesn't cover it).
"""
from .base import PriceProvider, Quote
from .yfinance_provider import YFinanceProvider

# market code -> how to map a user symbol to the provider symbol, and the default currency
MARKETS = {
    "US":     {"label": "ABD (NYSE/NASDAQ)", "suffix": "",    "currency": "USD", "provider": "yfinance"},
    # Ready for later; enable in the UI when tested:
    "BIST":   {"label": "Borsa İstanbul",    "suffix": ".IS", "currency": "TRY", "provider": "yfinance"},
    "CRYPTO": {"label": "Kripto",            "suffix": "-USD", "currency": "USD", "provider": "yfinance"},
}
ENABLED_MARKETS = ["US"]

_PROVIDERS: dict[str, PriceProvider] = {"yfinance": YFinanceProvider()}


def get_provider(name: str) -> PriceProvider:
    return _PROVIDERS[name]


def provider_symbol(symbol: str, market: str) -> str:
    return symbol.upper() + MARKETS[market]["suffix"]


# Yahoo exchange codes for US listings
_US_EXCHANGES = {"NMS", "NGM", "NCM", "NAS", "NYQ", "NYS", "PCX", "ASE", "BTS", "PNK", "OQB", "OQX", "NIM"}


def user_symbol(psym: str, market: str) -> str | None:
    """Provider symbol -> user symbol for `market`, or None if it isn't listed there."""
    suffix = MARKETS[market]["suffix"]
    if suffix:
        return psym[: -len(suffix)] if psym.endswith(suffix) else None
    return None if "." in psym or "-" in psym or "=" in psym or psym.startswith("^") else psym


def search(query: str, market: str) -> list[dict]:
    items = get_provider(MARKETS[market]["provider"]).search(query)
    out = []
    for it in items:
        sym = user_symbol(it["symbol"], market)
        if not sym:
            continue
        if market == "US" and it["exchange"] not in _US_EXCHANGES:
            continue
        out.append({**it, "symbol": sym, "provider_symbol": it["symbol"]})
    return out[:8]
