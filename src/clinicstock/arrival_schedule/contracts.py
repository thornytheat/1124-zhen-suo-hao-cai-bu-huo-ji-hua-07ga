from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any


class InvalidRow(ValueError):
    def __init__(self, field: str, code: str):
        super().__init__(f'{field}: {code}')
        self.field = field
        self.code = code


def number(row: Mapping, key: str, low: float, high: float, field: str) -> float:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise InvalidRow(field, 'EXPECTED_NUMBER')
    if not low <= value <= high or not math.isfinite(value):
        raise InvalidRow(field, 'OUT_OF_RANGE')
    return float(value)


def integer(row: Mapping, key: str, low: int, high: int, field: str) -> int:
    value = row.get(key)
    if type(value) is not int:
        raise InvalidRow(field, 'EXPECTED_INTEGER')
    if not low <= value <= high:
        raise InvalidRow(field, 'OUT_OF_RANGE')
    return value


def text(row: Mapping, key: str, field: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InvalidRow(field, 'EXPECTED_NONEMPTY_TEXT')
    if len(value.strip()) > 80:
        raise InvalidRow(field, 'TEXT_TOO_LONG')
    return value.strip()


def flag(row: Mapping, key: str, field: str) -> bool:
    value = row.get(key)
    if type(value) is not bool:
        raise InvalidRow(field, 'EXPECTED_FLAG')
    return value


def day_window(values, horizon: int, field: str) -> tuple[int, ...]:
    value = values.get('closure_days', ())
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise InvalidRow(field, 'EXPECTED_DAY_LIST')
    days = []
    for item in value:
        if type(item) is not int or not 0 <= item < horizon:
            raise InvalidRow(field, 'DAY_OUT_OF_HORIZON')
        days.append(item)
    if len(set(days)) != len(days):
        raise InvalidRow(field, 'DUPLICATE_CLOSURE_DAY')
    return tuple(sorted(days))


@dataclass(frozen=True, slots=True)
class ArrivalInput:
    sku: str
    store: str
    pack: int
    case_cost: int
    on_hand: int
    inbound: int
    daily_forecast: tuple[float, ...]
    buffer: int
    validated: bool
    critical: bool
    cold_capacity: int
    min_term_days: int
    closure_days: tuple[int, ...] = ()


def parse(values: Mapping[str, Any], *, horizon: int = 7) -> ArrivalInput:
    if not isinstance(values, Mapping):
        raise InvalidRow('arrival_schedule', 'EXPECTED_OBJECT')
    if type(horizon) is not int or not 1 <= horizon <= 45:
        raise ValueError('INVALID_ARRIVAL_HORIZON')
    forecast = values.get('daily_forecast')
    if not isinstance(forecast, (list, tuple)) or len(forecast) != horizon:
        raise InvalidRow('arrival_schedule.daily_forecast', 'EXPECTED_FORECAST_WINDOW')
    points = []
    for value in forecast:
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or not 0 <= value <= 100000:
            raise InvalidRow('arrival_schedule.daily_forecast', 'OUT_OF_RANGE')
        points.append(float(value))
    points = tuple(points)
    sku = text(values, 'sku', 'arrival_schedule.sku')
    store = text(values, 'store', 'arrival_schedule.store')
    pack = integer(values, 'pack', 1, 500, 'arrival_schedule.pack')
    case_cost = integer(values, 'case_cost', 1, 100000, 'arrival_schedule.case_cost')
    on_hand = integer(values, 'on_hand', 0, 100000, 'arrival_schedule.on_hand')
    inbound = integer(values, 'inbound', 0, 100000, 'arrival_schedule.inbound')
    buffer = integer(values, 'buffer', 0, 100000, 'arrival_schedule.buffer')
    validated = flag(values, 'validated', 'arrival_schedule.validated')
    critical = flag(values, 'critical', 'arrival_schedule.critical')
    cold_capacity = integer(values, 'cold_capacity', 0, 100000, 'arrival_schedule.cold_capacity')
    min_term_days = integer(values, 'min_term_days', 1, 360, 'arrival_schedule.min_term_days')
    closures = day_window(values, horizon, 'arrival_schedule.closure_days')
    return ArrivalInput(
        sku=sku,
        store=store,
        pack=pack,
        case_cost=case_cost,
        on_hand=on_hand,
        inbound=inbound,
        daily_forecast=points,
        buffer=buffer,
        validated=validated,
        critical=critical,
        cold_capacity=cold_capacity,
        min_term_days=min_term_days,
        closure_days=closures,
    )
