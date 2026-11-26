from decimal import Decimal

import pytest

from clinicstock.pipeline import (
    HORIZON, SNAPSHOT, build_arrival_inputs, clinic_closure_days, run,
)


@pytest.mark.parametrize('capacity', [1, 9, 48, 100])
def test_arrival_plan_reconciles_to_the_same_purchase_order(capacity):
    plan = run(capacity)
    schedule = plan['reconciliation']['arrival_schedule']
    stage = plan['stages'][4]['records']
    # 前段、后段与采购总额对账到同一张补货单。
    assert schedule['reconcile_ok'] is True
    assert schedule['budget_cents'] == capacity * 1000
    assert schedule['spent_cents'] <= capacity * 1000
    assert schedule['front_cases'] + schedule['later_cases'] == schedule['total_cases']
    # 排程金额与整箱分配环节按行一致（保质期截减后以排程实际采购为准）。
    for line in schedule['lines']:
        order = next(row for row in stage
                     if row['sku'] == line['sku'] and row['store'] == line['store'])
        assert line['funded_cases'] <= order['allocated_cases']
        assert line['funded_cases'] <= order['requested_cases']
        assert line['line_cents'] == line['funded_cases'] * order['case_cost']
    # 指标与补货单总额一致。
    assert plan['metrics']['前段到货箱'] == schedule['front_cases']
    assert plan['metrics']['后段到货箱'] == schedule['later_cases']


def test_closure_days_are_flagged_not_treated_as_zero_demand_days():
    plan = run(48)
    calendar = {tuple(row['closure_days']) for row in plan['arrivals']}
    # 全诊所在窗口内有闭店日（历史同星期规律推断），每行都带同一闭店日历。
    assert calendar and all(days for days in calendar)
    closures = next(iter(calendar))
    # 闭店日独立于预测登记；当模型确实给出零预测时两者一致，否则仍保留营业状态证据。
    for row in plan['arrivals']:
        assert tuple(row['closure_days']) == closures
        for day in closures:
            assert 0 <= day < HORIZON
    # 单元级：闭店日预测为 0 时，它只表示当日不消耗，不参与断货判定。
    from clinicstock.arrival_schedule.algorithm import schedule_one
    from clinicstock.arrival_schedule.contracts import parse
    closed = schedule_one(parse({
        'sku': 'Z', 'store': '门诊', 'pack': 10, 'case_cost': 100, 'on_hand': 4,
        'inbound': 0, 'daily_forecast': [2.0, 2.0, 0.0, 2.0, 2.0, 0.0, 0.0],
        'buffer': 0, 'validated': True, 'critical': False, 'cold_capacity': 100,
        'min_term_days': 3, 'closure_days': [2, 5, 6],
    }))
    assert closed['closure_days'] == [2, 5, 6]
    assert closed['stockout_day'] is not None  # 闭店日没有被当成可消耗日来延后断货


def test_no_case_arrives_before_it_is_needed_and_later_demand_is_pre_scheduled():
    plan = run(48)
    has_later = False
    for row in plan['arrivals']:
        if not row['validated']:
            assert row['arrivals'] == []
            continue
        if any(event['day'] > 0 for event in row['arrivals']):
            has_later = True
        # 重放滚动库存，验证每个后段到货日之前现货+更早到货都无法独立撑到该日之后。
        stock = row['on_hand'] + row['inbound']
        events = {event['day']: event['cases'] * row['pack'] for event in row['arrivals']}
        for day, demand in enumerate(row['daily_forecast']):
            if day in events and day > 0 and day + 1 < HORIZON:
                # 不到这箱，则当日收盘库存不足以独立覆盖下一需求日，
                # 即这箱赶在下一次断货前一日到达，没有提前积压。
                next_demand = row['daily_forecast'][day + 1]
                assert stock - demand < next_demand - 1e-9
            stock += events.get(day, 0) - demand
        # 保质期/冷位受限之外，已排到货不应造成可避免的窗口内断货。
        if not row['shelf_limited']:
            assert row['stockout_day'] is None
    # 后段（第 1 天及以后）到货确实存在，证明没有只买今天的箱。
    assert has_later


def test_unvalidated_items_remain_manual_and_get_no_arrival():
    plan = run(48)
    manual = [row for row in plan['arrivals'] if not row['validated']]
    assert manual
    for row in manual:
        assert row['reason'] == 'MANUAL_BASELINE_REVIEW'
        assert row['total_cases'] == 0 and row['arrivals'] == []


def test_late_usage_receipt_shifts_the_arrival_timing():
    """晚到的领用记录会改变可维持天数，从而改变到货时点。"""
    from clinicstock import outage_today, demand_smoothing, reorder_bands, usage_receipts
    from clinicstock.arrival_schedule.contracts import parse
    from clinicstock.arrival_schedule.service import plan_arrivals
    from clinicstock.pipeline import compose_requests, daily_accounting, read_warehouse

    data = read_warehouse()

    def schedule_with(as_of):
        tickets = usage_receipts.evaluate(data['receipts'], as_of=as_of)
        periods = outage_today.evaluate(
            daily_accounting(tickets['records'], data['daily']), today=SNAPSHOT,
        )
        known = [row for row in periods['records'] if row['eligible']]
        forecast = demand_smoothing.evaluate(known, today=SNAPSHOT)
        validation = [
            dict(record, store=source['store'], sku=source['sku'], available=True)
            for source in forecast['records'] for record in source['training_errors']
        ]
        bands = reorder_bands.evaluate(validation, as_of=SNAPSHOT)
        requests = list(compose_requests(data['stock'], forecast['records'], bands['records']))
        closures = clinic_closure_days(periods['records'], SNAPSHOT, HORIZON)
        inputs = [parse(r) for r in build_arrival_inputs(requests, forecast['records'], closures)]
        return {(r['sku'], r['store']): r for r in plan_arrivals(inputs)}

    early = schedule_with(SNAPSHOT - 1)
    late = schedule_with(SNAPSHOT)
    changed = [key for key in early if early[key]['arrivals'] != late[key]['arrivals']]
    assert changed, '晚到领用应当至少改变一项耗材的到货时点'


def test_arrival_records_are_exposed_in_stage_and_export_shape():
    plan = run(48)
    stage = plan['stages'][4]
    assert 'arrival_plan' in stage and 'arrival_records' in stage
    assert stage['arrival_plan']['reconcile_ok'] is True
    assert len(stage['arrival_records']) == len(plan['rows'])
