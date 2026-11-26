from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from . import arrival_schedule, carton_budget, consumption_review, demand_smoothing, outage_today, reorder_bands, usage_receipts


SNAPSHOT = 85
DEFAULT_CAPACITY = 48
HORIZON = 7


def read_warehouse():
    source = Path(__file__).resolve().parents[2] / 'sample_data' / 'community_clinic_stockroom.json'
    return json.loads(source.read_text(encoding='utf-8'))


def daily_accounting(tickets, sessions):
    totals = Counter()
    for ticket in tickets:
        if ticket['net'] is not None:
            totals[ticket['sku'],ticket['store'],ticket['day']] += ticket['net']
    return [session|{'net_units':totals[session['sku'],session['store'],session['day']]} for session in sessions]


def forecast_validation(forecasts, sessions):
    observed = {(row['store'],row['sku'],row['day']) for row in sessions if row['reason']=='COMPLETE_DAY'}
    return [
        dict(record,store=source['store'],sku=source['sku'],available=True)
        for source in forecasts for record in source['training_errors']
        if (source['store'],source['sku'],record['day']) in observed
    ]


def clinic_closure_days(sessions, today, horizon):
    """闭店是全诊所事件：某日所有营业会话 open_minutes==0 才记为闭店。

    闭店与断供不当作零需求——它只标记窗口内不消耗的自然日，需求本身由修复后的
    每日预测承载。用历史同星期规律推断未来窗口内的闭店日。
    """
    opened = Counter()
    closed = Counter()
    for row in sessions:
        if row['open_minutes'] == 0:
            closed[row['day']] += 1
        else:
            opened[row['day']] += 1
    closed_weekdays = {day % 7 for day, count in closed.items() if count and not opened[day]}
    return [offset for offset in range(horizon) if (today + offset) % 7 in closed_weekdays]


def compose_requests(shelves, trend, intervals):
    keyed = {(row['store'],row['sku']):row for row in trend}
    bounds = {(row['store'],row['sku']):row for row in intervals}
    for item in shelves:
        identity = item['store'],item['sku']
        model = keyed.get(identity,{})
        forecast = model.get('forecast_total')
        safety = bounds.get(identity,{}).get('cycle_buffer')
        yield item | {'forecast':forecast or 0,'buffer':safety or 0,'validated':forecast is not None and safety is not None}


def build_arrival_inputs(requests, trend, closures, horizon=HORIZON):
    """把整箱分配输入与每日预测、闭店日历组装成到货排程输入。

    未验证（历史过短或安全件数不足）的耗材用零窗口占位，交由人工，不自动排到货。
    闭店日历独立于预测透传：闭店是营业状态证据，即使稀疏需求模型回退 Croston
    未给出零预测，闭店日仍被单独登记，不与观测零需求混同。
    """
    daily = {(row['store'],row['sku']):row.get('daily_forecast') or [] for row in trend}
    rows = []
    for item in requests:
        identity = item['store'], item['sku']
        points = list(daily.get(identity, []))
        if len(points) < horizon:
            points = points + [0.0] * (horizon - len(points))
        points = points[:horizon]
        rows.append({
            'sku': item['sku'], 'store': item['store'], 'pack': item['pack'],
            'case_cost': item['case_cost'], 'on_hand': item['on_hand'], 'inbound': item['inbound'],
            'daily_forecast': points, 'buffer': item['buffer'],
            'validated': item['validated'],
            'critical': item['critical'], 'cold_capacity': item['cold_capacity'],
            'min_term_days': item['min_term_days'], 'closure_days': list(closures),
        })
    return rows


def decisions(order, forecasts):
    forecast = {(row['store'],row['sku']):row['forecast_total'] for row in forecasts}
    return [{
        'sku':row['sku'],'store':row['store'],'stock':row['on_hand'],
        'forecast':round(estimate,1) if (estimate:=forecast.get((row['store'],row['sku']))) is not None else None,
        'buffer':row['buffer'] if row['validated'] else None,'cases':row['allocated_cases'],
        'cost':row['spent']/100,'status':row['state'],'reason':row['reason'],
    } for row in order]


