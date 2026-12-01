from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date

import pandas as pd


@dataclass
class Quote:
    price: float | None
    prev_close: float | None

    @property
    def change(self) -> float | None:
        if self.price is None or self.prev_close is None:
            return None
        return self.price - self.prev_close


class PriceProvider(ABC):
    @abstractmethod
    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """Latest price and previous close for each provider symbol."""

    @abstractmethod
    def history(self, symbols: list[str], start: date) -> pd.DataFrame:
        """Daily closes from `start` to today. Index: date, columns: provider symbols."""

    @abstractmethod
    def search(self, query: str) -> list[dict]:
        """Symbol lookup. Each item: {'symbol' (provider symbol), 'name', 'exchange', 'type'}."""

    @abstractmethod
    def metadata(self, symbol: str) -> dict:
        """Best effort: {'name', 'asset_type', 'dividend_rate', 'currency'}; raise ValueError if symbol unknown."""
