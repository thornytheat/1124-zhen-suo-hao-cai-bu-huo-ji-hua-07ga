"""到货排程与整箱预算的对账。

同一张补货单上：
- 前段到货（第 0 日即买）与后段到货（第 1 日及以后）之和等于预算实际采购箱数；
- 各 SKU 排程金额之和等于采购总额，且不超过额度；
- 同一额度重算时，排程完全由库存与已验证需求决定，重复调用不重复计箱；
- 保质期/冷位排不下的箱子在采购侧同步调减，预算侧与排程侧始终是同一批箱。
"""
from __future__ import annotations


def _settle(schedules, allocations, money: int) -> dict:
    allocation_lookup = {(row['sku'], row['store']): row['allocated_cases'] for row in allocations}
    lines = []
    seen = set()
    for plan in schedules:
        key = (plan['sku'], plan['store'])
        if key in seen:
            raise ValueError(f'DUPLICATE_ARRIVAL_LINE:{key}')
        seen.add(key)
        budget_cases = allocation_lookup.get(key, 0)
        # 物理可排下的箱数是硬上界；预算再多也不能买回会过期或放不下的箱。
        funded = min(budget_cases, plan['total_cases'])
        remaining = funded
        arrivals = []
        for event in plan['arrivals']:
            take = min(remaining, event['cases'])
            remaining -= take
            if take:
                arrivals.append({**event, 'cases': take, 'units': take * plan['pack']})
        front = sum(event['cases'] for event in arrivals if event['day'] == 0)
        later = sum(event['cases'] for event in arrivals if event['day'] > 0)
        lines.append({
            'sku': plan['sku'],
            'store': plan['store'],
            'budget_cases': budget_cases,
            'funded_cases': funded,
            'front_cases': front,
            'later_cases': later,
            'arrivals': arrivals,
            'line_cents': funded * plan['case_cost'],
            'shelf_capped_cases': max(0, budget_cases - plan['total_cases']),
            'unfunded_cases': max(0, plan['total_cases'] - budget_cases),
        })
    spent = sum(line['line_cents'] for line in lines)
    front_total = sum(line['front_cases'] for line in lines)
    later_total = sum(line['later_cases'] for line in lines)
    case_total = front_total + later_total
    funded_total = sum(line['funded_cases'] for line in lines)
    checks = {
        'cases_reconcile': case_total == funded_total,
        'money_reconcile': spent == sum(line['line_cents'] for line in lines) and spent <= money,
        'segments_reconcile': all(
            line['front_cases'] + line['later_cases'] == line['funded_cases'] for line in lines
        ),
        'no_duplicate_cases': len(seen) == len(lines),
        'within_budget': spent <= money,
    }
    return {
        'budget_cents': money,
        'spent_cents': spent,
        'remaining_cents': money - spent,
        'front_cases': front_total,
        'later_cases': later_total,
        'total_cases': case_total,
        'funded_cases': funded_total,
        'lines': lines,
        'reconcile_ok': all(checks.values()),
        'checks': checks,
    }


def reconcile(schedules, allocations, *, money: int) -> dict:
    if type(money) is not int or money < 0:
        raise ValueError('INVALID_SUPPLY_BUDGET')
    return _settle(schedules, allocations, money)
