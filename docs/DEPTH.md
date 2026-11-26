# 可复核的模型和处置边界

分类 AI/ML / 传统ML。

## 功能模块

| 模块 | 业务步骤 | 输出 | 核心实现 | 独立契约与边界测试 |
|---|---|---|---|---|
| M1 | 领用流水 | UsageTicket处理证据 | `src/clinicstock/usage_receipts/contracts.py` `src/clinicstock/usage_receipts/algorithm.py` `src/clinicstock/usage_receipts/service.py` `src/clinicstock/usage_receipts/movement_ledger.py` | `tests/test_usage_receipts.py` `tests/test_movement_ledger.py` |
| M2 | 可售修复 | DailyShelf处理证据 | `src/clinicstock/outage_today/contracts.py` `src/clinicstock/outage_today/algorithm.py` `src/clinicstock/outage_today/service.py` `src/clinicstock/outage_today/stockout_review.py` | `tests/test_outage_today.py` `tests/test_stockout_review.py` |
| M3 | 用量建模 | DemandDay处理证据 | `src/clinicstock/demand_smoothing/contracts.py` `src/clinicstock/demand_smoothing/algorithm.py` `src/clinicstock/demand_smoothing/service.py` | `tests/test_demand_smoothing.py` |
| M4 | 残差区间 | ValidationDemand处理证据 | `src/clinicstock/reorder_bands/contracts.py` `src/clinicstock/reorder_bands/algorithm.py` `src/clinicstock/reorder_bands/service.py` | `tests/test_reorder_bands.py` |
| M5 | 整箱分配 | PurchaseRequest处理证据 | `src/clinicstock/carton_budget/contracts.py` `src/clinicstock/carton_budget/algorithm.py` `src/clinicstock/carton_budget/service.py` `src/clinicstock/carton_budget/purchase_portfolio.py` | `tests/test_carton_budget.py` `tests/test_purchase_portfolio.py` |
| M6 | 消耗复盘 | ConsumptionClose处理证据 | `src/clinicstock/consumption_review/contracts.py` `src/clinicstock/consumption_review/algorithm.py` `src/clinicstock/consumption_review/service.py` `src/clinicstock/consumption_review/holdout_comparison.py` | `tests/test_consumption_review.py` `tests/test_holdout_comparison.py` |
| M7 | 到货排程 | ArrivalInput处理证据 | `src/clinicstock/arrival_schedule/contracts.py` `src/clinicstock/arrival_schedule/algorithm.py` `src/clinicstock/arrival_schedule/service.py` `src/clinicstock/arrival_schedule/budget_reconcile.py` | `tests/test_arrival_schedule.py` `tests/test_budget_reconcile.py` `tests/test_arrival_pipeline.py` |

## 边界登记

| 陷阱 | 业务输入 | 处理位置 | 验证锚点 |
|---|---|---|---|
| TRAP-14 | 同一凭证同修订的领用和退回冲突单独留证 | `src/clinicstock/usage_receipts/algorithm.py` | `tests/test_usage_receipts.py::test_returns_and_issues_cannot_share_a_revision` |
| TRAP-19 | 优先保障紧缺目录，输入反转后分配不变 | `src/clinicstock/carton_budget/algorithm.py` | `tests/test_carton_budget.py::test_critical_supply_receives_tie_break_even_if_later_identifier` |
| TRAP-26 | 晚到旧记账修订不会覆盖新流水 | `src/clinicstock/usage_receipts/algorithm.py` | `tests/test_usage_receipts.py::test_revision_supersedes_original_amount_without_order_dependence` |
| TRAP-33 | 验证窗口非整除尾段和中间断供不计入完整训练窗口 | `src/clinicstock/reorder_bands/algorithm.py` | `tests/test_reorder_bands.py::test_nonoverlap_validation_blocks_drop_incomplete_intervals` |
| TRAP-42 | 未来正常用量不能修复早期被截尾需求 | `src/clinicstock/outage_today/algorithm.py` | `tests/test_outage_today.py::test_later_day_never_corrects_earlier_censored_demand` |
| TRAP-43 | 没有已核完整窗口时覆盖率留空 | `src/clinicstock/reorder_bands/algorithm.py` | `tests/test_reorder_bands.py::test_group_without_enough_closed_windows_leaves_buffer_unknown` |
| TRAP-53 | 另一个诊室的预测批次不会改变原诊室预测 | `src/clinicstock/demand_smoothing/algorithm.py` | `tests/test_demand_smoothing.py::test_different_store_does_not_change_forecast` |
| TRAP-54 | 模型平滑系数变化时拟合标识改变 | `src/clinicstock/demand_smoothing/algorithm.py` | `tests/test_demand_smoothing.py::test_different_smoothing_parameter_invalidates_fingerprint` |
| TRAP-61 | 现货在途覆盖前段时不得提前买回整周短保耗材，后段已验证需求仍要提前排到货 | `src/clinicstock/arrival_schedule/algorithm.py` | `tests/test_arrival_schedule.py::test_on_hand_covers_front_days_so_first_case_is_not_bought_today` `tests/test_arrival_schedule.py::test_later_validated_demand_is_scheduled_before_the_gap_appears` |
| TRAP-62 | 闭店与断供日不当作零需求，闭店日历独立留证且拉长保质期周转 | `src/clinicstock/arrival_schedule/algorithm.py` `src/clinicstock/pipeline.py` | `tests/test_arrival_pipeline.py::test_closure_days_are_flagged_not_treated_as_zero_demand_days` |
| TRAP-63 | 晚到领用改变可维持天数从而改变到货时点 | `src/clinicstock/arrival_schedule/algorithm.py` | `tests/test_arrival_pipeline.py::test_late_usage_receipt_shifts_the_arrival_timing` |
| TRAP-64 | 同一额度重算不重复计箱，前段、后段与采购总额对账到同一补货单 | `src/clinicstock/arrival_schedule/budget_reconcile.py` | `tests/test_budget_reconcile.py::test_recomputing_same_budget_never_double_counts_cases` `tests/test_arrival_pipeline.py::test_arrival_plan_reconciles_to_the_same_purchase_order` |
| TRAP-65 | 保质期/冷位排不下的箱即使有预算也不得买回 | `src/clinicstock/arrival_schedule/algorithm.py` `src/clinicstock/arrival_schedule/budget_reconcile.py` | `tests/test_arrival_schedule.py::test_shelf_life_blocks_cases_that_would_expire` `tests/test_budget_reconcile.py::test_shelf_capped_cases_are_not_bought_even_with_budget_left` |
