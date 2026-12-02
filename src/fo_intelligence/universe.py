"""Identify stock derivatives by joining masters, never parsing trading symbols."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable


@dataclass(frozen=True)
class Contract:
    underlying: str
    symbol: str
    token: int
    kind: str
    expiry: date
    strike: Decimal
    lot_size: int
    tick_size: Decimal

    @property
    def identity(self) -> str:
        # The provider's token is deliberately absent: tokens can be reused.
        return f"NFO:{self.underlying}:{self.expiry}:{self.kind}:{self.strike.normalize():f}"


@dataclass(frozen=True)
class Universe:
    equities: dict[str, int]
    contracts: tuple[Contract, ...]
    expired_count: int
    unmatched_count: int
    invalid_count: int
    company_names: dict[str, str] = field(default_factory=dict)

    @property
    def stocks(self) -> list[str]:
        return sorted({c.underlying for c in self.contracts})

    def diagnostic_tokens(self, names: list[str], as_of: date) -> list[int]:
        tokens = []
        for name in names:
            if name not in self.stocks:
                raise ValueError(f"{name} is not in the matched stock F&O universe.")
            futures = sorted(
                (c for c in self.contracts if c.underlying == name and c.kind == "FUT"
                 and c.expiry >= as_of), key=lambda c: c.expiry
            )
            tokens.append(self.equities[name])
            if futures:
                tokens.append(futures[0].token)
        return list(dict.fromkeys(tokens))


def _date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def build_universe(equity_rows: Iterable[dict], derivative_rows: Iterable[dict],
                   as_of: date) -> Universe:
    equities: dict[str, int] = {}
    company_names: dict[str, str] = {}
    for row in equity_rows:
        if row.get("exchange") == "NSE" and row.get("instrument_type") == "EQ":
            symbol = str(row["tradingsymbol"])
            token = int(row["instrument_token"])
            if symbol in equities and equities[symbol] != token:
                raise ValueError("Conflicting equity master identifiers.")
            equities[symbol] = token
            company_names[symbol] = str(row.get("name") or symbol).strip()
    contracts: list[Contract] = []
    expired = unmatched = invalid = 0
    seen_tokens: dict[int, str] = {}
    seen_ids: dict[str, Contract] = {}
    for row in derivative_rows:
        if row.get("exchange") != "NFO" or row.get("instrument_type") not in {"FUT", "CE", "PE"}:
            continue
        try:
            expiry = _date(row.get("expiry"))
            if expiry < as_of:
                expired += 1
                continue
            underlying = str(row.get("name", "")).strip()
            # Nonmatches may be indexes OR unsupported mappings; never guess.
            if underlying not in equities:
                unmatched += 1
                continue
            contract = Contract(
                underlying, str(row["tradingsymbol"]), int(row["instrument_token"]),
                row["instrument_type"], expiry, Decimal(str(row.get("strike", 0))),
                int(row["lot_size"]), Decimal(str(row["tick_size"]))
            )
            if (contract.token <= 0 or contract.lot_size <= 0 or not contract.tick_size.is_finite()
                    or contract.tick_size <= 0 or not contract.strike.is_finite()
                    or contract.strike < 0 or (contract.kind != "FUT" and contract.strike <= 0)):
                raise ValueError("Invalid contract specification.")
        except (ValueError, TypeError, KeyError, InvalidOperation):
            invalid += 1
            continue
        if contract.token in seen_tokens and seen_tokens[contract.token] != contract.identity:
            raise ValueError("A provider token maps to conflicting contracts.")
        if contract.identity in seen_ids and seen_ids[contract.identity] != contract:
            raise ValueError("A contract has conflicting provider specifications.")
        if contract.identity not in seen_ids:
            contracts.append(contract)
        seen_ids[contract.identity] = contract
        seen_tokens[contract.token] = contract.identity
    return Universe(equities, tuple(contracts), expired, unmatched, invalid, company_names)
