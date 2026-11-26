import pytest

from clinicstock.arrival_schedule.algorithm import schedule_one
from clinicstock.arrival_schedule.budget_reconcile import reconcile
from clinicstock.arrival_schedule.contracts import parse


def make(sku, arrivals, cost=850):
    plan = schedule_one(parse({
        'sku': sku, 'store': '门诊', 'pack': 10, 'case_cost': cost,
        'on_hand': 0, 'inbound': 0, 'daily_forecast': [8.0] * 7, 'buffer': 0,
        'validated': True, 'critical': False, 'cold_capacity': 1000,
        'min_term_days': 7, 'closure_days': (),
    }))
    # 直接构造确定性的分日到货，避免与算法内部箱数耦合。
    plan['arrivals'] = [
        {'day': day, 'cases': cases, 'units': cases * plan['pack'], 'reason': 'COVER_FIRST_GAP'}
        for day, cases in arrivals
    ]
    plan['total_cases'] = sum(cases for _, cases in arrivals)
    plan['scheduled_cents'] = plan['total_cases'] * cost
    return plan


def allocation(sku, cases):
    return {'sku': sku, 'store': '门诊', 'allocated_cases': cases}


def test_front_and_later_segments_reconcile_to_one_order():
    schedules = [make('W1', [(0, 2), (2, 3)])]
    result = reconcile(schedules, [allocation('W1', 5)], money=10000)
    assert result['reconcile_ok'] is True
    assert result['front_cases'] == 2 and result['later_cases'] == 3
    assert result['total_cases'] == 5
    assert result['spent_cents'] == 5 * 850
    assert result['remaining_cents'] == 10000 - 5 * 850


def test_recomputing_same_budget_never_double_counts_cases():
    schedules = [make('W1', [(0, 1), (3, 1)])]
    allocations = [allocation('W1', 2)]
    first = reconcile(schedules, allocations, money=5000)
    second = reconcile(schedules, allocations, money=5000)
    assert first == second
    assert first['total_cases'] == 2


def test_duplicate_schedule_line_is_rejected():
    schedules = [make('W1', [(0, 1)]), make('W1', [(0, 1)])]
    with pytest.raises(ValueError, match='DUPLICATE_ARRIVAL_LINE'):
        reconcile(schedules, [allocation('W1', 1)], money=5000)


def test_budget_cuts_later_arrivals_before_front_ones():
    schedules = [make('W1', [(0, 2), (2, 3)])]
    result = reconcile(schedules, [allocation('W1', 3)], money=10000)
    line = result['lines'][0]
    assert line['funded_cases'] == 3
    assert line['front_cases'] == 2 and line['later_cases'] == 1
    assert line['unfunded_cases'] == 2
    assert [(event['day'], event['cases']) for event in line['arrivals']] == [(0, 2), (2, 1)]


def test_shelf_capped_cases_are_not_bought_even_with_budget_left():
    # 排程只放得下 2 箱，但预算侧给了 4 箱：多出的预算不得买回会过期的箱。
    schedules = [make('W1', [(0, 1), (2, 1)])]
    result = reconcile(schedules, [allocation('W1', 4)], money=10000)
    line = result['lines'][0]
    assert line['funded_cases'] == 2
    assert line['shelf_capped_cases'] == 2
    assert result['spent_cents'] == 2 * 850
    assert result['reconcile_ok'] is True


def test_total_spend_never_exceeds_budget():
    schedules = [make('W1', [(0, 2)], cost=3000), make('W2', [(1, 2)], cost=3000)]
    result = reconcile(schedules, [allocation('W1', 2), allocation('W2', 2)], money=18000)
    assert result['spent_cents'] == 12000
    assert result['remaining_cents'] == 6000
    assert result['checks']['within_budget'] is True


def test_invalid_budget_is_rejected():
    with pytest.raises(ValueError, match='INVALID_SUPPLY_BUDGET'):
        reconcile([], [], money=-1)