def run(capacity: int | None = None) -> dict:
    data = read_warehouse()
    tickets = usage_receipts.evaluate(data['receipts'],as_of=SNAPSHOT)
    periods = outage_today.evaluate(daily_accounting(tickets['records'],data['daily']),today=SNAPSHOT)
    known = [row for row in periods['records'] if row['eligible']]
    forecast = demand_smoothing.evaluate(known,today=SNAPSHOT)
    validation = forecast_validation(forecast['records'],periods['records'])
    bands = reorder_bands.evaluate(validation,as_of=SNAPSHOT)
    requests = list(compose_requests(data['stock'],forecast['records'],bands['records']))
    money = 1000*(DEFAULT_CAPACITY if capacity is None else capacity)
    purchase = carton_budget.evaluate(requests,money=money)
    closures = clinic_closure_days(periods['records'], SNAPSHOT, HORIZON)
    arrival_rows = build_arrival_inputs(requests, forecast['records'], closures)
    arrivals = arrival_schedule.evaluate(arrival_rows, horizon=HORIZON)
    arrival_plan = arrival_schedule.budget_reconcile.reconcile(
        arrivals['records'], purchase['records'], money=money,
    )
    closing = [
        dict(row,model=row['predicted'],baseline=row['naive'],realized=row['actual'],closed=row['day']+1,observed=True)
        for row in validation if row['naive'] is not None
    ]
    review = consumption_review.evaluate(closing,as_of=SNAPSHOT)
    decisions_view = decisions(purchase['records'],forecast['records'])
    return {
        'reconciliation': {
            'receipt_balance': usage_receipts.balance_receipts(tickets),
            'exposure_sensitivity': outage_today.compare_exposure_policies(daily_accounting(tickets['records'],data['daily']),today=SNAPSHOT),
            'purchase_comparison': carton_budget.optimize_cartons(requests,money=money),
            'arrival_schedule': arrival_plan,
            'observed_weekly_holdout': consumption_review.compare_weekly_holdout(closing,as_of=SNAPSHOT),
        },
        'metrics': {'耗材品项':len(decisions_view),'建议整箱':sum(row['cases'] for row in decisions_view),
                    '建议金额':round(sum(row['cost'] for row in decisions_view),2),
                    '待人工核量':sum(row['status']=='待人工' for row in decisions_view),
                    '前段到货箱':arrival_plan['front_cases'],'后段到货箱':arrival_plan['later_cases']},
        'columns': {'sku':'耗材','store':'库点','stock':'现存件数','forecast':'未来七日','buffer':'安全库存',
                    'cases':'建议箱数','cost':'采购金额','status':'处理状态','reason':'处置证据'},
        'rows': decisions_view,
        'arrivals': arrivals['records'],
        'series': [{'label':row['label'],'value':round(row['model_mae'],2)}
                   for row in review['records'] if row['scope']=='SKU' and row['model_mae'] is not None],
        'stages': [{'title':title,'summary':summary,
                    **({'records':result['records'],'errors':result['errors']}
                       if title != '整箱分配' else
                       {'records':result['records'],'errors':result['errors'],
                        'arrival_plan':arrival_plan,'arrival_records':arrivals['records']})}
                   for title,summary,result in [
                       ('领用流水','调拨及破损不进入临床消耗，修订冲突保留凭证',tickets),
                       ('可售修复','断供期按暴露比例修正，重度缺失期隔离',periods),
                       ('用量建模','同期中位数结合 Croston 稀疏需求模型',forecast),
                       ('残差区间','非重叠七日回测窗口估计安全件数',bands),
                       ('整箱分配','按可维持天数与保质期排定分日到货，预算、前后段与总额对账到同一补货单',purchase),
                       ('消耗复盘','对真实结算窗口同时回放模型与同期基线',review),
                   ]],
    }
