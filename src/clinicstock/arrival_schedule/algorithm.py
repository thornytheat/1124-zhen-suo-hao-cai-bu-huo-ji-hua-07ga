"""按可维持天数、保质期和已验证需求决定每箱的到货时点。

设计要点：
- 现货和在途先覆盖前段，只有当库存（含已排到货）撑不到下一需求日时才补箱，
  避免把整周用量一次性压入短保耗材。
- 后段需求只要处于已验证窗口就提前安排到货，不等到缺口真正出现。
- 闭店与断供之日不是零需求：需求来自上游修复后的每日预测，闭店日预测为 0
  仅表示当日不消耗，但其在闭店日历中单独留证，不参与周转/断货判定。
- 每箱到货后必须能在 ``min_term_days`` 个自然日内被窗口内的真实消耗用完，
  且任一日在库量不超过冷位。安全余量（buffer）是窗口末保留件数，不要求在
  保质期内被消耗。
"""
from __future__ import annotations

from .contracts import ArrivalInput

from dataclasses import dataclass
from math import ceil, fsum


@dataclass(frozen=True, slots=True)
class Arrival:
    day: int
    cases: int
    units: int
    reason: str


def _cumulative(points: tuple[float, ...]) -> list[float]:
    totals = []
    running = 0.0
    for value in points:
        running += value
        totals.append(running)
    return totals


def _project(row: ArrivalInput, arrivals: dict[int, int]) -> list[float]:
    """逐日收盘在库量（件），在途在窗口开始时一次性入库。"""
    stock = float(row.on_hand + row.inbound)
    projection = []
    for day in range(len(row.daily_forecast)):
        stock += arrivals.get(day, 0) * row.pack
        stock -= row.daily_forecast[day]
        projection.append(stock)
    return projection


def _within_shelf(row: ArrivalInput, day: int, projection_before: list[float],
                  cumulative, same_day_cases: int) -> bool:
    """在 ``day`` 再到一箱，这一箱能否在 min_term_days 个自然日内被消耗。

    保质期窗口按自然日延伸并截到预测窗口末；闭店日预测为 0，自然不计入可消耗量，
    因此闭店会真实地拉长在库停留时间。先消化到货前已在库的旧库存与当日更早到货，
    新箱只需其自身 pack 件能在窗口内被消耗。
    """
    horizon = len(row.daily_forecast)
    last = day + row.min_term_days - 1
    if last >= horizon:
        # 保质期延伸到预测窗口之外，窗口内无法证明会过期，交给下一周期复核。
        return True
    if day == 0:
        start_stock = float(row.on_hand + row.inbound)
        demand_window = cumulative[last]
    else:
        start_stock = max(0.0, projection_before[day - 1]) + same_day_cases * row.pack
        demand_window = cumulative[last] - cumulative[day - 1]
    return start_stock + row.pack <= demand_window + 1e-9


def _arrival_peak(row: ArrivalInput, day: int, projection_before: list[float],
                  same_day_cases: int) -> float:
    """到货日再入一箱后、扣减当日消耗前的实际在库峰值。

    day=0 的在库为现货加在途；其余日为前一日收盘（缺货欠账截断为 0）。
    再叠加当日已安排的到货和本箱 pack 件占用的冷位。
    """
    if day == 0:
        prior = float(row.on_hand + row.inbound)
    else:
        prior = max(0.0, projection_before[day - 1])
    return prior + (same_day_cases + 1) * row.pack


def schedule_one(row: ArrivalInput) -> dict:
    horizon = len(row.daily_forecast)
    cumulative = _cumulative(row.daily_forecast)
    demand_days = [day for day, value in enumerate(row.daily_forecast) if value > 0]
    if not row.validated:
        return _summary(row, {}, horizon, demand_days, reason='MANUAL_BASELINE_REVIEW',
                        shelf_limited=False, demand_units=ceil(fsum(row.daily_forecast)))

    demand_units = ceil(fsum(row.daily_forecast))
    target_units = demand_units + row.buffer
    arrivals: dict[int, int] = {}
    shelf_limited = False
    while True:
        projection = _project(row, arrivals)
        # 第一个收盘库存为负的需求日，即不补箱就会断货的日子。
        gap_day = next((day for day in demand_days if projection[day] < -1e-9), None)
        if gap_day is None:
            # 窗口内不再断货；再补箱只用于满足窗口末安全余量。
            if projection[-1] + 1e-9 >= row.buffer:
                break
            arrival_day = horizon - 1
            buffer_top_up = True
        else:
            arrival_day = max(0, gap_day - 1)
            buffer_top_up = False
        before = arrivals.get(arrival_day, 0)
        # 冷位：到货日入库后峰值（扣当日消耗前）不得超出容量；缺货欠账不计负库存。
        if _arrival_peak(row, arrival_day, projection, before) > row.cold_capacity + 1e-9:
            shelf_limited = True
            break
        # 安全余量是刻意保留到窗口末的库存，不要求在保质期内消耗；
        # 仅用于补真实缺口的箱子受保质期周转约束。
        if not buffer_top_up and not _within_shelf(row, arrival_day, projection, cumulative, before):
            shelf_limited = True
            break
        arrivals[arrival_day] = arrivals.get(arrival_day, 0) + 1

    reason = 'SHELF_OR_COLD_LIMIT' if shelf_limited else 'JIT_SCHEDULED'
    return _summary(row, arrivals, horizon, demand_days, reason=reason,
                    shelf_limited=shelf_limited, demand_units=demand_units,
                    target_units=target_units)


def _summary(row: ArrivalInput, arrivals: dict[int, int], horizon, demand_days, *,
             reason, shelf_limited, demand_units, target_units=None) -> dict:
    projection = _project(row, arrivals)
    stockout_day = next((day for day in demand_days if projection[day] < -1e-9), None)
    first_day = min(arrivals) if arrivals else None
    lines = [
        Arrival(day=day, cases=cases, units=cases * row.pack,
                reason='COVER_FIRST_GAP' if day == first_day else 'COVER_LATER_HORIZON')
        for day, cases in sorted(arrivals.items())
    ]
    total_cases = sum(item.cases for item in lines)
    return {
        'sku': row.sku,
        'store': row.store,
        'pack': row.pack,
        'case_cost': row.case_cost,
        'on_hand': row.on_hand,
        'inbound': row.inbound,
        'validated': row.validated,
        'critical': row.critical,
        'min_term_days': row.min_term_days,
        'cold_capacity': row.cold_capacity,
        'horizon_days': horizon,
        'daily_forecast': [round(value, 4) for value in row.daily_forecast],
        'closure_days': list(row.closure_days),
        'demand_units': demand_units,
        'target_units': target_units,
        'stockout_day': stockout_day,
        'sustain_days': (stockout_day if stockout_day is not None else horizon),
        'arrivals': [
            {'day': line.day, 'cases': line.cases, 'units': line.units, 'reason': line.reason}
            for line in lines
        ],
        'total_cases': total_cases,
        'scheduled_cents': total_cases * row.case_cost,
        'ending_stock': round(projection[-1], 4),
        'shelf_limited': shelf_limited,
        'reason': reason,
    }
