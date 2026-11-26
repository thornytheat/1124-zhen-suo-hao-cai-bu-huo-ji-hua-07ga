import math

import pytest

from clinicstock.arrival_schedule.algorithm import schedule_one
from clinicstock.arrival_schedule.contracts import InvalidRow, parse


def row(sku='W1', **changes):
    base = dict(
        sku=sku, store='门诊', pack=10, case_cost=850, on_hand=20, inbound=0,
        daily_forecast=[8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0], buffer=0,
        validated=True, critical=False, cold_capacity=1000, min_term_days=7,
        closure_days=(),
    )
    base.update(changes)
    return parse(base)


def arrival_days(plan):
    return [(event['day'], event['cases']) for event in plan['arrivals']]


def test_on_hand_covers_front_days_so_first_case_is_not_bought_today():
    # 20 件现货可撑过第 0、1 天（各 8 件），第 2 天断货，首箱应在第 1 天到，而非第 0 天。
    plan = schedule_one(row())
    assert arrival_days(plan)[0][0] == 1
    assert plan['sustain_days'] == 7
    assert plan['stockout_day'] is None


def test_short_shelf_life_splits_full_week_into_staggered_arrivals():
    # 每箱 4 件、每日消耗 2 件、保质期 2 个自然日：首箱在 2 天内可消化，
    # 再往后整箱已无法在保质期内用完，触发保质期限制；已排到货分散在不同日。
    plan = schedule_one(row(on_hand=0, pack=4, min_term_days=2,
                            daily_forecast=[2.0] * 7))
    days = arrival_days(plan)
    assert plan['shelf_limited'] is True
    assert len(days) >= 1
    # 任一到货日都不会一次性买入整周用量（整周需要 4 箱）。
    assert max(cases for _, cases in days) < 4
    # 后半周存在无法覆盖的断货日，证明没有把整周用量提前压进来。
    assert plan['stockout_day'] is not None


def test_generous_shelf_life_still_staggers_by_cover_day():
    # 保质期宽松时不触发限制；给足现货覆盖首日，首箱只在库存撑不住的前一天到货。
    plan = schedule_one(row(on_hand=16, min_term_days=7))
    assert plan['shelf_limited'] is False
    assert plan['arrivals'][0]['day'] >= 1

def test_later_validated_demand_is_scheduled_before_the_gap_appears():
    # 现货覆盖前 4 天，但第 5 天起需求可靠确认；后段到货必须提前排定，不等缺口出现。
    plan = schedule_one(row(on_hand=34, pack=5, min_term_days=7,
                            daily_forecast=[8.0] * 5 + [12.0, 12.0]))
    later = [event for event in plan['arrivals'] if event['day'] >= 4]
    assert later
    assert plan['stockout_day'] is None


def test_inbound_stock_extends_cover_before_any_purchase():
    no_inbound = schedule_one(row(on_hand=10))
    with_inbound = schedule_one(row(on_hand=10, inbound=20))
    assert with_inbound['total_cases'] < no_inbound['total_cases']
    assert with_inbound['arrivals'][0]['day'] >= no_inbound['arrivals'][0]['day']


def test_closure_day_is_not_treated_as_zero_demand_consumption():
    # 第 2 天闭店（预测为 0），保质期窗口跨过闭店日，可用消耗日相应变少。
    open_plan = schedule_one(row(on_hand=0, min_term_days=2,
                                 daily_forecast=[10.0, 10.0, 10.0, 10.0, 0.0, 0.0, 0.0]))
    closed_plan = schedule_one(row(on_hand=0, min_term_days=2,
                                   daily_forecast=[10.0, 10.0, 0.0, 10.0, 10.0, 0.0, 0.0],
                                   closure_days=(2,)))
    assert closed_plan['closure_days'] == [2]
    # 闭店日没有消耗，同样保质期内可消化的箱更少或到货更分散。
    assert closed_plan['total_cases'] <= open_plan['total_cases']


def test_shelf_life_blocks_cases_that_would_expire():
    # 每箱 10 件、每日仅消耗 2 件、保质期 2 天：一箱最多覆盖 4 件，多余箱会过期。
    plan = schedule_one(row(on_hand=0, pack=10, min_term_days=2,
                            daily_forecast=[2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0]))
    assert plan['shelf_limited'] is True
    assert plan['reason'] == 'SHELF_OR_COLD_LIMIT'
    assert plan['stockout_day'] is not None


def test_cold_capacity_cannot_be_exceeded_on_any_day():
    plan = schedule_one(row(on_hand=0, cold_capacity=15, pack=10, min_term_days=7,
                            daily_forecast=[10.0] * 7))
    assert plan['shelf_limited'] is True
    # 首箱 10 件后在库已达冷位，第二箱无法到货。
    assert plan['total_cases'] == 1


def test_unvalidated_demand_gets_no_automatic_arrival():
    plan = schedule_one(row(validated=False))
    assert plan['arrivals'] == [] and plan['total_cases'] == 0
    assert plan['reason'] == 'MANUAL_BASELINE_REVIEW'


def test_buffer_is_held_as_ending_safety_stock_not_forced_through_shelf():
    plan = schedule_one(row(on_hand=56, buffer=6,
                            daily_forecast=[8.0] * 7, min_term_days=2))
    # 现货恰好覆盖全部消耗，只需在窗口末补安全余量。
    assert plan['ending_stock'] >= 6 - 1e-9
    assert all(event['day'] == 6 for event in plan['arrivals'])


def test_contract_rejects_malformed_forecast_window():
    with pytest.raises(InvalidRow) as issue:
        parse({'sku': 'W1', 'store': '门诊', 'pack': 10, 'case_cost': 850,
               'on_hand': 1, 'inbound': 0, 'daily_forecast': [1.0] * 6,
               'buffer': 0, 'validated': True, 'critical': False,
               'cold_capacity': 10, 'min_term_days': 3})
    assert issue.value.code == 'EXPECTED_FORECAST_WINDOW'


def test_contract_rejects_closure_day_outside_horizon():
    from dataclasses import asdict
    with pytest.raises(InvalidRow) as issue:
        parse({**asdict(row()), 'closure_days': [9]})
    assert issue.value.code == 'DAY_OUT_OF_HORIZON'


def test_deterministic_schedule_is_idempotent():
    first = schedule_one(row())
    second = schedule_one(row())
    assert first == second


def test_tight_cold_capacity_terminates_without_overbuying():
    # 极大缓冲 + 极小冷位：循环必须在冷位处终止，不能无限补箱。
    plan = schedule_one(row(on_hand=0, pack=1, cold_capacity=3, buffer=999,
                            daily_forecast=[5.0] * 7))
    assert plan['shelf_limited'] is True
    assert plan['total_cases'] <= 3


def test_zero_demand_window_only_tops_up_buffer_at_last_day():
    plan = schedule_one(row(on_hand=0, pack=10, buffer=5, min_term_days=2,
                            daily_forecast=[0.0] * 7, closure_days=(4, 5)))
    assert plan['reason'] == 'JIT_SCHEDULED'
    assert all(event['day'] == 6 for event in plan['arrivals'])
