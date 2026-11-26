from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from .algorithm import schedule_one
from .contracts import ArrivalInput, InvalidRow, parse


@dataclass(frozen=True, slots=True)
class ArrivalRejection:
    line: int
    field: str
    code: str


def validate(rows: Iterable[Mapping[str, Any]], *, horizon: int = 7) -> tuple[list[ArrivalInput], list[ArrivalRejection]]:
    accepted = []
    rejected = []
    for line, raw in enumerate(rows, 1):
        try:
            accepted.append(parse(raw, horizon=horizon))
        except InvalidRow as issue:
            rejected.append(ArrivalRejection(line, issue.field, issue.code))
    return accepted, rejected


def evaluate(rows: Iterable[Mapping[str, Any]], *, horizon: int = 7) -> dict:
    """逐行隔离字段错误，输出每项耗材的分日到货排程。"""
    accepted, rejected = validate(rows, horizon=horizon)
    records = [schedule_one(row) for row in accepted]
    return {
        'records': records,
        'accepted_count': len(accepted),
        'rejected_count': len(rejected),
        'errors': [asdict(error) for error in rejected],
    }


def plan_arrivals(rows: Iterable[ArrivalInput]) -> list[dict]:
    """对已通过契约校验的对象直接排程，供流水线复用。"""
    indexed = {}
    for row in rows:
        key = (row.sku, row.store)
        if key in indexed and indexed[key] != row:
            raise ValueError(f'STOCK_POSITION_CONFLICT:{key}')
        indexed[key] = row
    return [schedule_one(indexed[key]) for key in sorted(indexed)]
