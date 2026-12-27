"""A table contract: what a column is allowed to be.

The contract is the reference the agent compares an incoming file against. It is
deliberately small and explicit, because a repair is only as trustworthy as the
thing it is checked against.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Column:
    name: str
    dtype: str                     # int | float | date | text
    unit: str | None = None        # e.g. "cents", "km", "usd"
    minimum: float | None = None
    maximum: float | None = None
    null_rate_max: float = 0.02
    pattern: str | None = None     # regex for text columns
    aliases: tuple[str, ...] = ()  # names this column has been seen under
    typical_median: float | None = None  # median seen in healthy files


@dataclass(frozen=True)
class Contract:
    name: str
    columns: tuple[Column, ...]
    rows_min: int = 1

    def by_name(self) -> dict[str, Column]:
        return {c.name: c for c in self.columns}

    def names(self) -> list[str]:
        return [c.name for c in self.columns]


ORDERS = Contract(
    name="orders",
    columns=(
        Column("order_id", "int", minimum=1),
        Column("customer", "text", pattern=r"^[A-Z][\w'-]+ [A-Z][\w'-]+$"),
        Column("amount_cents", "int", unit="cents", minimum=0, maximum=5_000_000, typical_median=133965),
        Column("distance_km", "float", unit="km", minimum=0, maximum=200, typical_median=19.805),
        Column("created_at", "date"),
        Column("status", "text", pattern=r"^(new|paid|shipped|cancelled)$"),
        Column("coupon", "text", null_rate_max=0.7),
    ),
)
